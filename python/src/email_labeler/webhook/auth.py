"""Pub/Sub OIDC token validation (mirrors Endpoints/PubSubTokenValidator.cs)."""

from __future__ import annotations

import asyncio
from typing import Protocol

import google.auth.exceptions
import google.auth.transport.requests
from google.oauth2 import id_token


class TokenValidator(Protocol):
    async def validate(self, token: str, expected_email: str) -> bool: ...


class GoogleTokenValidator:
    """Verifies Google's signature, expiry and issuer, then compares the `email` claim.

    Parity: like the C# validator, the audience claim is not checked. Tracked as an open
    security item in docs/current-behavior.md.
    """

    def __init__(self) -> None:
        self._request = google.auth.transport.requests.Request()

    async def validate(self, token: str, expected_email: str) -> bool:
        try:
            payload = await asyncio.to_thread(
                id_token.verify_oauth2_token,
                token,
                self._request,
                None,
            )
        except (ValueError, google.auth.exceptions.GoogleAuthError):
            return False
        email = payload.get("email")
        return isinstance(email, str) and email.lower() == expected_email.lower()
