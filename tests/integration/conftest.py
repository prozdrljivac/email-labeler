from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from email_labeler.app import create_app
from email_labeler.settings import load_settings
from tests.fake_gmail import FakeGmail
from tests.fake_google import FakeGoogle, SigningKey, notification

type StartApp = Callable[[], AbstractContextManager[TestClient]]


@pytest.fixture(scope="session")
def key() -> SigningKey:
    return SigningKey("current")


@pytest.fixture
def gmail() -> FakeGmail:
    return FakeGmail()


@pytest.fixture
def google(gmail: FakeGmail, key: SigningKey) -> FakeGoogle:
    return FakeGoogle(gmail, key)


@pytest.fixture
def database(tmp_path: Path) -> Path:
    return tmp_path / "state.db"


@pytest.fixture
def start_app(
    environment: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    google: FakeGoogle,
    key: SigningKey,
    rules_file: Path,
    database: Path,
) -> StartApp:
    """Start the real app; entering the client runs startup and leaving it runs shutdown."""
    monkeypatch.setenv("RULES_PATH", str(rules_file))
    monkeypatch.setenv("DATABASE_PATH", str(database))
    monkeypatch.setattr("email_labeler.gmail.random.uniform", lambda *_: 0)  # No retry waits.

    def start() -> AbstractContextManager[TestClient]:
        app = create_app(load_settings(), transport=httpx2.MockTransport(google))
        return TestClient(app, headers={"Authorization": f"Bearer {key.token()}"})

    return start


@pytest.fixture
def app(start_app: StartApp) -> Iterator[TestClient]:
    """An app that has already handled its first notification, so its position is known."""
    with start_app() as client:
        assert client.post("/webhook", json=notification()).status_code == 204
        yield client
