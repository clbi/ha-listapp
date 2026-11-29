"""Gemensamma fixturer."""

from __future__ import annotations

import time

import pytest

from custom_components.listapp.const import SUPABASE_URL

AUTH = f"{SUPABASE_URL}/auth/v1"
REST = f"{SUPABASE_URL}/rest/v1"
USER_ID = "11111111-1111-1111-1111-111111111111"
LIST_A = "aaaaaaaa-0000-0000-0000-000000000001"
LIST_B = "bbbbbbbb-0000-0000-0000-000000000002"


def token_response(refresh: str = "refresh-2", access: str = "access-2") -> dict:
    return {
        "access_token": access,
        "refresh_token": refresh,
        "expires_in": 3600,
        "expires_at": int(time.time()) + 3600,
        "user": {"id": USER_ID, "email": "claes@example.com"},
    }


LISTS = [{"id": LIST_A, "title": "Coop"}, {"id": LIST_B, "title": "Hemma"}]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Låt testerna ladda integrationen från custom_components."""
    yield
