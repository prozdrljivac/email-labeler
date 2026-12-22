import asyncio
import base64
import time
from collections.abc import Mapping

import httpx2
from google.auth import jwt
from google.auth.exceptions import GoogleAuthError
from pydantic import BaseModel, Field, ValidationError

CERTS_URL = "https://www.googleapis.com/oauth2/v1/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
# Google allows caching its certificates for hours. Refreshing earlier leaves room for outages.
CERTS_REFRESH_AGE = 3600
CERTS_MAX_AGE = 6 * 3600
# Forged tokens can name unknown keys, so they must not cause a fetch each.
FETCH_INTERVAL = 60
FETCH_INTERVAL_AFTER_FAILURE = 5


class InvalidTokenError(Exception):
    """The request does not come from the expected Pub/Sub subscription."""


class CertificatesUnavailableError(Exception):
    """Google's signing certificates cannot be fetched right now."""


class InvalidNotificationError(Exception):
    """The body is not a Gmail notification and never will be."""


class Notification(BaseModel):
    email: str = Field(alias="emailAddress")
    history_id: int = Field(alias="historyId")


class _Message(BaseModel):
    data: str


class _Envelope(BaseModel):
    message: _Message


class TokenVerifier:
    """Checks the OIDC token Pub/Sub sends with every push."""

    def __init__(
        self,
        http: httpx2.AsyncClient,
        *,
        audience: str,
        service_account: str,
    ) -> None:
        self._http = http
        self._audience = audience
        self._service_account = service_account
        self._certs: Mapping[str, str] = {}
        self._fetching = asyncio.Lock()
        self._fetched_at = float("-inf")
        self._next_fetch_at = float("-inf")
        self._failure = ""

    async def verify(self, authorization: str | None) -> None:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise InvalidTokenError("no bearer token")
        try:
            key_id = jwt.decode_header(token).get("kid")
            if not isinstance(key_id, str):
                raise InvalidTokenError("no key ID")
            certs = await self._certificates(key_id)
            claims = jwt.decode(
                token, certs=certs, audience=self._audience, clock_skew_in_seconds=10
            )
        # google-auth lets some errors for malformed tokens through.
        except (GoogleAuthError, ValueError, RecursionError) as error:
            raise InvalidTokenError(type(error).__name__) from None

        if claims.get("iss") not in ISSUERS:
            raise InvalidTokenError("wrong issuer")
        if claims.get("email") != self._service_account or claims.get("email_verified") is not True:
            raise InvalidTokenError("wrong service account")

    async def _certificates(self, key_id: str) -> Mapping[str, str]:
        # Without the lock, so a slow fetch for a forged token does not delay genuine pushes.
        if self._is_fresh(key_id):
            return self._certs
        async with self._fetching:
            now = time.monotonic()
            if not self._is_fresh(key_id) and now >= self._next_fetch_at:
                await self._fetch()
                now = time.monotonic()
            if key_id in self._certs and now - self._fetched_at <= CERTS_MAX_AGE:
                return self._certs
            if self._failure:
                raise CertificatesUnavailableError(self._failure)
            raise InvalidTokenError("unknown signing key")

    def _is_fresh(self, key_id: str) -> bool:
        age = time.monotonic() - self._fetched_at
        return key_id in self._certs and age <= CERTS_REFRESH_AGE

    async def _fetch(self) -> None:
        try:
            response = await self._http.get(CERTS_URL)
            self._certs = response.raise_for_status().json()
        except (httpx2.HTTPError, ValueError) as error:
            self._failure = type(error).__name__
            interval = FETCH_INTERVAL_AFTER_FAILURE
        else:
            self._failure = ""
            self._fetched_at = time.monotonic()
            interval = FETCH_INTERVAL
        # Counted from the end, because a fetch can take longer than the interval.
        self._next_fetch_at = time.monotonic() + interval


def parse_notification(body: bytes) -> Notification:
    try:
        data = _Envelope.model_validate_json(body).message.data
        # Gmail documents Base64URL and Pub/Sub plain Base64, so accept both, padded or not.
        padded = data.translate(str.maketrans("+/", "-_")).rstrip("=") + "=="
        return Notification.model_validate_json(base64.urlsafe_b64decode(padded))
    except ValidationError as error:
        raise InvalidNotificationError(f"{error.error_count()} invalid fields") from None
    except ValueError:
        raise InvalidNotificationError("not Base64-encoded JSON") from None
