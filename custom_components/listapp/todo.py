"""Handlingslistor och att göra-listor från Listapp som att göra-listor i HA."""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import replace
from typing import Any, TypeVar

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ListappConfigEntry
from .api import KIND_SHOPPING, Item, ListappAuthError, ListappError
from .const import CONF_EMAIL, CONF_USER_ID, DOMAIN
from .coordinator import ListappCoordinator

PARALLEL_UPDATES = 0

# Avstånd mellan varor när listan numreras om. Positionen är en int4 i databasen.
_STEP = 1000
_MIN_POSITION = -2_147_483_648
_MAX_POSITION = 2_147_483_647

T = TypeVar("T")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ListappConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """En entitet per vald lista."""
    coordinator = entry.runtime_data
    async_add_entities(
        ListappTodoList(coordinator, entry, list_id) for list_id in coordinator.list_ids
    )


def _to_todo(item: Item) -> TodoItem:
    return TodoItem(
        uid=item.id,
        summary=item.title,
        description=item.note,
        status=TodoItemStatus.COMPLETED if item.checked else TodoItemStatus.NEEDS_ACTION,
    )


class ListappTodoList(CoordinatorEntity[ListappCoordinator], TodoListEntity):
    """En handlingslista eller att göra-lista i Listapp."""

    _attr_has_entity_name = True
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.MOVE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(
        self, coordinator: ListappCoordinator, entry: ListappConfigEntry, list_id: str
    ) -> None:
        super().__init__(coordinator)
        self._list_id = list_id
        user_id = entry.data[CONF_USER_ID]
        self._attr_unique_id = f"{user_id}_{list_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, user_id)},
            name=f"Listapp ({entry.data.get(CONF_EMAIL, '')})".replace(" ()", ""),
            manufacturer="Listapp",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def name(self) -> str | None:
        """Listans namn som det heter i appen."""
        return self.coordinator.data.titles.get(self._list_id, "Listapp")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Listans id och typ, och vem uppgifterna i en att göra-lista är tilldelade."""
        data = self.coordinator.data
        attrs: dict[str, Any] = {
            "list_id": self._list_id,
            "list_kind": data.kinds.get(self._list_id, KIND_SHOPPING),
        }
        people = data.people.get(self._list_id)
        if people is not None:
            # uid -> namn, för kortet. Bara uppgifter som är tilldelade någon.
            attrs["assignees"] = {
                i.id: people.get(i.assigned_to, "")
                for i in self._items
                if i.assigned_to
            }
        return attrs

    @property
    def available(self) -> bool:
        """Otillgänglig om listan tagits bort eller man lämnat den."""
        return super().available and self._list_id in self.coordinator.data.titles

    @property
    def todo_items(self) -> list[TodoItem] | None:
        """Varorna i samma ordning som i appen."""
        return [_to_todo(i) for i in self._items]

    @property
    def _items(self) -> list[Item]:
        return self.coordinator.data.items.get(self._list_id, [])

    @callback
    def _set_items(self, items: list[Item]) -> None:
        # Visa ändringen direkt i HA; nästa hämtning bekräftar den.
        self.coordinator.data.items[self._list_id] = items
        self.async_write_ha_state()

    async def _call(self, coro: Awaitable[T]) -> T:
        try:
            return await coro
        except ListappAuthError as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(f"Inloggningen till Listapp har gått ut: {err}") from err
        except ListappError as err:
            await self.coordinator.async_request_refresh()
            raise HomeAssistantError(f"Listapp svarade med ett fel: {err}") from err

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Lägg till en vara."""
        if not item.summary or not item.summary.strip():
            raise HomeAssistantError("Det måste finnas ett namn")
        created = await self._call(
            self.coordinator.client.add_item(self._list_id, item.summary, item.description)
        )
        if item.status == TodoItemStatus.COMPLETED:
            await self._call(self.coordinator.client.update_item(created.id, checked=True))
            created = replace(created, checked=True)
        self._set_items([*self._items, created])
        await self.coordinator.async_request_refresh()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Byt namn, anteckning eller bocka av."""
        current = next((i for i in self._items if i.id == item.uid), None)
        if current is None:
            raise HomeAssistantError("Varan finns inte längre i listan")
        title = item.summary.strip() if item.summary else None
        checked = item.status == TodoItemStatus.COMPLETED if item.status else None
        note = item.description.strip() if item.description else None
        await self._call(
            self.coordinator.client.update_item(
                current.id,
                title=title if title and title != current.title else None,
                checked=checked if checked is not None and checked != current.checked else None,
                note=note,
                clear_note=note is None and current.note is not None,
            )
        )
        updated = replace(
            current,
            title=title or current.title,
            note=note,
            checked=current.checked if checked is None else checked,
        )
        self._set_items([updated if i.id == current.id else i for i in self._items])
        await self.coordinator.async_request_refresh()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Ta bort varor, till exempel alla avbockade."""
        await self._call(self.coordinator.client.delete_items(uids))
        gone = set(uids)
        self._set_items([i for i in self._items if i.id not in gone])
        await self.coordinator.async_request_refresh()

    async def async_move_todo_item(
        self, uid: str, previous_uid: str | None = None
    ) -> None:
        """Flytta en vara. Bara den flyttade varan ändras om det finns plats."""
        items = list(self._items)
        moving = next((i for i in items if i.id == uid), None)
        if moving is None:
            raise HomeAssistantError("Varan finns inte längre i listan")
        items.remove(moving)
        index = 0
        if previous_uid is not None:
            prev = next((n for n, i in enumerate(items) if i.id == previous_uid), None)
            if prev is None:
                raise HomeAssistantError("Varan att flytta efter finns inte i listan")
            index = prev + 1
        items.insert(index, moving)

        before = items[index - 1].position if index > 0 else None
        after = items[index + 1].position if index + 1 < len(items) else None
        if before is None and after is None:
            return
        if before is None:
            new = after - _STEP
        elif after is None:
            new = before + _STEP
        else:
            new = (before + after) // 2
        changes: dict[str, int] = {uid: new}
        if (
            (before is not None and new <= before)
            or (after is not None and new >= after)
            or not _MIN_POSITION <= new <= _MAX_POSITION
        ):
            # Ingen plats emellan: numrera om hela listan.
            changes = {
                i.id: (n + 1) * _STEP
                for n, i in enumerate(items)
                if i.position != (n + 1) * _STEP
            }

        for item_id, position in changes.items():
            await self._call(self.coordinator.client.update_item(item_id, position=position))
        self._set_items(
            [replace(i, position=changes.get(i.id, i.position)) for i in items]
        )
        await self.coordinator.async_request_refresh()

