import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from email_labeler.app import create_app
from email_labeler.settings import load_settings
from email_labeler.state import State, StateStore
from tests.fake_gmail import FakeGmail
from tests.fake_google import FakeGoogle, SigningKey, notification

type StartApp = Callable[[], AbstractContextManager[TestClient]]


def load(database: Path) -> State:
    with StateStore(database) as store:
        return store.load()


def wait_until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "the background work did not finish"
        time.sleep(0.005)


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
def app(start_app: StartApp, database: Path) -> Iterator[TestClient]:
    """An app that has renewed its watch and handled its first notification."""
    with start_app() as client:
        wait_until(lambda: load(database).watch_expires_at is not None)
        assert client.post("/webhook", json=notification()).status_code == 204
        yield client
