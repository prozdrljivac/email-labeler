from unittest.mock import Mock

import pytest

from email_labeler import main
from email_labeler.settings import SettingsError


def test_invalid_configuration_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    serve = Mock()
    monkeypatch.setattr("uvicorn.run", serve)
    monkeypatch.setattr(
        main, "load_settings", Mock(side_effect=SettingsError("GMAIL_CLIENT_ID: missing"))
    )

    with pytest.raises(SystemExit, match="GMAIL_CLIENT_ID: missing"):
        main.main()

    serve.assert_not_called()


def test_valid_configuration_starts_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    serve = Mock()
    monkeypatch.setattr("uvicorn.run", serve)
    monkeypatch.setattr(main, "load_settings", Mock())

    main.main()

    serve.assert_called_once()
