import logging
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from email_labeler.gmail import GmailClient
from tests.fake_gmail import FakeGmail
from tests.fake_google import notification
from tests.integration.conftest import StartApp, load, wait_until


def notify(client: TestClient) -> int:
    return client.post("/webhook", json=notification()).status_code


@pytest.fixture
def expired(app: TestClient, gmail: FakeGmail) -> TestClient:
    """The service was down so long that Gmail dropped the stored position."""
    gmail.receive("eight days", "a@news.com", days_old=8)
    gmail.receive("six days", "a@news.com", days_old=6)
    gmail.receive("friend", "friend@example.com")
    gmail.receive("sorted by hand", "a@news.com")
    gmail.messages["sorted by hand"]["labels"].remove("INBOX")
    gmail.receive("today", "a@news.com")
    gmail.oldest_history_id = gmail.history_id
    return app


def test_an_expired_position_rescans_the_inbox(
    expired: TestClient,
    gmail: FakeGmail,
    database: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert notify(expired) == 204

    organized = {name for name in gmail.messages if "News" in gmail.labels_of(name)}
    assert organized == {"six days", "today"}
    assert load(database).history_position == 105
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "Rescanned 3 inbox messages from the last 7 days" in warning.getMessage()


def test_the_rescan_period_is_configurable(
    start_app: StartApp, gmail: FakeGmail, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RESCAN_DAYS", "3")
    with start_app() as client:
        notify(client)
        gmail.oldest_history_id = 200

        notify(client)

    assert gmail.queries == ["in:inbox newer_than:1d", "in:inbox newer_than:3d"]


def test_normal_processing_continues_after_a_rescan(expired: TestClient, gmail: FakeGmail) -> None:
    notify(expired)
    gmail.receive("next", "a@news.com")

    assert notify(expired) == 204

    assert "News" in gmail.labels_of("next")
    assert len(gmail.queries) == 2


@pytest.mark.parametrize("path", ["/profile", "/messages", "/messages/today"])
def test_an_interrupted_rescan_starts_over(
    expired: TestClient, gmail: FakeGmail, database: Path, path: str
) -> None:
    gmail.fail(path, 503, 503, 503)

    assert notify(expired) == 503
    assert load(database).history_position == 100

    assert notify(expired) == 204
    assert "News" in gmail.labels_of("today")


def test_a_repeated_rescan_continues_where_it_stopped(
    expired: TestClient, gmail: FakeGmail
) -> None:
    gmail.fail("/messages/six days", 403, 403, 403)
    assert notify(expired) == 503

    assert notify(expired) == 204

    assert gmail.count("GET /messages/today") == 1
    assert "News" in gmail.labels_of("six days")


def test_mail_that_arrives_during_a_rescan_is_processed_next(
    expired: TestClient, gmail: FakeGmail, monkeypatch: pytest.MonkeyPatch
) -> None:
    message = gmail._message

    def receive_meanwhile(message_id: str, params: httpx2.QueryParams) -> httpx2.Response:
        if "meanwhile" not in gmail.messages:
            gmail.receive("meanwhile", "a@news.com")
        return message(message_id, params)

    monkeypatch.setattr(gmail, "_message", receive_meanwhile)

    notify(expired)
    assert "News" not in gmail.labels_of("meanwhile")
    notify(expired)
    assert "News" in gmail.labels_of("meanwhile")


def test_mail_that_arrives_right_after_the_search_is_processed_next(
    expired: TestClient, gmail: FakeGmail, monkeypatch: pytest.MonkeyPatch
) -> None:
    search = GmailClient.search

    async def search_then_receive(client: GmailClient, query: str) -> list[str]:
        found = await search(client, query)
        gmail.receive("meanwhile", "a@news.com")
        return found

    monkeypatch.setattr(GmailClient, "search", search_then_receive)
    notify(expired)
    assert "News" not in gmail.labels_of("meanwhile")

    notify(expired)

    assert "News" in gmail.labels_of("meanwhile")


def test_the_first_start_rescans_one_day(
    start_app: StartApp, gmail: FakeGmail, database: Path
) -> None:
    gmail.receive("two days", "a@news.com", days_old=2)
    gmail.receive("today", "a@news.com")

    with start_app() as client:
        assert notify(client) == 204

    assert "News" not in gmail.labels_of("two days")
    assert "News" in gmail.labels_of("today")
    assert load(database).history_position == 102


def test_an_interrupted_first_rescan_starts_over(
    start_app: StartApp, gmail: FakeGmail, database: Path
) -> None:
    gmail.receive("today", "a@news.com")
    gmail.fail("/messages/today", 503, 503, 503)

    with start_app() as client:
        assert notify(client) == 503
        assert load(database).last_processed_at is None
        assert notify(client) == 204

    assert "News" in gmail.labels_of("today")


def test_the_first_run_does_not_need_a_watch(
    start_app: StartApp, gmail: FakeGmail, database: Path
) -> None:
    gmail.receive("today", "a@news.com")
    gmail.receive("two days", "a@news.com", days_old=2)
    gmail.fail("/watch", 400)

    with start_app() as client:
        wait_until(lambda: gmail.count("POST /watch") == 1)
        assert notify(client) == 204

    assert "News" in gmail.labels_of("today")
    assert "News" not in gmail.labels_of("two days")
    assert load(database).history_position == 102


def test_mail_since_the_first_watch_is_processed_when_the_first_run_is_late(
    start_app: StartApp, gmail: FakeGmail, database: Path
) -> None:
    gmail.receive("before the watch", "a@news.com")
    with start_app() as client:
        wait_until(lambda: load(database).watch_expires_at is not None)
        gmail.receive("m1", "a@news.com")
        gmail.receive("m2", "a@news.com")
        gmail.fail("/history", 503, 503, 503)
        assert notify(client) == 503
        gmail.messages["m1"]["days_old"] = 2

        assert notify(client) == 204

    for name in ("before the watch", "m1", "m2"):
        assert "News" in gmail.labels_of(name)
    assert gmail.count("GET /messages/m2") == 1
    assert load(database).last_processed_at is not None


def test_mail_that_arrives_during_the_first_run_is_processed_next(
    start_app: StartApp, gmail: FakeGmail, database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    search = GmailClient.search

    async def receive_then_search(client: GmailClient, query: str) -> list[str]:
        gmail.receive("meanwhile", "a@news.com")
        gmail.messages["meanwhile"]["labels"].remove("INBOX")
        return await search(client, query)

    monkeypatch.setattr(GmailClient, "search", receive_then_search)
    with start_app() as client:
        wait_until(lambda: load(database).watch_expires_at is not None)
        assert notify(client) == 204
        assert notify(client) == 204

    assert "News" in gmail.labels_of("meanwhile")


def test_a_first_run_after_the_watch_position_expired_rescans_the_full_period(
    start_app: StartApp, gmail: FakeGmail, database: Path
) -> None:
    with start_app() as client:
        wait_until(lambda: load(database).watch_expires_at is not None)
        gmail.receive("six days", "a@news.com", days_old=6)
        gmail.oldest_history_id = gmail.history_id

        assert notify(client) == 204

    assert "News" in gmail.labels_of("six days")


def test_a_renewed_watch_does_not_move_the_position(
    start_app: StartApp, gmail: FakeGmail, database: Path
) -> None:
    with start_app() as client:
        assert notify(client) == 204
    gmail.receive("while stopped", "a@news.com")

    with start_app() as client:
        wait_until(lambda: len(gmail.watches) == 2)
        assert notify(client) == 204

    assert "News" in gmail.labels_of("while stopped")
