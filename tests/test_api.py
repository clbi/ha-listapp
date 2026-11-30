"""Tester för Supabase-klienten."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.listapp.api import (
    ListappAuth,
    ListappAuthError,
    ListappClient,
    ListappInvalidCodeError,
    ListappInvalidPasswordError,
    ListappNoAccountError,
    ListappRateLimitError,
)
from custom_components.listapp.const import SUPABASE_KEY, SUPABASE_URL

from .conftest import AUTH, LIST_A, LIST_B, LISTS, REST, USER_ID, token_response


async def test_request_code_does_not_create_user(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.post(f"{AUTH}/otp", json={})
    auth = ListappAuth(async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY)
    await auth.request_code(" claes@example.com ")
    _, _, body, headers = aioclient_mock.mock_calls[0]
    assert body == {"email": "claes@example.com", "create_user": False}
    assert headers["apikey"] == SUPABASE_KEY


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (422, {"error_code": "otp_disabled", "msg": "Signups not allowed for otp"}, ListappNoAccountError),
        (429, {"error_code": "over_email_send_rate_limit", "msg": "rate limit"}, ListappRateLimitError),
    ],
)
async def test_request_code_errors(hass, aioclient_mock, status, body, error) -> None:
    aioclient_mock.post(f"{AUTH}/otp", status=status, json=body)
    auth = ListappAuth(async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY)
    with pytest.raises(error):
        await auth.request_code("claes@example.com")


async def test_verify_code(hass, aioclient_mock) -> None:
    aioclient_mock.post(f"{AUTH}/verify", json=token_response())
    auth = ListappAuth(async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY)
    login = await auth.verify_code("claes@example.com", " 123456 ")
    assert login.user_id == USER_ID
    assert login.refresh_token == "refresh-2"
    assert aioclient_mock.mock_calls[0][2]["token"] == "123456"


async def test_sign_in_password(hass, aioclient_mock) -> None:
    aioclient_mock.post(f"{AUTH}/token?grant_type=password", json=token_response())
    auth = ListappAuth(async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY)
    login = await auth.sign_in_password(" claes@example.com ", "hemligt123")
    assert login.user_id == USER_ID
    assert aioclient_mock.mock_calls[0][2] == {"email": "claes@example.com", "password": "hemligt123"}


async def test_sign_in_wrong_password(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        f"{AUTH}/token?grant_type=password", status=400,
        json={"code": 400, "error_code": "invalid_credentials", "msg": "Invalid login credentials"},
    )
    auth = ListappAuth(async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY)
    with pytest.raises(ListappInvalidPasswordError):
        await auth.sign_in_password("claes@example.com", "fel")


async def test_lists_with_kind_and_people(hass, aioclient_mock) -> None:
    client = ListappClient(
        async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY, "r", access_token="a", expires_at=9e12
    )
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
        f"{AUTH}/verify",
        status=403,
        json={"code": 403, "error_code": "otp_expired", "msg": "Token has expired or is invalid"},
    )
    auth = ListappAuth(async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY)
    with pytest.raises(ListappInvalidCodeError):
        await auth.verify_code("claes@example.com", "000000")


async def test_client_refreshes_and_reports_new_token(hass, aioclient_mock) -> None:
    aioclient_mock.post(f"{AUTH}/token?grant_type=refresh_token", json=token_response())
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    saved = []
    client = ListappClient(
        async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY, "refresh-1",
        on_token_update=lambda login: saved.append(login.refresh_token),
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
        f"{AUTH}/token?grant_type=refresh_token",
        status=400,
        json={"error_code": "refresh_token_not_found", "msg": "Invalid Refresh Token: Refresh Token Not Found"},
    )
    client = ListappClient(async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY, "gone")
    with pytest.raises(ListappAuthError):
        await client.get_lists()


async def test_items_crud(hass, aioclient_mock) -> None:
    session = async_get_clientsession(hass)
    client = ListappClient(
        session, SUPABASE_URL, SUPABASE_KEY, "r", access_token="a", expires_at=9e12
    )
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
    client = ListappClient(
        async_get_clientsession(hass), SUPABASE_URL, SUPABASE_KEY, "r", access_token="old", expires_at=9e12
    )
    aioclient_mock.get(f"{REST}/lists", status=401, text="JWT expired")
    aioclient_mock.post(f"{AUTH}/token?grant_type=refresh_token", json=token_response())
    with pytest.raises(ListappAuthError):
        await client.get_lists()
    # lists (401) -> token -> lists igen (401) -> fel
    assert [c[1].path for c in aioclient_mock.mock_calls] == [
        "/rest/v1/lists", "/auth/v1/token", "/rest/v1/lists",
    ]
