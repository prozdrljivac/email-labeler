from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from email_labeler.main import main


@pytest.fixture(autouse=True)
def serve(environment: dict[str, str], rules_file: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    serve = Mock()
    monkeypatch.setattr("uvicorn.run", serve)
    monkeypatch.setenv("RULES_PATH", str(rules_file))
    return serve


def test_valid_configuration_starts_the_server(serve: Mock) -> None:
    main()

    (app,), options = serve.call_args
    assert isinstance(app, FastAPI)
    assert options == {"host": "0.0.0.0", "port": 8000}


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
