from pathlib import Path

import pytest

ENVIRONMENT = {
    "GMAIL_CLIENT_ID": "client-id",
    "GMAIL_CLIENT_SECRET": "client-secret",
    "GMAIL_REFRESH_TOKEN": "refresh-token",
    "GMAIL_USER_EMAIL": "owner@example.com",
    "PUBSUB_TOPIC_NAME": "projects/demo/topics/gmail",
    "PUBSUB_SERVICE_ACCOUNT_EMAIL": "push@demo.iam.gserviceaccount.com",
    "PUBSUB_AUDIENCE": "https://labeler.example.com/webhook",
}
OPTIONAL = ("SENTRY_DSN", "RULES_PATH", "DATABASE_PATH", "RESCAN_DAYS")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def environment(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    for name in OPTIONAL:
        monkeypatch.delenv(name, raising=False)
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    return ENVIRONMENT


@pytest.fixture
def rules_file(tmp_path: Path) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(
        'rules:\n  - match: {from: "@news.com"}\n    actions: [{type: label, label: News}]\n'
    )
    return path
