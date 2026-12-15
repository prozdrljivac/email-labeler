import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from email_labeler.config import ConfigurationError, RulesProvider
from email_labeler.log_format import DotNetJsonFormatter
from email_labeler.main import app_from_environment, build_from_environment, create_app
from tests.unit.test_config import FULL_ENV


def _config(
    tmp_path: Path, text: str = "rules:\n  - match: {from: x}\n    actions: [{type: archive}]\n"
) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text)
    return path


def test_build_from_environment_wires_dependencies(tmp_path: Path) -> None:
    env = {**FULL_ENV, "WatchRenewal__IntervalDays": "2"}
    deps = build_from_environment(_config(tmp_path), env)
    assert deps.gmail_config.user_email == "user@example.com"
    assert isinstance(deps.rules, RulesProvider)
    assert deps.watch_settings.interval_days == 2.0
    client = TestClient(create_app(deps))  # no lifespan: no network calls
    assert client.get("/health/live").text == "Healthy"
    assert client.post("/labler").status_code == 401


def test_startup_reports_env_and_rule_errors_together(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError) as info:
        build_from_environment(_config(tmp_path, "rules:\n"), {})
    assert len(info.value.errors) == 7
    assert "At least one rule must be defined in config.yaml." in info.value.errors


def test_app_from_environment_exits_on_invalid_configuration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in FULL_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EMAIL_LABELER_CONFIG", str(_config(tmp_path)))
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    with pytest.raises(SystemExit):
        app_from_environment()


def test_json_formatter_matches_dotnet_shape() -> None:
    record = logging.LogRecord(
        "EmailLabeler.X", logging.WARNING, __file__, 1, "hello %s", ("world",), None
    )
    payload = json.loads(DotNetJsonFormatter().format(record))
    assert payload["LogLevel"] == "Warning"
    assert payload["Category"] == "EmailLabeler.X"
    assert payload["Message"] == "hello world"
    assert payload["Timestamp"].endswith("Z")


def test_json_formatter_includes_exception() -> None:
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        import sys

        record = logging.LogRecord("c", logging.ERROR, __file__, 1, "m", (), sys.exc_info())
    assert "RuntimeError: boom" in json.loads(DotNetJsonFormatter().format(record))["Exception"]
