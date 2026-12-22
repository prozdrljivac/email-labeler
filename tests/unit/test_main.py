from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from email_labeler.main import main


@pytest.fixture(autouse=True)
def serve(environment: dict[str, str], rules_file: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    serve = Mock()
    monkeypatch.setattr("uvicorn.run", serve)
    monkeypatch.setattr("email_labeler.main.configure_logging", serve.configure_logging)
    monkeypatch.setenv("RULES_PATH", str(rules_file))
    return serve


def test_valid_configuration_starts_the_server(serve: Mock) -> None:
    main()

    serve.configure_logging.assert_called_once_with()
    (app,), options = serve.call_args
    assert isinstance(app, FastAPI)
    assert options == {"host": "0.0.0.0", "port": 8000, "log_config": None, "access_log": False}


def assert_startup_fails(caplog: pytest.LogCaptureFixture, reason: str) -> None:
    with pytest.raises(SystemExit) as caught:
        main()

    assert caught.value.code == 1
    assert reason in caplog.text


def test_missing_variable_stops_startup(
    serve: Mock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("GMAIL_CLIENT_ID")

    assert_startup_fails(caplog, "GMAIL_CLIENT_ID")
    serve.assert_not_called()


def test_unknown_key_in_the_rules_stops_startup(
    serve: Mock, rules_file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rules_file.write_text(rules_file.read_text().replace("match:", "Match:"))

    assert_startup_fails(caplog, "rules.0.Match")
    serve.assert_not_called()


@pytest.mark.parametrize(
    "dsn", ["https://secret-key", "https://key@host:secret-key/1", "https://secret-key@[host/1"]
)
def test_a_malformed_sentry_dsn_stops_startup_without_showing_it(
    serve: Mock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, dsn: str
) -> None:
    monkeypatch.setenv("SENTRY_DSN", dsn)

    assert_startup_fails(caplog, "SENTRY_DSN")
    assert "secret-key" not in caplog.text
    serve.assert_not_called()


def test_sentry_is_configured_only_with_a_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    configure = Mock()
    monkeypatch.setattr("email_labeler.main.configure_sentry", configure)

    main()
    configure.assert_not_called()

    monkeypatch.setenv("SENTRY_DSN", "https://key@sentry.example.com/1")
    main()
    configure.assert_called_once_with("https://key@sentry.example.com/1")
