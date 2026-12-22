import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator

import httpx2
import pytest

from email_labeler.pubsub import (
    CertificatesUnavailableError,
    InvalidNotificationError,
    InvalidTokenError,
    TokenVerifier,
    parse_notification,
)
from tests.fake_gmail import FakeGmail
from tests.fake_google import FakeGoogle, SigningKey

pytestmark = pytest.mark.anyio

KEY = SigningKey("current")
OTHER = SigningKey("other")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr("email_labeler.pubsub.time.monotonic", clock)
    return clock


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle(FakeGmail(), KEY)


@pytest.fixture
async def verifier(google: FakeGoogle, clock: Clock) -> AsyncIterator[TokenVerifier]:
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(google)) as http:
        yield TokenVerifier(
            http,
            audience="https://labeler.example.com/webhook",
            service_account="push@demo.iam.gserviceaccount.com",
        )


@pytest.mark.parametrize("scheme", ["Bearer", "bearer"])
async def test_a_token_from_the_subscription_is_accepted(
    verifier: TokenVerifier, scheme: str
) -> None:
    await verifier.verify(f"{scheme} {KEY.token()}")


async def test_the_short_issuer_is_accepted(verifier: TokenVerifier) -> None:
    await verifier.verify(f"Bearer {KEY.token(iss='accounts.google.com')}")


@pytest.mark.parametrize(("claim", "offset"), [("exp", -5), ("iat", 5)])
async def test_a_small_clock_difference_is_accepted(
    verifier: TokenVerifier, claim: str, offset: int
) -> None:
    await verifier.verify(f"Bearer {KEY.token(**{claim: int(time.time()) + offset})}")


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "https://other.example.com"},
        {"email": "someone@demo.iam.gserviceaccount.com"},
        {"email": None},
        {"email_verified": False},
        {"email_verified": "true"},
        {"iss": "https://evil.example.com"},
        {"exp": int(time.time()) - 15},
        {"iat": int(time.time()) + 600},
    ],
)
async def test_a_token_with_a_wrong_claim_is_refused(
    verifier: TokenVerifier, claims: dict[str, object]
) -> None:
    with pytest.raises(InvalidTokenError):
        await verifier.verify(f"Bearer {KEY.token(**claims)}")


def _segment(value: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        f"Basic {KEY.token()}",
        "Bearer a.b.c",
        "Bearer é.é.é",
        f"Bearer {base64.urlsafe_b64encode(b'[' * 99_999).decode()}.e30.AAAA",
        f"Bearer {KEY.token()[:-8]}AAAAAAAA",
        f"Bearer {_segment({'alg': 'none', 'kid': 'current'})}.{_segment({})}.",
        f"Bearer {_segment({'alg': 'RS256'})}.{_segment({})}.AAAA",
        f"Bearer {_segment({'alg': 'RS256', 'kid': ['current']})}.{_segment({})}.AAAA",
        f"Bearer {_segment([])}.{_segment([])}.AAAA",
    ],
)
async def test_a_missing_or_forged_token_is_refused(
    verifier: TokenVerifier, authorization: str | None
) -> None:
    await verifier.verify(f"Bearer {KEY.token()}")  # Certificates are cached from here on.

    with pytest.raises(InvalidTokenError):
        await verifier.verify(authorization)


async def test_a_token_signed_by_another_key_under_a_known_id_is_refused(
    verifier: TokenVerifier,
) -> None:
    with pytest.raises(InvalidTokenError):
        await verifier.verify(f"Bearer {SigningKey('current').token()}")


async def test_refusals_do_not_quote_the_token(verifier: TokenVerifier) -> None:
    with pytest.raises(InvalidTokenError) as caught:
        await verifier.verify(f"Bearer {KEY.token(aud='https://secret.example.com')}")

    assert "secret" not in str(caught.value)


async def test_certificates_are_fetched_once_an_hour(
    verifier: TokenVerifier, google: FakeGoogle, clock: Clock
) -> None:
    await verifier.verify(f"Bearer {KEY.token()}")
    clock.now += 3599
    await verifier.verify(f"Bearer {KEY.token()}")
    assert google.certificate_fetches == 1

    clock.now += 2
    await verifier.verify(f"Bearer {KEY.token()}")
    assert google.certificate_fetches == 2


async def test_a_new_signing_key_is_picked_up_after_a_minute(
    verifier: TokenVerifier, google: FakeGoogle, clock: Clock
) -> None:
    await verifier.verify(f"Bearer {KEY.token()}")
    google.keys.append(OTHER)

    with pytest.raises(InvalidTokenError):
        await verifier.verify(f"Bearer {OTHER.token()}")
    assert google.certificate_fetches == 1

    clock.now += 61
    await verifier.verify(f"Bearer {OTHER.token()}")
    assert google.certificate_fetches == 2


