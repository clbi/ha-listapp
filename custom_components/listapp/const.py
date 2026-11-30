"""Konstanter för Listapp-integrationen."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "listapp"

# Listapps Supabase-projekt. Den publika (publishable) nyckeln är gjord för att
# ligga i klienter; det är databasens regler (RLS) som skyddar datan.
SUPABASE_URL: Final = "https://dgjeiapcguxbwumdczgp.supabase.co"
SUPABASE_KEY: Final = "sb_publishable_iMcOUUtt1m4Avf7O8HqRgA_BZFa2Ihk"

CONF_EMAIL: Final = "email"
CONF_CODE: Final = "code"
CONF_PASSWORD: Final = "password"
CONF_USER_ID: Final = "user_id"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_LISTS: Final = "lists"

# Adressen som Listapp-kortet serveras på.
CARD_URL: Final = "/listapp/listapp-card.js"
