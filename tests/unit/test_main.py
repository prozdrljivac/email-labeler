from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from email_labeler.main import main


@pytest.fixture(autouse=True)
def serve(environment: dict[str, str], rules_file: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    serve = Mock()
    monkeypatch.setattr("uvicorn.run", serve)
    monkeypatch.setattr("email_labeler.main.configure_logging", Mock())
    monkeypatch.setenv("RULES_PATH", str(rules_file))
    return serve


def test_valid_configuration_starts_the_server(serve: Mock) -> None:
    main()

    (app,), options = serve.call_args
    assert isinstance(app, FastAPI)
    assert options == {"host": "0.0.0.0", "port": 8000, "log_config": None, "access_log": False}


def test_missing_variable_stops_startup(serve: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GMAIL_CLIENT_ID")

    with pytest.raises(SystemExit, match="GMAIL_CLIENT_ID"):
        main()

    serve.assert_not_called()


def test_unknown_key_in_the_rules_stops_startup(serve: Mock, rules_file: Path) -> None:
    rules_file.write_text(rules_file.read_text().replace("match:", "Match:"))

    with pytest.raises(SystemExit, match=r"rules\.0\.Match"):
        main()

    serve.assert_not_called()


def test_a_malformed_sentry_dsn_stops_startup_without_showing_it(
    serve: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SENTRY_DSN", "https://secret-key")

    with pytest.raises(SystemExit, match="SENTRY_DSN") as caught:
        main()

    assert "secret-key" not in str(caught.value)
    serve.assert_not_called()


def test_sentry_is_configured_only_with_a_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    configure = Mock()
    monkeypatch.setattr("email_labeler.main.configure_sentry", configure)

    main()
    configure.assert_not_called()

    monkeypatch.setenv("SENTRY_DSN", "https://key@sentry.example.com/1")
    main()
    configure.assert_called_once_with("https://key@sentry.example.com/1")
