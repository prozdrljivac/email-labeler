from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from email_labeler.app import create_app
from email_labeler.settings import load_settings


@pytest.fixture
def client(
    environment: dict[str, str], rules_file: Path, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    monkeypatch.setenv("RULES_PATH", str(rules_file))
    return TestClient(create_app(load_settings()))


def test_liveness_answers_ok(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_schema_is_not_exposed(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404
