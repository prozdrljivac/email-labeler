import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from email_labeler.state import StateStore
from tests.fake_gmail import FakeGmail
from tests.fake_google import notification
from tests.integration.conftest import StartApp


def expire_watch_in(database: Path, remaining: timedelta) -> None:
    with StateStore(database) as store:
        store.save_watch(datetime.now(UTC), datetime.now(UTC) + remaining)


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


def test_gmail_is_asked_at_most_once_a_minute(
    app: TestClient, gmail: FakeGmail, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = gmail.count("GET /profile")
    now = 1000.0
    monkeypatch.setattr("email_labeler.health.time.monotonic", lambda: now)

    for _ in range(3):
        app.get("/health")
    assert gmail.count("GET /profile") == before + 1

    now += 61
    app.get("/health")
    assert gmail.count("GET /profile") == before + 2


@pytest.mark.parametrize(
    ("remaining", "status"), [(timedelta(hours=25), 200), (timedelta(hours=23), 503)]
)
def test_a_watch_that_was_not_renewed_in_time_is_unhealthy(
    app: TestClient, database: Path, remaining: timedelta, status: int
) -> None:
    expire_watch_in(database, remaining)

    assert app.get("/health").status_code == status


def test_a_missing_watch_is_unhealthy(start_app: StartApp, gmail: FakeGmail) -> None:
    gmail.fail("/watch", 400)

    with start_app() as client:
        response = client.get("/health")

    assert response.status_code == 503
    assert response.json()["checks"]["watch"]["detail"] == "there is no watch yet"


@pytest.mark.parametrize(
    ("failures", "status", "code"), [(1, "degraded", 200), (5, "unhealthy", 503)]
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


def test_an_unusable_database_makes_the_service_unready(app: TestClient, database: Path) -> None:
    assert app.get("/health/ready").status_code == 200

    break_database(database)

    assert app.get("/health/ready").status_code == 503
    assert app.get("/health/live").status_code == 200
    assert app.get("/health").json()["checks"]["watch"]["status"] == "unhealthy"


def test_the_report_does_not_reveal_the_mailbox(app: TestClient) -> None:
    assert "owner" not in app.get("/health").text
