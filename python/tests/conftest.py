from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from email_labeler.config import GmailConfig, RulesConfig, StaticRulesProvider
from email_labeler.main import AppDependencies, create_app
from tests.fakes import FakeRepository, label, rule

SERVICE_ACCOUNT = "push@test.iam.gserviceaccount.com"


class FakeValidator:
    def __init__(self, valid: bool = True) -> None:
        self.valid = valid
        self.calls: list[tuple[str, str]] = []

    async def validate(self, token: str, expected_email: str) -> bool:
        self.calls.append((token, expected_email))
        return self.valid


class FakeHeartbeat:
    def __init__(self) -> None:
        self.signals: list[str] = []

    async def signal_success(self) -> None:
        self.signals.append("ok")

    async def signal_failure(self) -> None:
        self.signals.append("error")


class FixedClock:
    def __init__(self, now: datetime = datetime(2026, 1, 1, tzinfo=UTC)) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def gmail_config() -> GmailConfig:
    return GmailConfig(
        client_id="id",
        client_secret="secret",
        refresh_token="refresh",
        user_email="me",
        topic_name="projects/test/topics/gmail",
        service_account_email=SERVICE_ACCOUNT,
    )


def push_body(notification: object, raw_data: str | None = None) -> dict[str, object]:
    data = (
        raw_data
        if raw_data is not None
        else base64.b64encode(json.dumps(notification).encode()).decode()
    )
    return {
        "message": {"data": data, "messageId": "pubsub-1", "publishTime": "2026-01-01T00:00:00Z"},
        "subscription": "projects/test/subscriptions/gmail",
    }


AUTH = {"Authorization": "Bearer token"}


@pytest.fixture
def repo() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def validator() -> FakeValidator:
    return FakeValidator()


@pytest.fixture
def client(repo: FakeRepository, validator: FakeValidator) -> Iterator[TestClient]:
    deps = AppDependencies(
        gmail_config=gmail_config(),
        rules=StaticRulesProvider(
            RulesConfig(rules=[rule("@newsletter.com", label("Newsletters"))])
        ),
        repository=repo,
        token_validator=validator,
        heartbeat=FakeHeartbeat(),
        run_watch_renewal=False,
    )
    with TestClient(create_app(deps)) as c:
        yield c
