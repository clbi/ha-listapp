"""Tester för att göra-listorna."""

from __future__ import annotations

from datetime import timedelta

import pytest

from homeassistant.components.todo import DOMAIN as TODO_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.listapp.const import (
    AUTH_APP,
    CONF_AUTH,
    CONF_EMAIL,
    CONF_LISTS,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    DOMAIN,
)

from .conftest import LIST_A, LISTS, REFRESH_URL, REST, USER_ID, token_response

ENTITY = "todo.listapp_claes_example_com_coop"


def row(id_, title, position, checked=False, note=None, list_id=LIST_A):
    return {
        "id": id_, "list_id": list_id, "title": title, "note": note, "position": position,
        "checked_at": "2026-11-29T10:00:00+00:00" if checked else None,
    }


ITEMS = [row("i1", "Mjölk", 100), row("i2", "Bröd", 200, checked=True, note="fullkorn"), row("i3", "Ost", 300)]


@pytest.fixture
def items() -> list[dict]:
    return ITEMS


@pytest.fixture
async def setup(hass: HomeAssistant, aioclient_mock, items):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=USER_ID, title="claes@example.com",
        data={CONF_EMAIL: "claes@example.com", CONF_USER_ID: USER_ID, CONF_REFRESH_TOKEN: "r1", CONF_AUTH: AUTH_APP},
        options={CONF_LISTS: [LIST_A]},
    )
    entry.add_to_hass(hass)
    aioclient_mock.post(REFRESH_URL, json=token_response())
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=items)
    aioclient_mock.post(f"{REST}/items", json=[row("i4", "Smör", 400)])
    aioclient_mock.patch(f"{REST}/items", json=[])
    aioclient_mock.delete(f"{REST}/items", status=204)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


def calls(aioclient_mock, method):
    return [c for c in aioclient_mock.mock_calls if c[0] == method]


async def get_items(hass):
    result = await hass.services.async_call(
        TODO_DOMAIN, "get_items", {}, target={"entity_id": ENTITY},
        blocking=True, return_response=True,
    )
    return result[ENTITY]["items"]


async def test_entity_and_items(hass, aioclient_mock, setup) -> None:
    state = hass.states.get(ENTITY)
    assert state is not None, hass.states.async_entity_ids("todo")
    assert state.state == "2"  # två som inte är avbockade
    assert state.attributes["friendly_name"] == "Listapp (claes@example.com) Coop"
    assert state.attributes["list_kind"] == "shopping"
    assert "assignees" not in state.attributes
    items = await get_items(hass)
    assert [(i["summary"], i["status"]) for i in items] == [
        ("Mjölk", "needs_action"), ("Bröd", "completed"), ("Ost", "needs_action"),
    ]
    assert items[1]["description"] == "fullkorn"
    # Bara den valda listan hämtas.
    assert calls(aioclient_mock, "GET")[-1][1].query["list_id"] == f"in.({LIST_A})"


async def test_add_item(hass, aioclient_mock, setup) -> None:
    await hass.services.async_call(
        TODO_DOMAIN, "add_item", {"item": "Smör"}, target={"entity_id": ENTITY}, blocking=True
    )
    body = calls(aioclient_mock, "POST")[-1][2]
    assert body["title"] == "Smör" and body["list_id"] == LIST_A


async def test_check_and_rename(hass, aioclient_mock, setup) -> None:
    await hass.services.async_call(
        TODO_DOMAIN, "update_item", {"item": "Mjölk", "status": "completed"},
        target={"entity_id": ENTITY}, blocking=True,
    )
    _, url, body, _ = calls(aioclient_mock, "PATCH")[-1]
    assert url.query["id"] == "eq.i1"
    assert body["checked_at"] is not None and "title" not in body

    await hass.services.async_call(
        TODO_DOMAIN, "update_item", {"item": "i3", "rename": "Prästost"},
        target={"entity_id": ENTITY}, blocking=True,
    )
    body = calls(aioclient_mock, "PATCH")[-1][2]
    assert body == {"title": "Prästost"}


async def test_uncheck_and_clear_note(hass, aioclient_mock, setup) -> None:
    await hass.services.async_call(
        TODO_DOMAIN, "update_item", {"item": "Bröd", "status": "needs_action", "description": None},
        target={"entity_id": ENTITY}, blocking=True,
    )
    body = calls(aioclient_mock, "PATCH")[-1][2]
    assert body == {"checked_at": None, "note": None}


