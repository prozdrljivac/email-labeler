import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from email_labeler.gmail import GmailClient
from email_labeler.processor import MailProcessor
from email_labeler.state import StateStore
from tests.fake_gmail import FakeGmail
from tests.fake_google import FakeGoogle, notification
from tests.integration.conftest import StartApp


def store_watch(database: Path, *, age: timedelta, remaining: timedelta) -> None:
    now = datetime.now(UTC)
    with StateStore(database) as store:
        store.save_watch(100, now - age, now + remaining)


def break_database(database: Path) -> None:
    with closing(sqlite3.connect(database, autocommit=True)) as connection:
        connection.execute("ALTER TABLE state RENAME TO broken")


def test_a_working_service_is_healthy(app: TestClient) -> None:
    response = app.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert {name: check["status"] for name, check in body["checks"].items()} == {
        "gmail": "healthy",
        "watch": "healthy",
        "processing": "healthy",
    }


def test_revoked_credentials_are_unhealthy(app: TestClient, gmail: FakeGmail) -> None:
    gmail.credentials["refresh_token"] = "another"
    gmail.access_token = "revoked"

    response = app.get("/health")

    assert response.status_code == 503
    assert response.json()["checks"]["gmail"] == {
        "status": "unhealthy",
        "detail": "Google rejects the credentials",
    }


def test_unreachable_gmail_is_unhealthy(app: TestClient, gmail: FakeGmail) -> None:
    gmail.fail("/profile", 503, 503, 503)

    response = app.get("/health")

    assert response.status_code == 503
    assert response.json()["checks"]["gmail"]["detail"] == "Gmail cannot be reached"


def test_a_hanging_gmail_is_unhealthy(app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def hang(_: GmailClient) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(GmailClient, "profile", hang)
    monkeypatch.setattr("email_labeler.health.GMAIL_TIMEOUT", 0.01)

    response = app.get("/health")

    assert response.status_code == 503
    assert response.json()["checks"]["gmail"]["detail"] == "Gmail cannot be reached"


def test_gmail_is_asked_at_most_once_a_minute(
    app: TestClient, gmail: FakeGmail, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = gmail.count("GET /profile")
    now = 1000.0
    monkeypatch.setattr("email_labeler.health.time", SimpleNamespace(monotonic=lambda: now))

    with ThreadPoolExecutor() as pool:
        list(pool.map(lambda _: app.get("/health"), range(5)))
    now += 59
    app.get("/health")
    assert gmail.count("GET /profile") == before + 1

    now += 2
    app.get("/health")
    assert gmail.count("GET /profile") == before + 2


@pytest.mark.parametrize(
    ("age", "remaining", "status"),
    [
        (timedelta(hours=29), timedelta(days=5), 200),
        (timedelta(hours=31), timedelta(days=5), 503),
        (timedelta(0), timedelta(hours=25), 200),
        (timedelta(0), timedelta(hours=23), 503),
    ],
)
def test_a_watch_that_was_not_renewed_in_time_is_unhealthy(
    app: TestClient, database: Path, age: timedelta, remaining: timedelta, status: int
) -> None:
    store_watch(database, age=age, remaining=remaining)

    assert app.get("/health").status_code == status


def test_a_missing_watch_is_unhealthy(start_app: StartApp, gmail: FakeGmail) -> None:
    gmail.fail("/watch", 400)

    with start_app() as client:
        response = client.get("/health")

    assert response.status_code == 503
    assert response.json()["checks"]["watch"]["detail"] == "there is no watch yet"


@pytest.mark.parametrize(
    ("failures", "status", "code"),
    [(1, "degraded", 200), (4, "degraded", 200), (5, "unhealthy", 503)],
)
def test_failing_notifications_show_up_until_one_succeeds(
    app: TestClient, gmail: FakeGmail, failures: int, status: str, code: int
) -> None:
    gmail.fail("/history", *[503] * 3 * failures)
    for _ in range(failures):
        app.post("/webhook", json=notification())

    response = app.get("/health")
    assert response.status_code == code
    assert response.json()["checks"]["processing"] == {
        "status": status,
        "detail": f"failed {failures} times in a row: UnavailableError",
    }

    app.post("/webhook", json=notification())
    assert app.get("/health").json()["status"] == "healthy"


def test_unavailable_certificates_count_as_failing_notifications(
    start_app: StartApp, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("email_labeler.pubsub.FETCH_INTERVAL_AFTER_FAILURE", 0)
    google.certificate_failures.extend([503] * 5)

    with start_app() as client:
        for _ in range(5):
            assert client.post("/webhook", json=notification()).status_code == 503
        check = client.get("/health").json()["checks"]["processing"]

    assert check["status"] == "unhealthy"
    assert "CertificatesUnavailableError" in check["detail"]


def test_an_unexpected_error_counts_as_a_failing_notification(
    app: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MailProcessor, "process_new_mail", Mock(side_effect=RuntimeError))

    with pytest.raises(RuntimeError):
        app.post("/webhook", json=notification())

    assert app.get("/health").json()["checks"]["processing"]["status"] == "degraded"


def test_refused_pushes_do_not_change_the_failures(app: TestClient, gmail: FakeGmail) -> None:
    gmail.credentials["refresh_token"] = "another"
    gmail.access_token = "revoked"
    assert app.post("/webhook", json=notification()).status_code == 503

    for _ in range(5):
        headers = {"Authorization": "Bearer forged"}
        assert app.post("/webhook", json=notification(), headers=headers).status_code == 401

    assert app.get("/health").json()["checks"]["processing"] == {
        "status": "degraded",
        "detail": "failed 1 times in a row: CredentialsRejectedError",
    }


def test_an_unusable_database_makes_the_service_unready(app: TestClient, database: Path) -> None:
    assert app.get("/health/ready").status_code == 200

    break_database(database)

    assert app.get("/health/ready").status_code == 503
    assert app.get("/health/live").status_code == 200
    assert app.get("/health").json()["checks"]["watch"]["status"] == "unhealthy"


def test_the_report_does_not_reveal_the_mailbox(app: TestClient) -> None:
    assert "owner" not in app.get("/health").text
