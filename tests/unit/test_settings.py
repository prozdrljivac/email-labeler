from pathlib import Path

import pytest

from email_labeler.settings import SettingsError, load_settings

REQUIRED = {
    "GMAIL_CLIENT_ID": "client-id",
    "GMAIL_CLIENT_SECRET": "client-secret",
    "GMAIL_REFRESH_TOKEN": "refresh-token",
    "GMAIL_USER_EMAIL": "owner@example.com",
    "PUBSUB_TOPIC_NAME": "projects/demo/topics/gmail",
    "PUBSUB_SERVICE_ACCOUNT_EMAIL": "push@demo.iam.gserviceaccount.com",
    "PUBSUB_AUDIENCE": "https://labeler.example.com/webhook",
}
OPTIONAL = ("SENTRY_DSN", "RULES_PATH", "DATABASE_PATH", "RESCAN_DAYS")


@pytest.fixture(autouse=True)
def environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in OPTIONAL:
        monkeypatch.delenv(name, raising=False)
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value)


def test_reads_required_values_and_applies_defaults() -> None:
    settings = load_settings()

    assert settings.gmail_client_id == "client-id"
    assert settings.gmail_refresh_token.get_secret_value() == "refresh-token"
    assert settings.sentry_dsn is None
    assert settings.rules_path == Path("/config/config.yaml")
    assert settings.database_path == Path("/data/email-labeler.db")
    assert settings.rescan_days == 7


def test_reads_optional_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RULES_PATH", "rules.yaml")
    monkeypatch.setenv("DATABASE_PATH", "state.db")
    monkeypatch.setenv("RESCAN_DAYS", "3")
    monkeypatch.setenv("SENTRY_DSN", "https://key@sentry.example.com/1")

    settings = load_settings()

    assert settings.rules_path == Path("rules.yaml")
    assert settings.database_path == Path("state.db")
    assert settings.rescan_days == 3
    assert settings.sentry_dsn is not None


@pytest.mark.parametrize("name", REQUIRED)
@pytest.mark.parametrize("value", [None, "", "   "])
def test_missing_or_blank_required_value_is_named(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)

    with pytest.raises(SettingsError, match=rf"^{name}: "):
        load_settings()


def test_every_problem_is_reported_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GMAIL_CLIENT_ID")
    monkeypatch.setenv("RESCAN_DAYS", "0")

    with pytest.raises(SettingsError) as caught:
        load_settings()

    assert [line.split(":")[0] for line in str(caught.value).splitlines()] == [
        "GMAIL_CLIENT_ID",
        "RESCAN_DAYS",
    ]


def test_malformed_topic_name_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBSUB_TOPIC_NAME", "gmail")

    with pytest.raises(SettingsError, match=r"^PUBSUB_TOPIC_NAME: "):
        load_settings()


def test_secrets_do_not_appear_in_the_representation() -> None:
    representation = repr(load_settings())

    assert "client-secret" not in representation
    assert "refresh-token" not in representation
