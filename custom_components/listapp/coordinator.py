"""Hämtar de valda handlingslistorna med jämna mellanrum."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import Item, ListappAuthError, ListappClient, ListappError
from .const import CONF_LISTS, DOMAIN

_LOGGER = logging.getLogger(__name__)

UPDATE_INTERVAL = timedelta(seconds=30)


@dataclass(slots=True)
class ListappData:
    """Det senaste läget för de valda listorna."""

    # Titel per list-id. En lista som saknas här är borttagen eller lämnad.
    titles: dict[str, str] = field(default_factory=dict)
    items: dict[str, list[Item]] = field(default_factory=dict)


class ListappCoordinator(DataUpdateCoordinator[ListappData]):
    """Hämtar alla valda listor i ett anrop för listor och ett för varor."""

    config_entry: ConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: ListappClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client

    @property
    def list_ids(self) -> list[str]:
        """De listor användaren valt att visa."""
        return list(self.config_entry.options.get(CONF_LISTS, []))

    async def _async_update_data(self) -> ListappData:
        try:
            lists = await self.client.get_shopping_lists()
            wanted = set(self.list_ids)
            titles = {sl.id: sl.title for sl in lists if sl.id in wanted}
            items = await self.client.get_items(list(titles))
        except ListappAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ListappError as err:
            raise UpdateFailed(str(err)) from err
        return ListappData(titles=titles, items=items)
