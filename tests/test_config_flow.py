"""Tester för inställningsflödet och uppstarten."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.listapp.const import (
    AUTH_APP,
    CONF_AUTH,
    CONF_EMAIL,
    CONF_LISTS,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    DOMAIN,
)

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



def mock_login(aioclient_mock, lists=LISTS) -> None:
    aioclient_mock.post(SEND_CODE_URL, json={})
    aioclient_mock.post(VERIFY_URL, json=token_response("refresh-1", "access-1"))
    aioclient_mock.get(f"{REST}/lists", json=lists)
    aioclient_mock.get(f"{REST}/items", json=[])


def make_entry(hass, refresh="refresh-1", auth=AUTH_APP) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USER_ID,
        title="claes@example.com",
        data={
            CONF_EMAIL: "claes@example.com",
            CONF_USER_ID: USER_ID,
            CONF_REFRESH_TOKEN: refresh,
            **({CONF_AUTH: auth} if auth else {}),
        },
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

    aioclient_mock.post(REFRESH_URL, json=token_response())
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LISTS: [LIST_B]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == USER_ID
    assert result["data"][CONF_REFRESH_TOKEN] == "refresh-1"
    assert result["data"][CONF_AUTH] == AUTH_APP
    assert result["options"] == {CONF_LISTS: [LIST_B]}
    await hass.async_block_till_done()
    assert result["result"].state is ConfigEntryState.LOADED


async def test_password_flow(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.post(LOGIN_URL, json=token_response("refresh-1", "access-1"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=[])
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "claes@example.com", "password": "hemligt123"}
    )
    assert result["step_id"] == "lists"
    # Ingen kod skickades.
    assert not [c for c in aioclient_mock.mock_calls if c[1].path.endswith("/otp")]

    aioclient_mock.post(REFRESH_URL, json=token_response())
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_LISTS: [LIST_A]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_REFRESH_TOKEN] == "refresh-1"
    assert "password" not in result["data"]


async def test_wrong_password_can_retry(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        LOGIN_URL, status=400,
        json={"error": "Fel e-post eller lösenord.", "code": "invalid_credentials"},
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "claes@example.com", "password": "fel"}
    )
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "invalid_password"}


async def test_password_login_already_configured(hass, aioclient_mock) -> None:
    make_entry(hass)
    aioclient_mock.post(LOGIN_URL, json=token_response("refresh-1", "access-1"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "claes@example.com", "password": "hemligt123"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_wrong_code_can_retry(hass, aioclient_mock) -> None:
    aioclient_mock.post(SEND_CODE_URL, json={})
    aioclient_mock.post(
        VERIFY_URL, status=400,
        json={"error": "Koden stämmer inte eller har gått ut.", "code": "invalid_code"},
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_EMAIL: "claes@example.com"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "000000"})
    assert result["step_id"] == "code"
    assert result["errors"] == {"base": "invalid_code"}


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
    aioclient_mock.post(REFRESH_URL, json=token_response("refresh-2"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=[])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_REFRESH_TOKEN] == "refresh-2"


async def test_expired_login_starts_reauth(hass, aioclient_mock) -> None:
    entry = make_entry(hass, refresh="gone")
    aioclient_mock.post(
        REFRESH_URL, status=401,
        json={"error": "Du har blivit utloggad. Logga in igen.", "code": "invalid_grant"},
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]

    aioclient_mock.clear_requests()
    mock_login(aioclient_mock)
    aioclient_mock.post(REFRESH_URL, json=token_response("refresh-3"))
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
    aioclient_mock.post(REFRESH_URL, json=token_response())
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
        REFRESH_URL, status=401,
        json={"error": "Du har blivit utloggad. Logga in igen.", "code": "invalid_grant"},
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress()

    aioclient_mock.clear_requests()
    aioclient_mock.post(LOGIN_URL, json=token_response("refresh-4", "access-4"))
    aioclient_mock.post(REFRESH_URL, json=token_response("refresh-5"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=[])
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"password": "hemligt123"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_old_supabase_login_is_moved_over(hass, aioclient_mock) -> None:
    """En installation från 0.2 byter sin Supabase-token mot en egen, utan ny inloggning."""
    entry = make_entry(hass, refresh="supabase-refresh", auth=None)
    aioclient_mock.post(BRIDGE_URL, json=token_response("own-1", "access-1"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=[])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_REFRESH_TOKEN] == "own-1"
    assert entry.data[CONF_AUTH] == AUTH_APP
    assert aioclient_mock.mock_calls[0][2] == {"refresh_token": "supabase-refresh"}
    # Inget anrop mot refresh: åtkomsttoken från bytet används direkt.
    assert all(c[1].query.get("action") != "refresh" for c in aioclient_mock.mock_calls)


async def test_old_login_retries_when_app_not_ready(hass, aioclient_mock) -> None:
    """Har appen inte egen inloggning än försöker integrationen igen senare."""
    entry = make_entry(hass, refresh="supabase-refresh", auth=None)
    aioclient_mock.post(BRIDGE_URL, status=404, text="Not found")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.data[CONF_REFRESH_TOKEN] == "supabase-refresh"
    assert hass.config_entries.flow.async_progress() == []


async def test_old_login_rejected_starts_reauth(hass, aioclient_mock) -> None:
    entry = make_entry(hass, refresh="gone", auth=None)
    aioclient_mock.post(
        BRIDGE_URL, status=401, json={"error": "Logga in igen.", "code": "invalid_grant"}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]

    aioclient_mock.clear_requests()
    aioclient_mock.post(LOGIN_URL, json=token_response("refresh-4", "access-4"))
    aioclient_mock.post(REFRESH_URL, json=token_response("refresh-5"))
    aioclient_mock.get(f"{REST}/lists", json=LISTS)
    aioclient_mock.get(f"{REST}/items", json=[])
    result = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], {"password": "hemligt123"})
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_AUTH] == AUTH_APP