@pytest.mark.parametrize("failure", [500, 404, 200, httpx2.ConnectError("down")])
async def test_unavailable_certificates_are_not_a_refusal(
    verifier: TokenVerifier, google: FakeGoogle, clock: Clock, failure: int | Exception
) -> None:
    google.certificate_failures.append(failure)

    for _ in range(3):
        with pytest.raises(CertificatesUnavailableError):
            await verifier.verify(f"Bearer {KEY.token()}")
    assert google.certificate_fetches == 1

    clock.now += 5
    await verifier.verify(f"Bearer {KEY.token()}")
    with pytest.raises(InvalidTokenError):
        await verifier.verify(f"Bearer {OTHER.token()}")


async def test_a_fetch_that_times_out_is_not_repeated_at_once(
    verifier: TokenVerifier, google: FakeGoogle, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def time_out(*_: object) -> httpx2.Response:
        google.certificate_fetches += 1
        clock.now += 10
        raise httpx2.ReadTimeout("slow")

    monkeypatch.setattr(httpx2.AsyncClient, "get", time_out)

    results = await asyncio.gather(
        *(verifier.verify(f"Bearer {KEY.token()}") for _ in range(5)), return_exceptions=True
    )

    assert {type(result) for result in results} == {CertificatesUnavailableError}
    assert google.certificate_fetches == 1


async def test_a_slow_fetch_for_a_forged_token_does_not_delay_genuine_pushes(
    verifier: TokenVerifier, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    await verifier.verify(f"Bearer {KEY.token()}")
    clock.now += 61
    fetching = asyncio.Event()

    async def hang(*_: object) -> httpx2.Response:
        fetching.set()
        await asyncio.Event().wait()
        raise AssertionError

    monkeypatch.setattr(httpx2.AsyncClient, "get", hang)
    forged = asyncio.create_task(verifier.verify(f"Bearer {OTHER.token()}"))
    await fetching.wait()

    await asyncio.wait_for(verifier.verify(f"Bearer {KEY.token()}"), timeout=1)

    forged.cancel()


async def test_known_keys_stay_valid_for_hours_while_certificates_are_unavailable(
    verifier: TokenVerifier, google: FakeGoogle, clock: Clock
) -> None:
    await verifier.verify(f"Bearer {KEY.token()}")
    google.certificate_failures.extend([503] * 10)

    clock.now += 6 * 3600
    await verifier.verify(f"Bearer {KEY.token()}")

    clock.now += 5
    with pytest.raises(CertificatesUnavailableError):
        await verifier.verify(f"Bearer {KEY.token()}")


async def test_a_withdrawn_key_is_refused_after_a_refresh(
    verifier: TokenVerifier, google: FakeGoogle, clock: Clock
) -> None:
    await verifier.verify(f"Bearer {KEY.token()}")
    google.keys = [OTHER]

    clock.now += 3601
    with pytest.raises(InvalidTokenError):
        await verifier.verify(f"Bearer {KEY.token()}")


async def test_simultaneous_forged_tokens_cause_one_fetch(
    verifier: TokenVerifier, google: FakeGoogle, clock: Clock
) -> None:
    await verifier.verify(f"Bearer {KEY.token()}")
    clock.now += 61
    forged = [f"{_segment({'alg': 'RS256', 'kid': str(n)})}.{_segment({})}.AAAA" for n in range(20)]

    results = await asyncio.gather(
        *(verifier.verify(f"Bearer {token}") for token in forged), return_exceptions=True
    )

    assert {type(result) for result in results} == {InvalidTokenError}
    assert google.certificate_fetches == 2


def body(data: str) -> bytes:
    return json.dumps({"message": {"data": data}}).encode()


@pytest.mark.parametrize("history_id", [123, "123"])
@pytest.mark.parametrize("url_safe", [True, False])
@pytest.mark.parametrize("padded", [True, False])
@pytest.mark.parametrize("name", ["a", "ab", "abc", "ÿ~?>"])
async def test_a_notification_is_read_in_every_encoding(
    history_id: object, url_safe: bool, padded: bool, name: str
) -> None:
    text = json.dumps(
        {"emailAddress": f"{name}@example.com", "historyId": history_id}, ensure_ascii=False
    )
    data = base64.b64encode(text.encode()).decode()
    if url_safe:
        data = data.translate(str.maketrans("+/", "-_"))
    if not padded:
        data = data.rstrip("=")

    notification = parse_notification(body(data))

    assert notification.email == f"{name}@example.com"
    assert notification.history_id == 123


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b"[]",
        b"{}",
        b'{"message": {}}',
        body(""),
        body("A"),
        body("é"),
        body(base64.b64encode(b"not json").decode()),
        body(base64.b64encode(b"[]").decode()),
        body(base64.b64encode(b'{"emailAddress": "friend@example.com"}').decode()),
        body(base64.b64encode(b"[" * 100_000).decode()),
    ],
)
async def test_an_unreadable_notification_is_rejected_without_quoting_it(raw: bytes) -> None:
    with pytest.raises(InvalidNotificationError) as caught:
        parse_notification(raw)

    assert "friend" not in str(caught.value)
