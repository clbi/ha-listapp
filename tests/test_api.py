"""Tester för Listapp-klienten."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.listapp.api import (
    ListappAuth,
    ListappAuthError,
    ListappClient,
    ListappConnectionError,
    ListappInvalidCodeError,
    ListappInvalidPasswordError,
    ListappRateLimitError,
)
from custom_components.listapp.const import APP_URL, DATA_KEY, DATA_URL

from .conftest import (
    BRIDGE_URL,
    LIST_A,
    LIST_B,
    LISTS,
    LOGIN_URL,
    REFRESH_URL,
    REST,
    SEND_CODE_URL,
    USER_ID,
    VERIFY_URL,
    token_response,
)


def make_auth(hass) -> ListappAuth:
    return ListappAuth(async_get_clientsession(hass), APP_URL)


def make_client(hass, refresh="r", **kwargs) -> ListappClient:
    return ListappClient(
        async_get_clientsession(hass), make_auth(hass), DATA_URL, DATA_KEY, refresh, **kwargs
    )


async def test_request_code(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.post(SEND_CODE_URL, json={"sent": True})
    await make_auth(hass).request_code(" claes@example.com ")
    _, url, body, _ = aioclient_mock.mock_calls[0]
    assert url.path == "/api/auth"
    assert url.query["action"] == "send-code"
    assert body == {"email": "claes@example.com"}


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (429, {"error": "För många försök."}, ListappRateLimitError),
        (400, {"error": "Skriv en giltig e-postadress."}, ListappAuthError),
        # Appen har inte egen inloggning (än): försök igen senare, logga inte ut.
        (404, "Not found", ListappConnectionError),
        (500, {"error": "Något gick fel. Försök igen."}, ListappConnectionError),
    ],
)
async def test_request_code_errors(hass, aioclient_mock, status, body, error) -> None:
    if isinstance(body, str):
        aioclient_mock.post(SEND_CODE_URL, status=status, text=body)
    else:
        aioclient_mock.post(SEND_CODE_URL, status=status, json=body)
    with pytest.raises(error):
        await make_auth(hass).request_code("claes@example.com")


async def test_verify_code(hass, aioclient_mock) -> None:
    aioclient_mock.post(VERIFY_URL, json=token_response())
    login = await make_auth(hass).verify_code("claes@example.com", " 123456 ")
    assert login.user_id == USER_ID
    assert login.refresh_token == "refresh-2"
    assert aioclient_mock.mock_calls[0][2] == {"email": "claes@example.com", "code": "123456"}


async def test_sign_in_password(hass, aioclient_mock) -> None:
    aioclient_mock.post(LOGIN_URL, json=token_response())
    login = await make_auth(hass).sign_in_password(" claes@example.com ", "hemligt123")
    assert login.user_id == USER_ID
    assert aioclient_mock.mock_calls[0][2] == {"email": "claes@example.com", "password": "hemligt123"}


async def test_sign_in_wrong_password(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        LOGIN_URL, status=400,
        json={"error": "Fel e-post eller lösenord.", "code": "invalid_credentials"},
    )
    with pytest.raises(ListappInvalidPasswordError):
        await make_auth(hass).sign_in_password("claes@example.com", "fel")


async def test_bridge(hass, aioclient_mock) -> None:
    aioclient_mock.post(BRIDGE_URL, json=token_response("own-refresh"))
    login = await make_auth(hass).bridge("supabase-refresh")
    assert login.refresh_token == "own-refresh"
    assert aioclient_mock.mock_calls[0][2] == {"refresh_token": "supabase-refresh"}


async def test_bridge_rejected(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        BRIDGE_URL, status=401, json={"error": "Logga in igen.", "code": "invalid_grant"}
    )
    with pytest.raises(ListappAuthError):
        await make_auth(hass).bridge("gone")


async def test_lists_with_kind_and_people(hass, aioclient_mock) -> None:
    client = make_client(hass, access_token="a", expires_at=9e12)
    aioclient_mock.get(
        f"{REST}/lists",
        json=[{"id": LIST_A, "title": "Coop", "kind": "shopping"}, {"id": LIST_B, "title": "Städa", "kind": "todo"}],
    )
    lists = await client.get_lists()
    assert [(sl.title, sl.kind) for sl in lists] == [("Coop", "shopping"), ("Städa", "todo")]

    aioclient_mock.post(
        f"{REST}/rpc/list_people",
        json=[{"user_id": USER_ID, "name": "Claes", "is_owner": True}],
    )
    assert await client.get_people(LIST_B) == {USER_ID: "Claes"}
    assert aioclient_mock.mock_calls[-1][2] == {"p_list_id": LIST_B}


async def test_verify_wrong_code(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        VERIFY_URL, status=400,
        json={"error": "Koden stämmer inte eller har gått ut. Be om en ny kod.", "code": "invalid_code"},
    )
    with pytest.raises(ListappInvalidCodeError):
        await make_auth(hass).verify_code("claes@example.com", "000000")


async def test_client_refreshes_and_reports_new_token(hass, aioclient_mock) -> None:
    aioclient_mock.post(REFRESH_URL, json=token_response())
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    saved = []
    client = make_client(
        hass, "refresh-1", on_token_update=lambda login: saved.append(login.refresh_token)
    )
    lists = await client.get_lists()
    assert [sl.title for sl in lists] == ["Coop", "Hemma"]
    assert saved == ["refresh-2"]
    assert client.refresh_token == "refresh-2"
    assert aioclient_mock.mock_calls[0][2] == {"refresh_token": "refresh-1"}
    method, url, _, headers = aioclient_mock.mock_calls[1]
    assert url.query["kind"] == "in.(shopping,todo)"
    assert headers["Authorization"] == "Bearer access-2"

    # Token är fortfarande giltig: ingen ny förnyelse.
    await client.get_lists()
    assert aioclient_mock.call_count == 3


async def test_client_invalid_refresh_token(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        REFRESH_URL,
        status=401,
        json={"error": "Du har blivit utloggad. Logga in igen.", "code": "invalid_grant"},
    )
    client = make_client(hass, "gone")
    with pytest.raises(ListappAuthError):
        await client.get_lists()


async def test_items_crud(hass, aioclient_mock) -> None:
    client = make_client(hass, access_token="a", expires_at=9e12)
    aioclient_mock.get(
        f"{REST}/items",
        json=[
            {"id": "i1", "list_id": LIST_A, "title": "Mjölk", "note": None, "checked_at": None, "position": 1},
            {"id": "i2", "list_id": LIST_A, "title": "Bröd", "note": "fullkorn", "checked_at": "2026-11-29T10:00:00Z", "position": 2},
        ],
    )
    items = await client.get_items([LIST_A, LIST_B])
    assert [i.title for i in items[LIST_A]] == ["Mjölk", "Bröd"]
    assert items[LIST_A][1].checked is True
    assert items[LIST_B] == []
    assert aioclient_mock.mock_calls[-1][1].query["list_id"] == f"in.({LIST_A},{LIST_B})"

    aioclient_mock.post(
        f"{REST}/items",
        json=[{"id": "i3", "list_id": LIST_A, "title": "Ost", "note": None, "checked_at": None, "position": 5}],
    )
    item = await client.add_item(LIST_A, " Ost ")
    assert item.id == "i3"
    body = aioclient_mock.mock_calls[-1][2]
    # Platsen sätts av databasen så att nya saker hamnar sist, som i appen.
    assert body == {"list_id": LIST_A, "title": "Ost"}

    aioclient_mock.patch(f"{REST}/items", json=[])
    await client.update_item("i1", checked=True)
    _, url, body, _ = aioclient_mock.mock_calls[-1]
    assert url.query["id"] == "eq.i1"
    assert body["checked_at"] is not None
    await client.update_item("i1", checked=False, title="Havremjölk")
    assert aioclient_mock.mock_calls[-1][2] == {"title": "Havremjölk", "checked_at": None}

    aioclient_mock.delete(f"{REST}/items", status=204)
    await client.delete_items(["i1", "i2"])
    assert aioclient_mock.mock_calls[-1][1].query["id"] == "in.(i1,i2)"


async def test_retry_once_on_401(hass, aioclient_mock) -> None:
    client = make_client(hass, access_token="old", expires_at=9e12)
    aioclient_mock.get(f"{REST}/lists", status=401, text="JWT expired")
    aioclient_mock.post(REFRESH_URL, json=token_response())
    with pytest.raises(ListappAuthError):
        await client.get_lists()
    # lists (401) -> token -> lists igen (401) -> fel
    assert [c[1].path for c in aioclient_mock.mock_calls] == [
        "/rest/v1/lists", "/api/auth", "/rest/v1/lists",
    ]
