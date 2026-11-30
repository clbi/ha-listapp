"""Hämtar de valda listorna med jämna mellanrum."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import KIND_TODO, Item, ListappAuthError, ListappClient, ListappError
from .const import CONF_LISTS, DOMAIN

_LOGGER = logging.getLogger(__name__)

UPDATE_INTERVAL = timedelta(seconds=30)


@dataclass(slots=True)
class ListappData:
    """Det senaste läget för de valda listorna."""

    # Titel per list-id. En lista som saknas här är borttagen eller lämnad.
    titles: dict[str, str] = field(default_factory=dict)
    items: dict[str, list[Item]] = field(default_factory=dict)
    # Listtyp per list-id: "shopping" eller "todo".
    kinds: dict[str, str] = field(default_factory=dict)
    # För att göra-listor: namn per användar-id på dem som är med i listan.
    people: dict[str, dict[str, str]] = field(default_factory=dict)


class ListappCoordinator(DataUpdateCoordinator[ListappData]):
    """Hämtar alla valda listor i ett anrop för listor och ett för saker.

    För att göra-listor med tilldelade uppgifter hämtas även namnen på dem som är med.
    """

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
            lists = await self.client.get_lists()
            wanted = set(self.list_ids)
            chosen = [sl for sl in lists if sl.id in wanted]
            titles = {sl.id: sl.title for sl in chosen}
            kinds = {sl.id: sl.kind for sl in chosen}
            items = await self.client.get_items(list(titles))
            people: dict[str, dict[str, str]] = {}
            for list_id, kind in kinds.items():
                if kind == KIND_TODO and any(i.assigned_to for i in items.get(list_id, [])):
                    people[list_id] = await self.client.get_people(list_id)
        except ListappAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ListappError as err:
            raise UpdateFailed(str(err)) from err
        return ListappData(titles=titles, items=items, kinds=kinds, people=people)
