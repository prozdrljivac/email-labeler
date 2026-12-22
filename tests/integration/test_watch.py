import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest

from email_labeler.gmail import GmailClient
from email_labeler.state import StateStore
from email_labeler.watch import WatchRenewal
from tests.fake_gmail import FakeGmail
from tests.fake_google import FakeGoogle
from tests.integration.conftest import StartApp, load, wait_until

pytestmark = pytest.mark.anyio

type RunRenewal = Callable[[int], Awaitable[list[float]]]


class Stop(BaseException):
    pass


@pytest.fixture
def run_renewal(google: FakeGoogle, database: Path, monkeypatch: pytest.MonkeyPatch) -> RunRenewal:
    """Run the loop for some rounds without waiting; return how long it wanted to wait."""

    async def run(rounds: int) -> list[float]:
        waits: list[float] = []

        async def sleep(seconds: float) -> None:
            if seconds:
                waits.append(seconds)
            if len(waits) == rounds:
                raise Stop

        monkeypatch.setattr("asyncio.sleep", sleep)
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(google)) as http:
            gmail = GmailClient(
                http,
                client_id="client-id",
                client_secret="client-secret",
                refresh_token="refresh-token",
                retry_delay=0,
            )
            with StateStore(database) as store, pytest.raises(Stop):
                await WatchRenewal(gmail, store, "projects/demo/topics/gmail").run()
        return waits

    return run


DAY = 24 * 60 * 60
QUARTER = 15 * 60


async def test_the_watch_is_renewed_every_day(
    run_renewal: RunRenewal, gmail: FakeGmail, database: Path
) -> None:
    before = datetime.now(UTC)
    assert await run_renewal(3) == [DAY] * 3
    after = datetime.now(UTC)

    assert len(gmail.watches) == 3
    assert load(database).watch_expires_at == gmail.watch_expires_at.replace(
        microsecond=gmail.watch_expires_at.microsecond // 1000 * 1000
    )
    renewed_at = load(database).last_watch_renewal_at
    assert renewed_at is not None
    assert before <= renewed_at <= after


async def test_a_failed_renewal_is_repeated_every_quarter_of_an_hour(
    run_renewal: RunRenewal, gmail: FakeGmail, database: Path, caplog: pytest.LogCaptureFixture
) -> None:
    gmail.fail("/watch", 400, 400)

    assert await run_renewal(3) == [QUARTER, QUARTER, DAY]

    assert load(database).watch_expires_at is not None
    assert [r.levelno for r in caplog.records if "failed" in r.message] == [logging.ERROR] * 2


async def test_an_unexpected_error_does_not_end_the_loop(
    run_renewal: RunRenewal, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(StateStore, "save_watch", broken)

    assert await run_renewal(2) == [QUARTER] * 2


def test_the_app_renews_the_watch_when_it_starts(
    start_app: StartApp, gmail: FakeGmail, database: Path
) -> None:
    with start_app():
        wait_until(lambda: load(database).watch_expires_at is not None)

    (watch,) = gmail.watches
    assert watch["topicName"] == "projects/demo/topics/gmail"


def test_the_app_starts_and_stops_while_gmail_is_down(
    start_app: StartApp, gmail: FakeGmail
) -> None:
    gmail.fail("/token", *[503] * 100)

    with start_app() as client:
        assert client.get("/health/live").status_code == 200
        wait_until(lambda: "POST /token" in gmail.calls)
