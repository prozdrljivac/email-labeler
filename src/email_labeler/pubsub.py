import base64
import time
from collections.abc import Mapping

import httpx2
from google.auth import jwt
from google.auth.exceptions import GoogleAuthError
from pydantic import BaseModel, Field, ValidationError

CERTS_URL = "https://www.googleapis.com/oauth2/v1/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
CERTS_LIFETIME = 3600
CERTS_MIN_AGE = 60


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
        certs_url: str = CERTS_URL,
    ) -> None:
        self._http = http
        self._audience = audience
        self._service_account = service_account
        self._certs_url = certs_url
        self._certs: Mapping[str, str] = {}
        self._fetched_at = float("-inf")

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
        # google-auth lets some errors for malformed tokens through as ValueError.
        except (GoogleAuthError, ValueError) as error:
            raise InvalidTokenError(type(error).__name__) from None

        if claims.get("iss") not in ISSUERS:
            raise InvalidTokenError("wrong issuer")
        if claims.get("email") != self._service_account or claims.get("email_verified") is not True:
            raise InvalidTokenError("wrong service account")

    async def _certificates(self, key_id: str) -> Mapping[str, str]:
        age = time.monotonic() - self._fetched_at
        # Google rotates its keys, so an unknown one is worth a fetch. The minimum age
        # keeps forged tokens from causing a fetch each.
        if age > CERTS_LIFETIME or (key_id not in self._certs and age > CERTS_MIN_AGE):
            try:
                response = await self._http.get(self._certs_url)
                self._certs = response.raise_for_status().json()
            except (httpx2.HTTPError, ValueError) as error:
                raise CertificatesUnavailableError(type(error).__name__) from None
            self._fetched_at = time.monotonic()
        return self._certs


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
