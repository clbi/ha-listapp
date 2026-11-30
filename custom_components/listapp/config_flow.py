"""Inställningsflöde: logga in med lösenord eller kod via e-post och välj listor."""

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
from homeassistant.data_entry_flow import AbortFlow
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
    KIND_TODO,
    ListappInvalidCodeError,
    ListappInvalidPasswordError,
    ListappList,
    ListappNoAccountError,
    ListappRateLimitError,
    Session,
)
from .const import (
    CONF_CODE,
    CONF_EMAIL,
    CONF_LISTS,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    DOMAIN,
    SUPABASE_KEY,
    SUPABASE_URL,
)

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
EMAIL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="email")
        ),
        # Tomt lösenord betyder: skicka en kod via e-post i stället.
        vol.Optional(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)
REAUTH_SCHEMA = vol.Schema({vol.Optional(CONF_PASSWORD): PASSWORD_SELECTOR})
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
    if isinstance(err, ListappInvalidPasswordError):
        return "invalid_password"
    if isinstance(err, ListappInvalidCodeError):
        return "invalid_code"
    if isinstance(err, ListappConnectionError):
        return "cannot_connect"
    return "invalid_auth"


def _label(sl: ListappList) -> str:
    return f"{sl.title} (att göra)" if sl.kind == KIND_TODO else sl.title


def _lists_schema(lists: list[ListappList], default: list[str]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_LISTS, default=default): SelectSelector(
                SelectSelectorConfig(
                    options=[SelectOptionDict(value=sl.id, label=_label(sl)) for sl in lists],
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
        self._lists: list[ListappList] = []

    def _auth(self) -> ListappAuth:
        return ListappAuth(async_get_clientsession(self.hass), SUPABASE_URL, SUPABASE_KEY)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fråga efter e-post och lösenord. Utan lösenord skickas en kod via e-post."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip().lower()
            password = user_input.get(CONF_PASSWORD) or ""
            if password:
                return await self._password_login(password, "user", EMAIL_SCHEMA)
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
                login = await self._auth().verify_code(self._email, user_input[CONF_CODE])
                return await self._logged_in(login)
            except ListappError as err:
                errors["base"] = _error_key(err)
            except AbortFlow:
                raise
            except Exception:
                _LOGGER.exception("Oväntat fel vid inloggning")
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="code",
            data_schema=CODE_SCHEMA,
            errors=errors,
            description_placeholders={"email": self._email},
        )

    async def _password_login(
        self, password: str, step_id: str, schema: vol.Schema
    ) -> ConfigFlowResult:
        """Logga in med lösenord, eller visa formuläret igen med ett fel."""
        try:
            login = await self._auth().sign_in_password(self._email, password)
            return await self._logged_in(login)
        except ListappError as err:
            error = _error_key(err)
        except AbortFlow:
            raise
        except Exception:
            _LOGGER.exception("Oväntat fel vid inloggning")
            error = "unknown"
        suggested = {CONF_EMAIL: self._email} if step_id == "user" else {}
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors={"base": error},
            description_placeholders={"email": self._email},
        )

    async def _logged_in(self, login: Session) -> ConfigFlowResult:
        """Inloggningen gick igenom: hämta listorna, eller spara ny token vid reauth."""
        self._login = login
        client = ListappClient.from_session(
            async_get_clientsession(self.hass), SUPABASE_URL, SUPABASE_KEY, login
        )
        self._lists = await client.get_lists()
        await self.async_set_unique_id(login.user_id)
        if self.source == "reauth":
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(),
                data_updates={CONF_REFRESH_TOKEN: client.refresh_token},
            )
        self._abort_if_unique_id_configured()
        return await self.async_step_lists()

    async def async_step_lists(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Välj vilka listor som ska synas i Home Assistant."""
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
        """Logga in igen med lösenord, eller skicka en ny kod om fältet är tomt."""
        errors: dict[str, str] = {}
        if user_input is not None:
            password = user_input.get(CONF_PASSWORD) or ""
            if password:
                return await self._password_login(password, "reauth_confirm", REAUTH_SCHEMA)
            try:
                await self._auth().request_code(self._email)
            except ListappError as err:
                errors["base"] = _error_key(err)
            else:
                return await self.async_step_code()
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"email": self._email},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Byt vilka listor som visas."""
        return ListappOptionsFlow()


class ListappOptionsFlow(OptionsFlow):
    """Välj om listor."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Visa alla handlingslistor och att göra-listor med de valda förbockade."""
        if user_input is not None:
            return self.async_create_entry(data={CONF_LISTS: user_input.get(CONF_LISTS, [])})

        client: ListappClient = self.config_entry.runtime_data.client
        try:
            lists = await client.get_lists()
        except ListappError:
            return self.async_abort(reason="cannot_connect")
        known = {sl.id for sl in lists}
        current = [i for i in self.config_entry.options.get(CONF_LISTS, []) if i in known]
        return self.async_show_form(
            step_id="init", data_schema=_lists_schema(lists, current)
        )
