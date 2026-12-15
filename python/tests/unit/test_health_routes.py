from fastapi.testclient import TestClient

from tests.fakes import FakeRepository


def test_health_degraded_returns_ok_json(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    body = response.json()
    assert body["status"] == "Degraded"
    assert {c["name"] for c in body["checks"]} == {"gmail", "watch-renewal"}


def test_health_unhealthy_returns_503(client: TestClient, repo: FakeRepository) -> None:
    repo.fail_on["check_connectivity"] = RuntimeError("down")
    assert client.get("/health").status_code == 503


def test_liveness_is_plain_text_healthy_even_when_gmail_down(
    client: TestClient, repo: FakeRepository
) -> None:
    repo.fail_on["check_connectivity"] = RuntimeError("down")
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "Healthy"
