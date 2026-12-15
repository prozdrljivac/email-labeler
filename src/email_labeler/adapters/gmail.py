"""Gmail REST adapter (mirrors Adapters/GmailRepository.cs) built on httpx + google-auth."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

import google.auth.exceptions
import google.auth.transport
import google.auth.transport.requests
import httpx
from google.oauth2.credentials import Credentials

from email_labeler.domain import Email
from email_labeler.ports import EmailAuthenticationError

logger = logging.getLogger("EmailLabeler.Adapters.GmailRepository")

DEFAULT_BASE_URL = "https://gmail.googleapis.com/"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"  # noqa: S105 - public endpoint


class GmailApiError(Exception):
    """A non-2xx Gmail API response (mirrors GoogleApiException)."""

    def __init__(self, status_code: int, body: str) -> None:
        self.status_code = status_code
        super().__init__(f"Gmail API request failed with status {status_code}: {body[:500]}")


class AccessTokenProvider:
    """Supplies OAuth access tokens, refreshing them with the configured refresh token."""

    def __init__(
        self,
        credentials: Credentials | None,
        transport: google.auth.transport.Request | None = None,
    ) -> None:
        self._credentials = credentials
        self._transport = transport or google.auth.transport.requests.Request()
        self._lock = asyncio.Lock()

    @classmethod
    def from_refresh_token(
        cls,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        token_uri: str = DEFAULT_TOKEN_URI,
        transport: google.auth.transport.Request | None = None,
    ) -> AccessTokenProvider:
        return cls(
            Credentials(  # type: ignore[no-untyped-call]
                token=None,
                refresh_token=refresh_token,
                client_id=client_id,
                client_secret=client_secret,
                token_uri=token_uri,
            ),
            transport,
        )

    @classmethod
    def anonymous(cls) -> AccessTokenProvider:
        """No Authorization header (tests against a local stub)."""
        return cls(None)

    async def headers(self) -> dict[str, str]:
        creds = self._credentials
        if creds is None:
            return {}
        async with self._lock:
            if not creds.valid:
                try:
                    await asyncio.to_thread(creds.refresh, self._transport)
                except google.auth.exceptions.RefreshError as ex:
                    raise EmailAuthenticationError(
                        "Email provider credentials were rejected."
                    ) from ex
            return {"Authorization": f"Bearer {creds.token}"}


class GmailRepository:
    """Gmail implementation of the EmailRepository port.

    Parity notes: the history cursor and label cache are in-memory and lost on restart;
    the cursor advances as soon as history is listed (see docs/current-behavior.md).
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        tokens: AccessTokenProvider,
        user_id: str,
        topic_name: str,
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        self._client = client
        self._tokens = tokens
        self._user_id = user_id
        self._topic_name = topic_name
        self._base = f"{base_url.rstrip('/')}/gmail/v1/users/{quote(user_id, safe='')}"
        self._label_cache: dict[str, str] = {}
        self._history_lock = asyncio.Lock()
        self._last_history_id: int | None = None

    # ----------------------------------------------------------------- transport

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
    ) -> dict[str, Any]:
        headers = await self._tokens.headers()
        response = await self._client.request(
            method, self._base + path, params=params, json=json, headers=headers
        )
        if response.status_code >= 400:
            raise GmailApiError(response.status_code, response.text)
        if not response.content:
            return {}
        body: dict[str, Any] = response.json()
        return body

    # ----------------------------------------------------------------- port

    async def get_email(self, message_id: str) -> Email | None:
        try:
            msg = await self._request("GET", f"/messages/{quote(message_id, safe='')}")
        except GmailApiError as ex:
            if ex.status_code == 404:
                logger.warning("Message %s no longer exists; skipping", message_id, exc_info=ex)
                return None
            raise

        headers = (msg.get("payload") or {}).get("headers") or []

        def header(name: str) -> str:
            for h in headers:
                if str(h.get("name", "")).lower() == name.lower():
                    return str(h.get("value") or "")
            return ""

        return Email(
            id=str(msg.get("id", message_id)),
            from_=header("From"),
            subject=header("Subject"),
            label_ids=tuple(msg.get("labelIds") or ()),
        )

    async def apply_label(self, message_id: str, label_name: str) -> None:
        label_id = await self._get_label_id(label_name)
        await self._request(
            "POST",
            f"/messages/{quote(message_id, safe='')}/modify",
            json={"addLabelIds": [label_id]},
        )

    async def archive(self, message_id: str) -> None:
        await self._request(
            "POST",
            f"/messages/{quote(message_id, safe='')}/modify",
            json={"removeLabelIds": ["INBOX"]},
        )

    async def ensure_label_exists(self, label_name: str) -> None:
        if label_name in self._label_cache:
            return
        response = await self._request("GET", "/labels")
        for existing in response.get("labels") or []:
            if str(existing.get("name", "")).lower() == label_name.lower():
                self._label_cache[label_name] = str(existing["id"])
                return
        created = await self._request("POST", "/labels", json={"name": label_name})
        self._label_cache[label_name] = str(created["id"])
        logger.info("Created label %s with ID %s", label_name, created["id"])

    async def check_connectivity(self) -> None:
        await self._request("GET", "/profile")

    async def renew_watch(self) -> None:
        response = await self._request("POST", "/watch", json={"topicName": self._topic_name})
        baseline = response.get("historyId")
        if baseline is not None:
            async with self._history_lock:
                if self._last_history_id is None:
                    self._last_history_id = int(baseline)

    async def get_new_message_ids(self, history_id: int) -> Sequence[str]:
        async with self._history_lock:
            start = self._last_history_id if self._last_history_id is not None else history_id

        message_ids: list[str] = []
        try:
            page_token: str | None = None
            while True:
                params: dict[str, Any] = {"startHistoryId": start, "historyTypes": "messageAdded"}
                if page_token:
                    params["pageToken"] = page_token
                response = await self._request("GET", "/history", params=params)
                for record in response.get("history") or []:
                    for added in record.get("messagesAdded") or []:
                        message_ids.append(str(added["message"]["id"]))
                page_token = response.get("nextPageToken")
                if not page_token:
                    break
        except GmailApiError as ex:
            if ex.status_code != 404:
                raise
            logger.warning("Gmail history ID %s is stale; resetting cursor", start, exc_info=ex)
            await self._advance_cursor(history_id)
            return []

        await self._advance_cursor(history_id)
        return list(dict.fromkeys(message_ids))

    # ----------------------------------------------------------------- helpers

    async def _advance_cursor(self, history_id: int) -> None:
        async with self._history_lock:
            if self._last_history_id is None or history_id > self._last_history_id:
                self._last_history_id = history_id

    async def _get_label_id(self, label_name: str) -> str:
        if label_name not in self._label_cache:
            await self.ensure_label_exists(label_name)
        return self._label_cache[label_name]
