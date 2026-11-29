"""Listapp: handlingslistor från Listapp i Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ListappClient, Session
from .const import CONF_REFRESH_TOKEN, SUPABASE_KEY, SUPABASE_URL
from .coordinator import ListappCoordinator

PLATFORMS: list[Platform] = [Platform.TODO]

type ListappConfigEntry = ConfigEntry[ListappCoordinator]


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

