from fastapi.testclient import TestClient

from email_labeler.app import create_app


def test_liveness_answers_ok() -> None:
    response = TestClient(create_app()).get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_schema_is_not_exposed() -> None:
    client = TestClient(create_app())

    assert {client.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")} == {404}
