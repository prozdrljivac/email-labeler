import asyncio
import logging
import random
from collections.abc import Mapping, Sequence
from datetime import datetime

import httpx2
from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)

API_URL = "https://gmail.googleapis.com"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
ATTEMPTS = 3

type Json = Mapping[str, object]


class GmailError(Exception):
    """A Gmail call failed. Messages never contain mailbox content."""


class UnavailableError(GmailError):
    """Gmail kept failing in a way that may pass later."""


class CredentialsRejectedError(GmailError):
    """Google no longer accepts the refresh token or OAuth client."""


class NotFoundError(GmailError):
    """The message or history position does not exist (any more)."""


class RejectedError(GmailError):
    """Gmail will never accept this request."""


class _ConflictError(GmailError):
    pass


class Watch(BaseModel):
    history_id: int = Field(alias="historyId")
    expires_at: datetime = Field(alias="expiration")


class Profile(BaseModel):
    email: str = Field(alias="emailAddress")
    history_id: int = Field(alias="historyId")


class NewMail(BaseModel):
    message_ids: list[str]
    history_id: int


class _Id(BaseModel):
    id: str


class _AddedMessage(BaseModel):
    message: _Id


class _HistoryRecord(BaseModel):
    messages_added: list[_AddedMessage] = Field(alias="messagesAdded", default=[])


class _HistoryPage(BaseModel):
    history: list[_HistoryRecord] = []
    history_id: int = Field(alias="historyId")
    next_page_token: str | None = Field(alias="nextPageToken", default=None)


class _MessagePage(BaseModel):
    messages: list[_Id] = []
    next_page_token: str | None = Field(alias="nextPageToken", default=None)


class _Header(BaseModel):
    name: str
    value: str


class _Payload(BaseModel):
    headers: list[_Header] = []


class _Message(BaseModel):
    payload: _Payload = _Payload()


class _Label(BaseModel):
    id: str
    name: str


class _Labels(BaseModel):
    labels: list[_Label] = []


class _Token(BaseModel):
    access_token: str


