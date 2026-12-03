"""Kortet registreras när frontend finns."""

from __future__ import annotations

import hashlib
from unittest.mock import AsyncMock, MagicMock

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.listapp import CARD_FILE
from custom_components.listapp.const import CARD_URL, DOMAIN


async def test_card_is_registered(hass: HomeAssistant, monkeypatch) -> None:
    from homeassistant.components import frontend

    added: list[str] = []
    monkeypatch.setattr(frontend, "add_extra_js_url", lambda hass, url: added.append(url))
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    hass.config.components.add("frontend")

    assert await async_setup_component(hass, DOMAIN, {})
    (config,) = hass.http.async_register_static_paths.call_args.args[0]
    assert config.url_path == CARD_URL
    assert config.path == str(CARD_FILE)
    card_hash = hashlib.sha256(CARD_FILE.read_bytes()).hexdigest()[:12]
    assert added == [f"{CARD_URL}?v={card_hash}"]
    assert CARD_FILE.is_file()


async def test_no_frontend(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
