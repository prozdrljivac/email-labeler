"""Black-box contract suite, runnable against any deployed build (C# or Python).

Set CONTRACT_TARGET_URL (e.g. http://localhost:5000). Only scenarios that need no valid
Google-signed token run here: production builds verify real Pub/Sub tokens and offer no
bypass. Authenticated processing parity is covered by the mirrored WireMock integration
suites on each side (see docs/current-behavior.md).
"""

from __future__ import annotations

import os

import httpx
import pytest

pytestmark = pytest.mark.contract

BASE_URL = os.environ.get("CONTRACT_TARGET_URL", "")


@pytest.fixture(scope="module")
def http() -> httpx.Client:
    if not BASE_URL:
        pytest.skip("CONTRACT_TARGET_URL is not set")
    return httpx.Client(base_url=BASE_URL, timeout=30)


ENVELOPE = {"message": {"data": "e30=", "messageId": "1", "publishTime": "x"}, "subscription": "s"}


def test_liveness_returns_plain_text_healthy(http: httpx.Client) -> None:
    response = http.get("/health/live")
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == "text/plain"
    assert response.text == "Healthy"


def test_health_body_shape_and_status_code_agree(http: httpx.Client) -> None:
    response = http.get("/health")
    assert response.headers["content-type"].split(";")[0] == "application/json"
    body = response.json()
    assert set(body) == {"status", "totalDurationMs", "checks"}
    assert body["status"] in {"Healthy", "Degraded", "Unhealthy"}
    assert response.status_code == (503 if body["status"] == "Unhealthy" else 200)
    assert sorted(c["name"] for c in body["checks"]) == ["gmail", "watch-renewal"]
    for check in body["checks"]:
        assert set(check) == {"name", "status", "description", "error"}


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer not-a-jwt"}],
    ids=["missing", "non-bearer", "invalid-token"],
)
def test_webhook_rejects_unauthenticated_requests(
    http: httpx.Client, headers: dict[str, str]
) -> None:
    response = http.post("/labler", json=ENVELOPE, headers=headers)
    assert response.status_code == 401
    assert response.content == b""


def test_unknown_route_is_not_found(http: httpx.Client) -> None:
    assert http.get("/does-not-exist").status_code == 404
