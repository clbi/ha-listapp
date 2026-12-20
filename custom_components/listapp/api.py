"""Klient för Listapp.

Inloggningen går via appens egen inloggning (``/api/auth``) och datan via databasens
REST-gränssnitt (PostgREST). Allt går som den inloggade användaren, så databasens regler (RLS) gäller
precis som i appen. Klienten känner till handlingslistor och att göra-listor;
önskelistor hämtas aldrig, så inga avbockningar i dem kan läcka till ägaren.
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


class ListappError(Exception):
    """Grundklass för fel från Listapp."""


class ListappConnectionError(ListappError):
    """Servern gick inte att nå eller svarade med ett oväntat fel."""


class ListappAuthError(ListappError):
    """Inloggningen gick inte igenom eller har slutat gälla."""


class ListappInvalidCodeError(ListappAuthError):
    """Koden är fel eller har gått ut."""


class ListappInvalidPasswordError(ListappAuthError):
    """Fel e-post eller lösenord."""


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


# Listtyper som går att använda i Home Assistant. Önskelistor ("wish") är
# medvetet uteslutna: där ska ägaren inte se vad andra har bockat av.
KIND_SHOPPING = "shopping"
KIND_TODO = "todo"
SUPPORTED_KINDS = (KIND_SHOPPING, KIND_TODO)


@dataclass(frozen=True, slots=True)
class ListappList:
    """En handlingslista eller att göra-lista."""

    id: str
    title: str
    kind: str = KIND_SHOPPING


@dataclass(frozen=True, slots=True)
class Item:
    """En vara eller uppgift i en lista."""

    id: str
    title: str
    note: str | None
    checked: bool
    position: int
    assigned_to: str | None = None


def _item_from(row: dict[str, Any]) -> Item:
    return Item(
        id=row["id"],
        title=row["title"],
        note=row.get("note"),
        checked=row.get("checked_at") is not None,
        position=row.get("position") or 0,
        assigned_to=row.get("assigned_to"),
    )


def _error_parts(data: Any) -> tuple[str, str]:
    """Felkod och meddelande från appens svar ({"error": ..., "code": ...})."""
    if isinstance(data, dict):
        code = data.get("code")
        message = data.get("error")
        return (
            code if isinstance(code, str) else "",
            message if isinstance(message, str) else str(data),
        )
    return "", str(data)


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
    """Inloggning med lösenord eller engångskod via e-post, mot Listapps egen inloggning.

    Appen (``/api/auth``) ger samma slags token som Supabase gjorde, så databasen
    godtar dem både medan den ligger hos Supabase och efter en flytt.
    """

    def __init__(self, session: aiohttp.ClientSession, app_url: str) -> None:
        self._session = session
        self._url = app_url.rstrip("/")

    async def _post(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            async with self._session.post(
                f"{self._url}/api/auth",
                params={"action": action},
                json=payload,
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = await resp.text()
                if resp.status < 400 and isinstance(data, dict):
                    return data
                status = resp.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ListappConnectionError(str(err)) from err

        code, message = _error_parts(data)
        text = f"{status} {code}: {message}".strip()
        if code == "invalid_credentials":
            raise ListappInvalidPasswordError(text)
        if code == "invalid_code":
            raise ListappInvalidCodeError(text)
        if status == 429:
            raise ListappRateLimitError(text)
        if status in (400, 401, 403):
            raise ListappAuthError(text)
        # 404 (appen har inte egen inloggning än), 5xx m.m.: försök igen senare.
        raise ListappConnectionError(text)

    async def sign_in_password(self, email: str, password: str) -> Session:
        """Logga in med e-post och lösenord, som i appen."""
        data = await self._post("login", {"email": email.strip(), "password": password})
        return _session_from(data)

    async def request_code(self, email: str) -> None:
        """Skicka en engångskod till e-postadressen."""
        await self._post("send-code", {"email": email.strip()})

    async def verify_code(self, email: str, code: str) -> Session:
        """Byt koden mot en inloggning."""
        data = await self._post(
            "verify-code", {"email": email.strip(), "code": code.strip()}
        )
        return _session_from(data)

    async def refresh(self, refresh_token: str) -> Session:
        """Hämta ny åtkomsttoken. Refresh-token byts ut varje gång."""
        data = await self._post("refresh", {"refresh_token": refresh_token})
        return _session_from(data)

    async def bridge(self, supabase_refresh_token: str) -> Session:
        """Byt en inloggning från Supabase Auth (version 0.2 och äldre) mot en egen.

        Fungerar så länge Supabase Auth finns kvar. Annars får man logga in igen.
        """
        data = await self._post("bridge", {"refresh_token": supabase_refresh_token})
        return _session_from(data)


TokenCallback = Callable[[Session], Awaitable[None] | None]


class ListappClient:
    """Läser och ändrar listor som den inloggade användaren."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        auth: ListappAuth,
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
        self._auth = auth
        self._refresh_token = refresh_token
        self._access_token = access_token
        self._expires_at = expires_at
        self._on_token_update = on_token_update
        self._lock = asyncio.Lock()

    @classmethod
    def from_session(
        cls,
        http: aiohttp.ClientSession,
        auth: ListappAuth,
        url: str,
        key: str,
        login: Session,
        on_token_update: TokenCallback | None = None,
    ) -> ListappClient:
        """Skapa en klient direkt efter inloggning."""
        return cls(
            http,
            auth,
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

    async def get_lists(self) -> list[ListappList]:
        """Alla handlingslistor och att göra-listor som användaren äger eller är med i."""
        rows = await self._rest(
            "GET",
            "lists",
            params={
                "select": "id,title,kind",
                "kind": f"in.({','.join(SUPPORTED_KINDS)})",
                "order": "title.asc",
            },
        )
        return [
            ListappList(id=r["id"], title=r["title"], kind=r.get("kind") or KIND_SHOPPING)
            for r in rows
        ]

    async def get_items(self, list_ids: list[str]) -> dict[str, list[Item]]:
        """Sakerna i de angivna listorna, i samma ordning som i appen."""
        result: dict[str, list[Item]] = {list_id: [] for list_id in list_ids}
        if not list_ids:
            return result
        rows = await self._rest(
            "GET",
            "items",
            params={
                "select": "id,list_id,title,note,checked_at,position,assigned_to",
                "list_id": f"in.({','.join(list_ids)})",
                "order": "position.asc,created_at.asc",
            },
        )
        for row in rows:
            result.setdefault(row["list_id"], []).append(_item_from(row))
        return result

    async def get_people(self, list_id: str) -> dict[str, str]:
        """Namn på alla som är med i listan (ägaren och medlemmar), per användar-id."""
        rows = await self._rest("POST", "rpc/list_people", json={"p_list_id": list_id})
        return {r["user_id"]: r["name"] for r in rows or []}

    async def add_item(self, list_id: str, title: str, note: str | None = None) -> Item:
        """Lägg till sist i listan. Databasen sätter platsen (största + 1000)."""
        payload: dict[str, Any] = {"list_id": list_id, "title": title.strip()}
        if note and note.strip():
            payload["note"] = note.strip()
        rows = await self._rest("POST", "items", json=payload)
        return _item_from(rows[0])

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