async def test_remove_completed(hass, aioclient_mock, setup) -> None:
    await hass.services.async_call(
        TODO_DOMAIN, "remove_completed_items", {}, target={"entity_id": ENTITY}, blocking=True
    )
    assert calls(aioclient_mock, "DELETE")[-1][1].query["id"] == "in.(i2)"


async def _move(hass, hass_ws_client, uid, previous_uid=None):
    client = await hass_ws_client(hass)
    msg = {"type": "todo/item/move", "entity_id": ENTITY, "uid": uid}
    if previous_uid:
        msg["previous_uid"] = previous_uid
    await client.send_json_auto_id(msg)
    resp = await client.receive_json()
    assert resp["success"], resp


async def test_move_between(hass, hass_ws_client, aioclient_mock, setup) -> None:
    await _move(hass, hass_ws_client, "i3", "i1")
    patches = calls(aioclient_mock, "PATCH")
    assert len(patches) == 1
    assert patches[0][1].query["id"] == "eq.i3"
    assert patches[0][2] == {"position": 150}


async def test_move_first(hass, hass_ws_client, aioclient_mock, setup) -> None:
    await _move(hass, hass_ws_client, "i3")
    assert calls(aioclient_mock, "PATCH")[0][2] == {"position": 100 - 1000}


@pytest.mark.parametrize("items", [[row("i1", "A", 5), row("i2", "B", 6), row("i3", "C", 7)]])
async def test_move_without_gap_renumbers(hass, hass_ws_client, aioclient_mock, setup) -> None:
    await _move(hass, hass_ws_client, "i3", "i1")
    patches = {c[1].query["id"]: c[2]["position"] for c in calls(aioclient_mock, "PATCH")}
    assert patches == {"eq.i1": 1000, "eq.i3": 2000, "eq.i2": 3000}


async def test_poll_picks_up_changes_and_removed_list(hass, aioclient_mock, setup) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{REST}/lists", json=[{"id": LIST_A, "title": "Coop Forum"}])
    aioclient_mock.get(f"{REST}/items", json=[row("i9", "Kaffe", 1)])
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "1"
    assert [i["summary"] for i in await get_items(hass)] == ["Kaffe"]

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{REST}/lists", json=[])
    aioclient_mock.get(f"{REST}/items", json=[])
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=62))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_UNAVAILABLE


async def test_write_error_is_shown(hass, aioclient_mock, setup) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=ITEMS)
    aioclient_mock.post(f"{REST}/items", status=403, text="new row violates row-level security policy")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            TODO_DOMAIN, "add_item", {"item": "Smör"}, target={"entity_id": ENTITY}, blocking=True
        )


TODO_LIST = "cccccccc-0000-0000-0000-000000000003"
TODO_ENTITY = "todo.listapp_claes_example_com_stada"


async def test_todo_list_with_assignees(hass: HomeAssistant, aioclient_mock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=USER_ID, title="claes@example.com",
        data={CONF_EMAIL: "claes@example.com", CONF_USER_ID: USER_ID, CONF_REFRESH_TOKEN: "r1", CONF_AUTH: AUTH_APP},
        options={CONF_LISTS: [TODO_LIST]},
    )
    entry.add_to_hass(hass)
    aioclient_mock.post(REFRESH_URL, json=token_response())
    aioclient_mock.get(
        f"{REST}/lists",
        json=[*LISTS, {"id": TODO_LIST, "title": "Städa", "kind": "todo"}],
    )
    aioclient_mock.get(
        f"{REST}/items",
        json=[
            {**row("t1", "Dammsuga", 1000, list_id=TODO_LIST), "assigned_to": USER_ID},
            row("t2", "Diska", 2000, list_id=TODO_LIST),
        ],
    )
    aioclient_mock.post(
        f"{REST}/rpc/list_people", json=[{"user_id": USER_ID, "name": "Claes", "is_owner": True}]
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get(TODO_ENTITY)
    assert state is not None, hass.states.async_entity_ids("todo")
    assert state.state == "2"
    assert state.attributes["list_kind"] == "todo"
    assert state.attributes["assignees"] == {"t1": "Claes"}
