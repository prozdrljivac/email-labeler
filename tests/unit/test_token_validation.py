import datetime as dt
import time

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from google.auth import crypt, jwt

from email_labeler.webhook.auth import GoogleTokenValidator

KID = "test-key"
EMAIL = "push@test.iam.gserviceaccount.com"


@pytest.fixture(scope="module")
def keypair() -> tuple[bytes, bytes]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem_key = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return pem_key, cert.public_bytes(serialization.Encoding.PEM)


@pytest.fixture(autouse=True)
def google_certs(monkeypatch: pytest.MonkeyPatch, keypair: tuple[bytes, bytes]) -> None:
    monkeypatch.setattr(
        "google.oauth2.id_token._fetch_certs", lambda *_args, **_kw: {KID: keypair[1]}
    )


def _token(keypair: tuple[bytes, bytes], **overrides: object) -> str:
    now = int(time.time())
    claims: dict[str, object] = {
        "iss": "https://accounts.google.com",
        "aud": "https://example.com/labler",
        "email": EMAIL,
        "email_verified": True,
        "iat": now,
        "exp": now + 3600,
        **overrides,
    }
    signer = crypt.RSASigner.from_string(keypair[0], KID)
    return jwt.encode(signer, claims).decode()


async def test_valid_token_with_expected_email(keypair: tuple[bytes, bytes]) -> None:
    assert await GoogleTokenValidator().validate(_token(keypair), EMAIL)


async def test_email_comparison_is_case_insensitive(keypair: tuple[bytes, bytes]) -> None:
    assert await GoogleTokenValidator().validate(_token(keypair), EMAIL.upper())


async def test_wrong_email_is_rejected(keypair: tuple[bytes, bytes]) -> None:
    assert not await GoogleTokenValidator().validate(_token(keypair, email="evil@x.com"), EMAIL)


async def test_expired_token_is_rejected(keypair: tuple[bytes, bytes]) -> None:
    old = int(time.time()) - 7200
    assert not await GoogleTokenValidator().validate(_token(keypair, iat=old, exp=old + 60), EMAIL)


async def test_wrong_issuer_is_rejected(keypair: tuple[bytes, bytes]) -> None:
    assert not await GoogleTokenValidator().validate(_token(keypair, iss="https://evil"), EMAIL)


async def test_garbage_token_is_rejected() -> None:
    assert not await GoogleTokenValidator().validate("not-a-jwt", EMAIL)
