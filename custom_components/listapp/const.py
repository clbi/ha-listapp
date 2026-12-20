"""Konstanter för Listapp-integrationen."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "listapp"

# Appen. Inloggningen går via dess egen inloggning (/api/auth).
APP_URL: Final = "https://listapp-black.vercel.app"

# Databasens REST-gränssnitt (PostgREST), i dag hos Supabase. Den publika
# (publishable) nyckeln är gjord för att ligga i klienter; det är databasens
# regler (RLS) som skyddar datan. Flyttas databasen ändras bara de här två.
DATA_URL: Final = "https://dgjeiapcguxbwumdczgp.supabase.co"
DATA_KEY: Final = "sb_publishable_iMcOUUtt1m4Avf7O8HqRgA_BZFa2Ihk"

CONF_EMAIL: Final = "email"
CONF_CODE: Final = "code"
CONF_PASSWORD: Final = "password"
CONF_USER_ID: Final = "user_id"
CONF_REFRESH_TOKEN: Final = "refresh_token"
# Vem refresh-token kommer från. Saknas den är det en Supabase Auth-token från
# version 0.2 och äldre, som byts mot en egen vid start.
CONF_AUTH: Final = "auth"
AUTH_APP: Final = "app"
CONF_LISTS: Final = "lists"

# Adressen som Listapp-kortet serveras på.
CARD_URL: Final = "/listapp/listapp-card.js"
