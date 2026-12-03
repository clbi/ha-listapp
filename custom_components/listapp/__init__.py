"""Listapp: handlingslistor från Listapp i Home Assistant."""

from __future__ import annotations

import hashlib
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import ListappClient, Session
from .const import CARD_URL, CONF_REFRESH_TOKEN, DOMAIN, SUPABASE_KEY, SUPABASE_URL
from .coordinator import ListappCoordinator

PLATFORMS: list[Platform] = [Platform.TODO]

type ListappConfigEntry = ConfigEntry[ListappCoordinator]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

CARD_FILE = Path(__file__).parent / "frontend" / "listapp-card.js"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Gör Listapp-kortet tillgängligt i alla dashboards."""
    if hass.http is None or "frontend" not in hass.config.components:
        return True
    # Importeras här så att integrationen går att ladda utan frontend (t.ex. i tester).
    from homeassistant.components.frontend import add_extra_js_url  # noqa: PLC0415
    from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415

    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_FILE), cache_headers=False)]
    )
    # Filens innehåll i adressen gör att webbläsare och appar hämtar kortet på nytt så fort
    # det har ändrats, även om versionsnumret inte har det. Ingen cache behöver tömmas.
    card_hash = await hass.async_add_executor_job(_file_hash, CARD_FILE)
    add_extra_js_url(hass, f"{CARD_URL}?v={card_hash}")
    return True


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


async def async_setup_entry(hass: HomeAssistant, entry: ListappConfigEntry) -> bool:
    """Logga in med den sparade refresh-token."""

    def save_token(login: Session) -> None:
        # Supabase byter refresh-token vid varje förnyelse. Spara den nya direkt,
        # annars är inloggningen borta efter en omstart.
        if entry.data.get(CONF_REFRESH_TOKEN) != login.refresh_token:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_REFRESH_TOKEN: login.refresh_token}
            )

    client = ListappClient(
        async_get_clientsession(hass),
        SUPABASE_URL,
        SUPABASE_KEY,
        entry.data[CONF_REFRESH_TOKEN],
        on_token_update=save_token,
    )
    coordinator = ListappCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    loaded_options = dict(entry.options)

    async def options_updated(hass: HomeAssistant, entry: ListappConfigEntry) -> None:
        # Lyssnaren körs även när en ny token sparas; ladda bara om när listvalet ändrats.
        if dict(entry.options) != loaded_options:
            await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ListappConfigEntry) -> bool:
    """Ta bort integrationen."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

