"""Inställningsflöde: logga in med kod via e-post och välj handlingslistor."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    ListappAuth,
    ListappClient,
    ListappConnectionError,
    ListappError,
    ListappInvalidCodeError,
    ListappNoAccountError,
    ListappRateLimitError,
    Session,
    ShoppingList,
)
from .const import (
    CONF_CODE,
    CONF_EMAIL,
    CONF_LISTS,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    DOMAIN,
    SUPABASE_KEY,
    SUPABASE_URL,
)

_LOGGER = logging.getLogger(__name__)

EMAIL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="email")
        )
    }
)
CODE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_CODE): TextSelector(
            TextSelectorConfig(autocomplete="one-time-code")
        )
    }
)


def _error_key(err: ListappError) -> str:
    if isinstance(err, ListappRateLimitError):
        return "rate_limited"
    if isinstance(err, ListappNoAccountError):
        return "no_account"
    if isinstance(err, ListappInvalidCodeError):
        return "invalid_code"
    if isinstance(err, ListappConnectionError):
        return "cannot_connect"
    return "invalid_auth"


def _lists_schema(lists: list[ShoppingList], default: list[str]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_LISTS, default=default): SelectSelector(
                SelectSelectorConfig(
                    options=[SelectOptionDict(value=sl.id, label=sl.title) for sl in lists],
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            )
        }
    )


class ListappConfigFlow(ConfigFlow, domain=DOMAIN):
    """Logga in i Listapp."""

    VERSION = 1

    def __init__(self) -> None:
        self._email: str = ""
        self._login: Session | None = None
        self._lists: list[ShoppingList] = []

    def _auth(self) -> ListappAuth:
        return ListappAuth(async_get_clientsession(self.hass), SUPABASE_URL, SUPABASE_KEY)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fråga efter e-postadress och skicka en kod."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip().lower()
            try:
                await self._auth().request_code(self._email)
            except ListappError as err:
                errors["base"] = _error_key(err)
            else:
                return await self.async_step_code()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                EMAIL_SCHEMA, {CONF_EMAIL: self._email} if self._email else {}
            ),
            errors=errors,
        )

    async def async_step_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fråga efter koden från e-posten."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._login = await self._auth().verify_code(
                    self._email, user_input[CONF_CODE]
                )
                client = ListappClient.from_session(
                    async_get_clientsession(self.hass),
                    SUPABASE_URL,
                    SUPABASE_KEY,
                    self._login,
                )
                self._lists = await client.get_shopping_lists()
            except ListappError as err:
                errors["base"] = _error_key(err)
            except Exception:
                _LOGGER.exception("Oväntat fel vid inloggning")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(self._login.user_id)
                if self.source == "reauth":
                    self._abort_if_unique_id_mismatch(reason="wrong_account")
                    return self.async_update_reload_and_abort(
                        self._get_reauth_entry(),
                        data_updates={CONF_REFRESH_TOKEN: client.refresh_token},
                    )
                self._abort_if_unique_id_configured()
                return await self.async_step_lists()

        return self.async_show_form(
            step_id="code",
            data_schema=CODE_SCHEMA,
            errors=errors,
            description_placeholders={"email": self._email},
        )

    async def async_step_lists(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Välj vilka handlingslistor som ska synas i Home Assistant."""
        assert self._login is not None
        if not self._lists:
            return self.async_abort(reason="no_lists")
        if user_input is not None:
            return self.async_create_entry(
                title=self._login.email or self._email,
                data={
                    CONF_EMAIL: self._login.email or self._email,
                    CONF_USER_ID: self._login.user_id,
                    CONF_REFRESH_TOKEN: self._login.refresh_token,
                },
                options={CONF_LISTS: user_input.get(CONF_LISTS, [])},
            )
        return self.async_show_form(
            step_id="lists",
            data_schema=_lists_schema(self._lists, [sl.id for sl in self._lists]),
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Inloggningen har gått ut; logga in igen med samma e-post."""
        self._email = entry_data.get(CONF_EMAIL, "")
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Skicka en ny kod."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._auth().request_code(self._email)
            except ListappError as err:
                errors["base"] = _error_key(err)
            else:
                return await self.async_step_code()
        return self.async_show_form(
            step_id="reauth_confirm",
            errors=errors,
            description_placeholders={"email": self._email},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Byt vilka listor som visas."""
        return ListappOptionsFlow()


class ListappOptionsFlow(OptionsFlow):
    """Välj om handlingslistor."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Visa alla handlingslistor med de valda förbockade."""
        if user_input is not None:
            return self.async_create_entry(data={CONF_LISTS: user_input.get(CONF_LISTS, [])})

        client: ListappClient = self.config_entry.runtime_data.client
        try:
            lists = await client.get_shopping_lists()
        except ListappError:
            return self.async_abort(reason="cannot_connect")
        known = {sl.id for sl in lists}
        current = [i for i in self.config_entry.options.get(CONF_LISTS, []) if i in known]
        return self.async_show_form(
            step_id="init", data_schema=_lists_schema(lists, current)
        )
