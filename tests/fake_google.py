import asyncio
import base64
import json
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import httpx2
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from google.auth import crypt, jwt

from email_labeler.pubsub import CERTS_URL
from tests.fake_gmail import FakeGmail


class SigningKey:
    def __init__(self, key_id: str) -> None:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, key_id)])
        now = datetime.now(UTC)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .sign(key, hashes.SHA256())
        )
        self.key_id = key_id
        self.certificate = certificate.public_bytes(serialization.Encoding.PEM).decode()
        self._signer = crypt.RSASigner(key, key_id)

    def token(self, **claims: object) -> str:
        now = int(time.time())
        payload = {
            "iss": "https://accounts.google.com",
            "aud": "https://labeler.example.com/webhook",
            "email": "push@demo.iam.gserviceaccount.com",
            "email_verified": True,
            "iat": now,
            "exp": now + 3600,
        } | claims
        return bytes(jwt.encode(self._signer, payload)).decode()


class FakeGoogle:
    """Answers every Google endpoint the app calls."""

    def __init__(self, gmail: FakeGmail, *keys: SigningKey) -> None:
        self.gmail = gmail
        self.keys = list(keys)
        self.certificate_failures: list[int | Exception] = []
        self.certificate_fetches = 0

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(0)  # Let concurrent requests overlap, as on a real network.
        if str(request.url) != CERTS_URL:
            return self.gmail(request)
        self.certificate_fetches += 1
        if self.certificate_failures:
            failure = self.certificate_failures.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return httpx2.Response(failure)
        return httpx2.Response(200, json={key.key_id: key.certificate for key in self.keys})


def push(data: object) -> dict[str, object]:
    """Wrap data the way Pub/Sub does."""
    text = data if isinstance(data, str) else json.dumps(data)
    encoded = base64.b64encode(text.encode()).decode()
    return {
        "message": {"data": encoded, "messageId": "1", "publishTime": "2026-12-22T09:30:00Z"},
        "subscription": "projects/demo/subscriptions/labeler",
    }


def notification(history_id: int = 1, email: str = "owner@example.com") -> Mapping[str, object]:
    return push({"emailAddress": email, "historyId": history_id})
