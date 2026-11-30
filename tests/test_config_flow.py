"""Tester för inställningsflödet och uppstarten."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.listapp.const import (
    CONF_EMAIL,
    CONF_LISTS,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    DOMAIN,
)

from .conftest import AUTH, LIST_A, LIST_B, LISTS, REST, USER_ID, token_response

TOKEN_URL = f"{AUTH}/token?grant_type=refresh_token"


def mock_login(aioclient_mock, lists=LISTS) -> None:
    aioclient_mock.post(f"{AUTH}/otp", json={})
    aioclient_mock.post(f"{AUTH}/verify", json=token_response("refresh-1", "access-1"))
    aioclient_mock.get(f"{REST}/lists", json=lists)
    aioclient_mock.get(f"{REST}/items", json=[])


def make_entry(hass, refresh="refresh-1") -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USER_ID,
        title="claes@example.com",
        data={CONF_EMAIL: "claes@example.com", CONF_USER_ID: USER_ID, CONF_REFRESH_TOKEN: refresh},
        options={CONF_LISTS: [LIST_A]},
    )
    entry.add_to_hass(hass)
    return entry


async def test_full_flow(hass: HomeAssistant, aioclient_mock) -> None:
    mock_login(aioclient_mock)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "Claes@Example.com "}
    )
    assert result["step_id"] == "code"
    assert result["description_placeholders"] == {"email": "claes@example.com"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456"})
    assert result["step_id"] == "lists"

    aioclient_mock.post(TOKEN_URL, json=token_response())
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LISTS: [LIST_B]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == USER_ID
    assert result["data"][CONF_REFRESH_TOKEN] == "refresh-1"
    assert result["options"] == {CONF_LISTS: [LIST_B]}
    await hass.async_block_till_done()
    assert result["result"].state is ConfigEntryState.LOADED


async def test_password_flow(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.post(f"{AUTH}/token?grant_type=password", json=token_response("refresh-1", "access-1"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=[])
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "claes@example.com", "password": "hemligt123"}
    )
    assert result["step_id"] == "lists"
    # Ingen kod skickades.
    assert not [c for c in aioclient_mock.mock_calls if c[1].path.endswith("/otp")]

    aioclient_mock.post(TOKEN_URL, json=token_response())
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_LISTS: [LIST_A]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_REFRESH_TOKEN] == "refresh-1"
    assert "password" not in result["data"]


async def test_wrong_password_can_retry(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        f"{AUTH}/token?grant_type=password", status=400,
        json={"error_code": "invalid_credentials", "msg": "Invalid login credentials"},
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "claes@example.com", "password": "fel"}
    )
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "invalid_password"}


async def test_password_login_already_configured(hass, aioclient_mock) -> None:
    make_entry(hass)
    aioclient_mock.post(f"{AUTH}/token?grant_type=password", json=token_response("refresh-1", "access-1"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "claes@example.com", "password": "hemligt123"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_wrong_code_can_retry(hass, aioclient_mock) -> None:
    aioclient_mock.post(f"{AUTH}/otp", json={})
    aioclient_mock.post(
        f"{AUTH}/verify", status=403,
        json={"error_code": "otp_expired", "msg": "Token has expired or is invalid"},
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_EMAIL: "claes@example.com"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "000000"})
    assert result["step_id"] == "code"
    assert result["errors"] == {"base": "invalid_code"}


async def test_no_account(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        f"{AUTH}/otp", status=422,
        json={"error_code": "otp_disabled", "msg": "Signups not allowed for otp"},
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_EMAIL: "ny@example.com"})
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "no_account"}


async def test_no_lists(hass, aioclient_mock) -> None:
    mock_login(aioclient_mock, lists=[])
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_EMAIL: "claes@example.com"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_lists"


async def test_already_configured(hass, aioclient_mock) -> None:
    make_entry(hass)
    mock_login(aioclient_mock)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_EMAIL: "claes@example.com"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_setup_saves_rotated_token(hass, aioclient_mock) -> None:
    entry = make_entry(hass)
    aioclient_mock.post(TOKEN_URL, json=token_response("refresh-2"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=[])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_REFRESH_TOKEN] == "refresh-2"


async def test_expired_login_starts_reauth(hass, aioclient_mock) -> None:
    entry = make_entry(hass, refresh="gone")
    aioclient_mock.post(
        TOKEN_URL, status=400,
        json={"error_code": "refresh_token_not_found", "msg": "Invalid Refresh Token"},
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]

    aioclient_mock.clear_requests()
    mock_login(aioclient_mock)
    aioclient_mock.post(TOKEN_URL, json=token_response("refresh-3"))
    flow_id = flows[0]["flow_id"]
    result = await hass.config_entries.flow.async_configure(flow_id, {})
    assert result["step_id"] == "code"
    result = await hass.config_entries.flow.async_configure(flow_id, {"code": "123456"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_options_flow(hass, aioclient_mock) -> None:
    entry = make_entry(hass)
    aioclient_mock.post(TOKEN_URL, json=token_response())
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=[])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_LISTS: [LIST_A, LIST_B]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == {CONF_LISTS: [LIST_A, LIST_B]}
    assert entry.state is ConfigEntryState.LOADED


async def test_reauth_with_password(hass, aioclient_mock) -> None:
    entry = make_entry(hass, refresh="gone")
    aioclient_mock.post(
        TOKEN_URL, status=400,
        json={"error_code": "refresh_token_not_found", "msg": "Invalid Refresh Token"},
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress()

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{AUTH}/token?grant_type=password", json=token_response("refresh-4", "access-4"))
    aioclient_mock.post(TOKEN_URL, json=token_response("refresh-5"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=[])
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"password": "hemligt123"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
