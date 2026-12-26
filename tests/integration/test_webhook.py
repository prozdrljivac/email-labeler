import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from tests.fake_gmail import FakeGmail
from tests.fake_google import FakeGoogle, SigningKey, notification, push
from tests.integration.conftest import StartApp, load

RULES = """
rules:
  - match: {from: "@news.com"}
    actions: [{type: label, label: News}, {type: archive}]
  - match: {from: "daily"}
    actions: [{type: label, label: News}, {type: label, label: Daily}]
"""


@pytest.fixture(autouse=True)
def rules(rules_file: Path) -> None:
    rules_file.write_text(RULES)


def notify(client: TestClient) -> int:
    return client.post("/webhook", json=notification()).status_code


def test_matching_mail_is_labeled_and_archived(
    app: TestClient, gmail: FakeGmail, database: Path
) -> None:
    gmail.receive("m1", "Someone <a@news.com>")
    gmail.receive("m2", "Friend <friend@example.com>")

    assert notify(app) == 204

    assert gmail.labels_of("m1") == {"UNREAD", "News"}
    assert gmail.labels_of("m2") == {"UNREAD", "INBOX"}
    assert gmail.count("POST /messages/m2/modify") == 0
    state = load(database)
    assert state.history_position == 102
    assert state.last_processed_at is not None


def test_a_false_display_name_does_not_get_the_label_of_an_address(
    app: TestClient, gmail: FakeGmail, rules_file: Path
) -> None:
    rules_file.write_text(
        'rules:\n  - match: {address: "@bank.com"}\n    actions: [{type: label, label: Bank}]\n'
    )
    gmail.receive("m1", '"info@bank.com" <other@bad.com>')
    gmail.receive("m2", "Bank <info@bank.com>")

    assert notify(app) == 204

    assert gmail.labels_of("m1") == {"UNREAD", "INBOX"}
    assert gmail.labels_of("m2") == {"UNREAD", "INBOX", "Bank"}


def test_every_matching_rule_applies_in_one_change(app: TestClient, gmail: FakeGmail) -> None:
    gmail.receive("m1", "Daily <a@news.com>")

    assert notify(app) == 204

    assert gmail.labels_of("m1") == {"UNREAD", "News", "Daily"}
    assert gmail.count("POST /messages/m1/modify") == 1


def test_the_notification_caused_by_organizing_changes_nothing(
    app: TestClient, gmail: FakeGmail, database: Path
) -> None:
    gmail.receive("m1", "a@news.com")
    notify(app)

    assert notify(app) == 204

    assert gmail.count("POST /messages/m1/modify") == 1
    assert load(database).history_position == gmail.history_id


def test_a_passing_outage_is_absorbed(app: TestClient, gmail: FakeGmail) -> None:
    gmail.receive("m1", "a@news.com")
    gmail.fail("/history", 503, 503)

    assert notify(app) == 204

    assert gmail.labels_of("m1") == {"UNREAD", "News"}


@pytest.mark.parametrize("path", ["/history", "/messages/m2", "/messages/m2/modify", "/labels"])
def test_a_lasting_outage_is_retried_without_losing_mail(
    app: TestClient, gmail: FakeGmail, database: Path, path: str
) -> None:
    gmail.receive("m1", "a@example.com")
    gmail.receive("m2", "a@news.com")
    gmail.fail(path, 503, 503, 503)

    assert notify(app) == 503
    assert load(database).history_position == 100

    assert notify(app) == 204
    assert gmail.labels_of("m2") == {"UNREAD", "News"}
    assert load(database).history_position == 102


def test_a_retry_continues_where_the_last_attempt_stopped(
    app: TestClient, gmail: FakeGmail
) -> None:
    for number in range(3):
        gmail.receive(f"m{number}", "a@news.com")
    gmail.fail("/messages/m1", 403, 403, 403)
    assert notify(app) == 503

    assert notify(app) == 204

    assert gmail.count("GET /messages/m0") == 1
    for number in range(3):
        assert gmail.labels_of(f"m{number}") == {"UNREAD", "News"}


def test_simultaneous_notifications_run_one_after_the_other(
    app: TestClient, gmail: FakeGmail, database: Path
) -> None:
    for number in range(3):
        gmail.receive(f"m{number}", "a@news.com")

    with ThreadPoolExecutor() as pool:
        statuses = list(pool.map(lambda _: notify(app), range(4)))

    assert statuses == [204] * 4
    for number in range(3):
        assert gmail.count(f"POST /messages/m{number}/modify") == 1
    assert load(database).history_position == gmail.history_id


def test_mail_that_arrives_while_the_service_is_down_is_processed(
    start_app: StartApp, gmail: FakeGmail
) -> None:
    with start_app() as client:
        assert notify(client) == 204
    gmail.receive("m1", "a@news.com")

    with start_app() as client:
        assert notify(client) == 204

    assert gmail.labels_of("m1") == {"UNREAD", "News"}