class GmailClient:
    def __init__(
        self,
        http: httpx2.AsyncClient,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        api_url: str = API_URL,
        token_url: str = TOKEN_URL,
        retry_delay: float = 1.0,
    ) -> None:
        self._http = http
        self._grant = {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
        }
        # "me" keeps the mailbox address out of URLs, which HTTP clients log.
        self._base = f"{api_url}/gmail/v1/users/me"
        self._token_url = token_url
        self._retry_delay = retry_delay
        self._access_token: str | None = None
        self._refreshing = asyncio.Lock()
        self._label_ids: dict[str, str] = {}

    async def profile(self) -> Profile:
        return await self._call(Profile, "GET", "/profile")

    async def watch(self, topic: str) -> Watch:
        request = {
            "topicName": topic,
            "labelIds": ["INBOX"],
            "labelFilterBehavior": "INCLUDE",
        }
        return await self._call(Watch, "POST", "/watch", json=request)

    async def new_mail(self, since: int) -> NewMail:
        """List messages added after a history position.

        Raises NotFoundError when Gmail no longer keeps history that far back.
        """
        ids: dict[str, None] = {}
        reached: int | None = None
        page_token: str | None = None
        while True:
            params = {"startHistoryId": str(since), "historyTypes": "messageAdded"}
            if page_token:
                params["pageToken"] = page_token
            page = await self._call(_HistoryPage, "GET", "/history", params=params)
            # The first page has the oldest position, so mail arriving while the
            # remaining pages load is listed again next time instead of skipped.
            reached = page.history_id if reached is None else reached
            for record in page.history:
                ids.update((added.message.id, None) for added in record.messages_added)
            page_token = page.next_page_token
            if not page_token:
                return NewMail(message_ids=list(ids), history_id=reached)

    async def search(self, query: str) -> list[str]:
        ids: list[str] = []
        page_token: str | None = None
        while True:
            params = {"q": query, "maxResults": "500"}
            if page_token:
                params["pageToken"] = page_token
            page = await self._call(_MessagePage, "GET", "/messages", params=params)
            ids.extend(message.id for message in page.messages)
            page_token = page.next_page_token
            if not page_token:
                return ids

    async def sender(self, message_id: str) -> str:
        """Return the From header, or an empty string when the message has none."""
        message = await self._call(
            _Message,
            "GET",
            f"/messages/{message_id}",
            params={"format": "metadata", "metadataHeaders": "From"},
        )
        return next((h.value for h in message.payload.headers if h.name.lower() == "from"), "")

    async def organize(self, message_id: str, *, labels: Sequence[str], archive: bool) -> None:
        """Add labels, creating missing ones, and optionally archive, in one change."""
        known = all(name.casefold() in self._label_ids for name in labels)
        try:
            await self._modify(message_id, labels, archive)
        except NotFoundError, RejectedError:
            if not labels or not known:
                raise
            # A remembered label may have been deleted in Gmail since.
            self._label_ids.clear()
            await self._modify(message_id, labels, archive)

    async def _modify(self, message_id: str, labels: Sequence[str], archive: bool) -> None:
        change = {
            "addLabelIds": [await self._label_id(name) for name in labels],
            "removeLabelIds": ["INBOX"] if archive else [],
        }
        await self._call(_Id, "POST", f"/messages/{message_id}/modify", json=change)

    async def _label_id(self, name: str) -> str:
        key = name.casefold()
        if key not in self._label_ids:
            await self._load_labels()
        if key not in self._label_ids:
            try:
                label = await self._call(_Label, "POST", "/labels", json={"name": name})
                self._label_ids[key] = label.id
            except _ConflictError:
                await self._load_labels()
        try:
            return self._label_ids[key]
        except KeyError:
            raise RejectedError("Gmail refuses to create a label") from None

    async def _load_labels(self) -> None:
        labels = await self._call(_Labels, "GET", "/labels")
        self._label_ids = {label.name.casefold(): label.id for label in labels.labels}

    async def _call[T: BaseModel](
        self,
        model: type[T],
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        json: Json | None = None,
    ) -> T:
        token = self._access_token or await self._refresh(None)
        response = await self._send(method, self._base + path, token, params=params, json=json)
        if response.status_code == httpx2.codes.UNAUTHORIZED:
            token = await self._refresh(token)
            response = await self._send(method, self._base + path, token, params=params, json=json)

        operation = f"{method} {path}"
        match response.status_code:
            case httpx2.codes.UNAUTHORIZED:
                raise CredentialsRejectedError(f"{operation}: a new access token was refused")
            case httpx2.codes.NOT_FOUND:
                raise NotFoundError(f"{operation}: not found")
            case httpx2.codes.CONFLICT:
                raise _ConflictError(f"{operation}: conflict")
            case status if not response.is_success:
                raise RejectedError(f"{operation}: HTTP {status}")
        return _parse(model, response, operation)

    async def _refresh(self, stale: str | None) -> str:
        async with self._refreshing:
            # Another call may have refreshed the token while this one waited.
            if self._access_token is None or self._access_token == stale:
                response = await self._send("POST", self._token_url, None, data=self._grant)
                if not response.is_success:
                    raise CredentialsRejectedError(
                        f"token refresh refused: HTTP {response.status_code}"
                    )
                self._access_token = _parse(_Token, response, "token refresh").access_token
            return self._access_token

    async def _send(
        self,
        method: str,
        url: str,
        token: str | None,
        *,
        params: Mapping[str, str] | None = None,
        json: Json | None = None,
        data: Mapping[str, str] | None = None,
    ) -> httpx2.Response:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        failure = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                backoff = self._retry_delay * 2 ** (attempt - 1)
                await asyncio.sleep(backoff * random.uniform(1, 1.5))  # noqa: S311
            try:
                response = await self._http.request(
                    method, url, params=params, json=json, data=data, headers=headers
                )
            except httpx2.RequestError as error:
                failure = type(error).__name__
                continue
            # Gmail reports rate limits as 403 too. Its other 403s concern the whole
            # mailbox, so they must hold back processing instead of skipping a message.
            if response.status_code in (403, 429) or response.is_server_error:
                failure = f"HTTP {response.status_code}"
                continue
            return response
        raise UnavailableError(f"{method} {httpx2.URL(url).path}: {failure}")


def _parse[T: BaseModel](model: type[T], response: httpx2.Response, operation: str) -> T:
    try:
        return model.model_validate_json(response.content)
    except ValidationError:
        raise UnavailableError(f"{operation}: unexpected response") from None
