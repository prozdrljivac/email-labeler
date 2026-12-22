import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx2
import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from email_labeler.observability import JsonFormatter, configure_logging, configure_sentry
from tests.fake_gmail import FakeGmail
from tests.fake_google import FakeGoogle, notification
from tests.integration.conftest import StartApp, wait_until

PERSONAL = ("friend", "Secret plans", "owner@", "client-secret", "refresh-token", "access-1", "eyJ")


class Sent(Transport):
    """Keeps what would go to Sentry."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[dict[str, Any]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        for item in envelope.items:
            if item.payload.json is not None:
                self.items.append(item.payload.json)

    def messages(self) -> list[str]:
        return [str(i.get("logentry", {}).get("formatted") or i.get("message")) for i in self.items]

    def check_ins(self) -> list[dict[str, Any]]:
        return [item for item in self.items if "monitor_slug" in item]


@pytest.fixture
def sentry(monkeypatch: pytest.MonkeyPatch) -> Iterator[Sent]:
    """The real Sentry configuration with only the network replaced."""
    sent = Sent()
    init = sentry_sdk.init
    monkeypatch.setattr(sentry_sdk, "init", lambda **options: init(**options, transport=sent))
    configure_sentry("https://key@sentry.example.com/1")
    yield sent
    sentry_sdk.get_client().close()
    init()


def notify(client: TestClient) -> int:
    return client.post("/webhook", json=notification()).status_code


def test_revoked_credentials_reach_sentry(sentry: Sent, app: TestClient, gmail: FakeGmail) -> None:
    gmail.credentials["refresh_token"] = "another"
    gmail.access_token = "revoked"

    notify(app)

    assert any("re-mint GMAIL_REFRESH_TOKEN" in message for message in sentry.messages())


def test_a_broken_rules_edit_reaches_sentry(
    sentry: Sent, app: TestClient, rules_file: Path
) -> None:
    rules_file.write_text("Rules: []")

    notify(app)

    assert any("Keeping the last good rules" in message for message in sentry.messages())


def test_a_rescan_reaches_sentry_with_the_count(
    sentry: Sent, app: TestClient, gmail: FakeGmail
) -> None:
    gmail.receive("m1", "a@news.com")
    gmail.oldest_history_id = gmail.history_id

    notify(app)

    events = [(str(item.get("message")), item.get("level")) for item in sentry.items]
    assert any("Rescanned 1 inbox messages from the last 7" in m for m, _ in events)
    assert {level for message, level in events if "Rescanned" in message} == {"warning"}


def test_a_renewed_watch_checks_in(sentry: Sent, app: TestClient) -> None:
    wait_until(lambda: bool(sentry.check_ins()))

    (check_in,) = sentry.check_ins()
    assert check_in["monitor_slug"] == "gmail-watch-renewal"
    assert check_in["status"] == "ok"
    assert check_in["monitor_config"] == {
        "schedule": {"type": "interval", "value": 1, "unit": "day"},
        "checkin_margin": 360,
    }


def test_a_failed_renewal_checks_in_as_an_error(
    sentry: Sent, start_app: StartApp, gmail: FakeGmail
) -> None:
    gmail.fail("/watch", 400)

    with start_app():
        wait_until(lambda: bool(sentry.check_ins()))

    assert [check_in["status"] for check_in in sentry.check_ins()] == ["error"]


def test_google_gets_no_trace_headers(
    sentry: Sent, app: TestClient, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers: set[str] = set()
    answer = FakeGoogle.__call__

    async def record(google: FakeGoogle, request: httpx2.Request) -> httpx2.Response:
        headers.update(request.headers)
        return await answer(google, request)

    monkeypatch.setattr(FakeGoogle, "__call__", record)
    notify(app)

    assert "authorization" in headers
    assert not headers & {"sentry-trace", "baggage"}


def test_nothing_personal_reaches_the_logs_or_sentry(
    sentry: Sent,
    app: TestClient,
    gmail: FakeGmail,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.handler.setFormatter(JsonFormatter())
    # As configure_logging does. INFO comes last, because each call also sets the handler's level.
    caplog.set_level(logging.WARNING, logger="httpx2")
    caplog.set_level(logging.INFO)
    sender = "Friend <friend@news.com>"

    gmail.receive("m1", sender)
    gmail.receive("m2", sender)
    gmail.fail("/m2/modify", 400, 400)
    assert notify(app) == 204

    gmail.receive("m3", sender)
    gmail.fail("/messages/m3", *[httpx2.ReadError("friend@news.com")] * 3)
    assert notify(app) == 503

    crash = Mock(side_effect=RuntimeError("unexpected"))
    monkeypatch.setattr("email_labeler.rules.RuleSet.actions_for", crash)
    app.cookies.set("friend", "1")
    with pytest.raises(RuntimeError):
        app.post("/webhook?friend=1", json=notification(), headers={"X-Friend": "1"})

    requests = [item["request"] for item in sentry.items if "request" in item]
    assert requests
    for request in requests:
        assert not request.get("headers")
        assert not request.keys() & {"query_string", "cookies", "data", "env"}
    assert not any("user" in item for item in sentry.items)

    events = json.dumps(sentry.items)
    assert "Message m2 cannot be organized" in events
    assert "unexpected" in events
    assert "Message m1: label" in caplog.text
    for secret in PERSONAL:
        assert secret not in events
        assert secret not in caplog.text


def test_logs_are_json_lines_on_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        configure_logging()
        logging.getLogger("email_labeler").info("Message %s\nnext", "m1")
        logging.getLogger("httpx2").info("noise")
        try:
            raise ValueError("broken")
        except ValueError:
            logging.getLogger("email_labeler").exception("Failed")
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
        logging.getLogger("httpx2").setLevel(logging.NOTSET)

    first, second = (json.loads(line) for line in capsys.readouterr().out.splitlines())
    assert first.pop("time").endswith("+00:00")
    assert first == {"level": "INFO", "logger": "email_labeler", "message": "Message m1\nnext"}
    assert second["level"] == "ERROR"
    assert "ValueError: broken" in second["exception"]