@pytest.mark.parametrize(
    "claims",
    [{"aud": "https://other.example.com"}, {"email": "other@example.com"}, {"exp": 1}],
)
def test_an_unauthenticated_push_reaches_neither_the_mailbox_nor_the_parser(
    app: TestClient,
    gmail: FakeGmail,
    key: SigningKey,
    caplog: pytest.LogCaptureFixture,
    claims: dict[str, object],
) -> None:
    before = len(gmail.calls)
    token = key.token(**claims)

    response = app.post(
        "/webhook",
        content=b"not json",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    assert len(gmail.calls) == before
    assert "Push refused" in caplog.text
    assert token not in caplog.text


def test_a_push_waits_while_certificates_are_unavailable(
    start_app: StartApp, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("email_labeler.pubsub.FETCH_INTERVAL_AFTER_FAILURE", 0)
    google.certificate_failures.append(503)

    with start_app() as client:
        assert notify(client) == 503
        assert notify(client) == 204


@pytest.mark.parametrize(
    "body", [push("not json"), {}, notification(email="someone-else@example.com")]
)
def test_a_push_that_can_never_work_is_not_retried(
    app: TestClient, gmail: FakeGmail, caplog: pytest.LogCaptureFixture, body: object
) -> None:
    before = len(gmail.calls)

    assert app.post("/webhook", json=body).status_code == 204

    assert len(gmail.calls) == before
    assert [record.levelno for record in caplog.records if "ignored" in record.message] == [
        logging.WARNING
    ]
    assert "@" not in caplog.text


def test_the_mailbox_address_is_compared_in_any_case(app: TestClient, gmail: FakeGmail) -> None:
    gmail.receive("m1", "a@news.com")

    app.post("/webhook", json=notification(email="Owner@Example.com"))

    assert "News" in gmail.labels_of("m1")


def test_the_configured_mailbox_address_is_compared_in_any_case(
    start_app: StartApp, monkeypatch: pytest.MonkeyPatch, database: Path
) -> None:
    monkeypatch.setenv("GMAIL_USER_EMAIL", "OWNER@example.com")

    with start_app() as client:
        assert notify(client) == 204

    assert load(database).history_position is not None


def test_revoked_credentials_are_reported_with_the_way_out(
    app: TestClient, gmail: FakeGmail, database: Path, caplog: pytest.LogCaptureFixture
) -> None:
    gmail.credentials["refresh_token"] = "another"
    gmail.access_token = "revoked"

    assert notify(app) == 503

    assert "re-mint GMAIL_REFRESH_TOKEN" in caplog.text
    assert "owner@" not in caplog.text
    assert load(database).history_position == 100


def test_a_broken_rules_edit_keeps_the_last_good_rules(
    app: TestClient, gmail: FakeGmail, rules_file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rules_file.write_text(RULES.replace("match:", "Match:"))
    gmail.receive("m1", "a@news.com")

    assert notify(app) == 204

    assert "News" in gmail.labels_of("m1")
    assert "Match: Extra inputs are not permitted" in caplog.text


@pytest.mark.parametrize(
    ("path", "status", "level", "reason"),
    [
        ("/messages/m1", 404, "INFO", "m1 is gone"),
        ("/m1/modify", 400, "ERROR", "m1 cannot be organized"),
    ],
)
def test_one_message_that_cannot_be_organized_does_not_block_the_rest(
    app: TestClient,
    gmail: FakeGmail,
    database: Path,
    caplog: pytest.LogCaptureFixture,
    path: str,
    status: int,
    level: str,
    reason: str,
) -> None:
    caplog.set_level(logging.INFO)
    gmail.receive("m1", "a@news.com")
    gmail.receive("m2", "a@news.com")
    gmail.fail(path, status)

    assert notify(app) == 204

    assert "INBOX" in gmail.labels_of("m1")
    assert gmail.labels_of("m2") == {"UNREAD", "News"}
    assert load(database).history_position == 102
    assert [r.levelname for r in caplog.records if reason in r.getMessage()] == [level]


def test_an_unusable_database_is_retried(
    app: TestClient, gmail: FakeGmail, database: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with closing(sqlite3.connect(database, autocommit=True)) as connection:
        connection.execute("ALTER TABLE state RENAME TO broken")

    assert notify(app) == 503
    assert "Processing stopped" in caplog.text


def test_logs_do_not_contain_addresses_or_subjects(
    app: TestClient, gmail: FakeGmail, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    gmail.receive("m1", "Friend <friend@news.com>")
    gmail.receive("m2", "Friend <friend@news.com>")
    gmail.receive("m3", "Daily <friend@other.com>")
    gmail.fail("/m2/modify", 400, 400)
    gmail.fail("/history", httpx2.ReadError("friend@news.com"))

    notify(app)

    assert "Message m1: label (rule 0)" in caplog.text
    assert "Message m3: label (rule 1)" in caplog.text
    for secret in ("friend", "Secret plans", "owner@", "client-secret", "refresh-token", "access-"):
        assert secret not in caplog.text
