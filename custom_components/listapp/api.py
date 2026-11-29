"""Klient för Listapps Supabase-backend.

Integrationen pratar direkt med Supabase: GoTrue för inloggning och PostgREST för
data. Allt går som den inloggade användaren, så databasens regler (RLS) gäller
precis som i appen. Klienten känner bara till handlingslistor.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20)
# Förnya åtkomsttoken så här många sekunder innan den går ut.
TOKEN_MARGIN = 60
MAX_POSITION = 2_147_483_647


class ListappError(Exception):
    """Grundklass för fel från Listapp."""


class ListappConnectionError(ListappError):
    """Servern gick inte att nå eller svarade med ett oväntat fel."""


class ListappAuthError(ListappError):
    """Inloggningen gick inte igenom eller har slutat gälla."""


class ListappInvalidCodeError(ListappAuthError):
    """Koden är fel eller har gått ut."""


class ListappNoAccountError(ListappAuthError):
    """Det finns inget Listapp-konto för e-postadressen."""


class ListappRateLimitError(ListappError):
    """För många försök på kort tid."""


@dataclass(frozen=True, slots=True)
class Session:
    """Resultatet av en lyckad inloggning."""

    user_id: str
    email: str
    access_token: str
    refresh_token: str
    expires_at: float


@dataclass(frozen=True, slots=True)
class ShoppingList:
    """En handlingslista."""

    id: str
    title: str


@dataclass(frozen=True, slots=True)
class Item:
    """En vara i en handlingslista."""

    id: str
    title: str
    note: str | None
    checked: bool
    position: int


def _error_text(data: Any) -> str:
    """Slå ihop felkod och meddelande från GoTrue till en sträng."""
    if isinstance(data, dict):
        parts = [
            str(data[k])
            for k in ("error_code", "error", "msg", "message", "error_description")
            if isinstance(data.get(k), str)
        ]
        if parts:
            return " ".join(parts)
    return str(data)


def _session_from(data: dict[str, Any]) -> Session:
    user = data.get("user") or {}
    return Session(
        user_id=user.get("id", ""),
        email=user.get("email", ""),
        access_token=data["access_token"],
        refresh_token=data["refresh_token"],
        expires_at=data.get("expires_at") or time.time() + int(data.get("expires_in", 3600)),
    )


class ListappAuth:
    """Inloggning med engångskod via e-post (Supabase GoTrue)."""

    def __init__(self, session: aiohttp.ClientSession, url: str, key: str) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._key = key

    async def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            async with self._session.post(
                f"{self._url}/auth/v1/{path}",
                json=payload,
                headers={"apikey": self._key},
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = await resp.text()
                if resp.status < 400:
                    return data
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ListappConnectionError(str(err)) from err

        text = _error_text(data).lower()
        if resp.status == 429 or "rate_limit" in text or "rate limit" in text:
            raise ListappRateLimitError(text)
        if "signups not allowed" in text or "otp_disabled" in text or "user_not_found" in text:
            raise ListappNoAccountError(text)
        if "expired" in text or ("invalid" in text and "otp" in text):
            raise ListappInvalidCodeError(text)
        if resp.status in (400, 401, 403, 422):
            raise ListappAuthError(text)
        raise ListappConnectionError(f"{resp.status}: {text}")

    async def request_code(self, email: str) -> None:
        """Skicka en engångskod till e-postadressen. Skapar inget nytt konto."""
        await self._post("otp", {"email": email.strip(), "create_user": False})

    async def verify_code(self, email: str, code: str) -> Session:
        """Byt koden mot en inloggning."""
        data = await self._post(
            "verify", {"type": "email", "email": email.strip(), "token": code.strip()}
        )
        return _session_from(data)

    async def refresh(self, refresh_token: str) -> Session:
        """Hämta ny åtkomsttoken. Supabase byter ut refresh-token varje gång."""
        try:
            data = await self._post(
                "token?grant_type=refresh_token", {"refresh_token": refresh_token}
            )
        except ListappInvalidCodeError as err:
            # En ogiltig eller utgången refresh-token betyder att man måste logga in igen.
            raise ListappAuthError(str(err)) from err
        return _session_from(data)


TokenCallback = Callable[[Session], Awaitable[None] | None]


class ListappClient:
    """Läser och ändrar handlingslistor som den inloggade användaren."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        key: str,
        refresh_token: str,
        *,
        access_token: str | None = None,
        expires_at: float = 0,
        on_token_update: TokenCallback | None = None,
    ) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._key = key
        self._auth = ListappAuth(session, url, key)
        self._refresh_token = refresh_token
        self._access_token = access_token
        self._expires_at = expires_at
        self._on_token_update = on_token_update
        self._lock = asyncio.Lock()

    @classmethod
    def from_session(
        cls,
        http: aiohttp.ClientSession,
        url: str,
        key: str,
        login: Session,
        on_token_update: TokenCallback | None = None,
    ) -> ListappClient:
        """Skapa en klient direkt efter inloggning."""
        return cls(
            http,
            url,
            key,
            login.refresh_token,
            access_token=login.access_token,
            expires_at=login.expires_at,
            on_token_update=on_token_update,
        )

    @property
    def refresh_token(self) -> str:
        """Den senaste refresh-token. Måste sparas när den ändras."""
        return self._refresh_token

    async def _token(self, *, force: bool = False) -> str:
        async with self._lock:
            if (
                force
                or self._access_token is None
                or time.time() > self._expires_at - TOKEN_MARGIN
            ):
                login = await self._auth.refresh(self._refresh_token)
                self._access_token = login.access_token
                self._refresh_token = login.refresh_token
                self._expires_at = login.expires_at
                if self._on_token_update is not None:
                    result = self._on_token_update(login)
                    if asyncio.iscoroutine(result):
                        await result
            return self._access_token

    async def _rest(
        self,
        method: str,
        table: str,
        *,
        params: dict[str, str] | None = None,
        json: Any = None,
        retry: bool = True,
    ) -> Any:
        token = await self._token()
        headers = {
            "apikey": self._key,
            "Authorization": f"Bearer {token}",
            "Prefer": "return=representation",
        }
        try:
            async with self._session.request(
                method,
                f"{self._url}/rest/v1/{table}",
                params=params,
                json=json,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                if resp.status == 401 and retry:
                    await self._token(force=True)
                    return await self._rest(
                        method, table, params=params, json=json, retry=False
                    )
                if resp.status == 401:
                    raise ListappAuthError(await resp.text())
                if resp.status >= 400:
                    raise ListappConnectionError(f"{resp.status}: {await resp.text()}")
                if resp.status == 204:
                    return None
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ListappConnectionError(str(err)) from err

    async def get_shopping_lists(self) -> list[ShoppingList]:
        """Alla handlingslistor som användaren äger eller är medlem i."""
        rows = await self._rest(
            "GET",
            "lists",
            params={
                "select": "id,title",
                "kind": "eq.shopping",
                "order": "title.asc",
            },
        )
        return [ShoppingList(id=r["id"], title=r["title"]) for r in rows]

    async def get_items(self, list_ids: list[str]) -> dict[str, list[Item]]:
        """Varorna i de angivna listorna, i samma ordning som i appen."""
        result: dict[str, list[Item]] = {list_id: [] for list_id in list_ids}
        if not list_ids:
            return result
        rows = await self._rest(
            "GET",
            "items",
            params={
                "select": "id,list_id,title,note,checked_at,position",
                "list_id": f"in.({','.join(list_ids)})",
                "order": "position.asc,created_at.asc",
            },
        )
        for row in rows:
            result.setdefault(row["list_id"], []).append(
                Item(
                    id=row["id"],
                    title=row["title"],
                    note=row.get("note"),
                    checked=row.get("checked_at") is not None,
                    position=row.get("position") or 0,
                )
            )
        return result

    async def add_item(self, list_id: str, title: str, note: str | None = None) -> Item:
        """Lägg till en vara sist i listan."""
        payload: dict[str, Any] = {
            "list_id": list_id,
            "title": title.strip(),
            # Samma ordningsnyckel som appen använder för nya varor.
            "position": int(time.time() * 1000) % MAX_POSITION,
        }
        if note and note.strip():
            payload["note"] = note.strip()
        rows = await self._rest("POST", "items", json=payload)
        row = rows[0]
        return Item(
            id=row["id"],
            title=row["title"],
            note=row.get("note"),
            checked=row.get("checked_at") is not None,
            position=row.get("position") or 0,
        )

    async def update_item(
        self,
        item_id: str,
        *,
        title: str | None = None,
        note: str | None = None,
        checked: bool | None = None,
        clear_note: bool = False,
        position: int | None = None,
    ) -> None:
        """Ändra namn, anteckning, avbockning eller plats. Databasen sparar vem som bockade av."""
        patch: dict[str, Any] = {}
        if title is not None:
            patch["title"] = title.strip()
        if note is not None or clear_note:
            patch["note"] = note.strip() if note and note.strip() else None
        if checked is not None:
            patch["checked_at"] = datetime.now(UTC).isoformat() if checked else None
        if position is not None:
            patch["position"] = position
        if not patch:
            return
        await self._rest("PATCH", "items", params={"id": f"eq.{item_id}"}, json=patch)

    async def delete_items(self, item_ids: list[str]) -> None:
        """Ta bort varor."""
        if not item_ids:
            return
        await self._rest(
            "DELETE", "items", params={"id": f"in.({','.join(item_ids)})"}
        )
