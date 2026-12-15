"""WireMock-backed fixtures (mirror tests/EmailLabeler.Integration.Tests/Fixtures)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from testcontainers.core.container import DockerContainer

WIREMOCK_IMAGE = "wiremock/wiremock:3.13.1"


class WireMock:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._admin = httpx.Client(base_url=f"{self.base_url}/__admin", timeout=10)

    def reset(self) -> None:
        self._admin.post("/reset").raise_for_status()

    def stub(self, method: str, path: str, status: int = 200, json: Any = None) -> None:
        response: dict[str, Any] = {"status": status}
        if json is not None:
            response["jsonBody"] = json
            response["headers"] = {"Content-Type": "application/json"}
        self._admin.post(
            "/mappings", json={"request": {"method": method, "urlPath": path}, "response": response}
        ).raise_for_status()

    def requests(self) -> list[dict[str, Any]]:
        body = self._admin.get("/requests").raise_for_status().json()
        return [r["request"] for r in body["requests"]]


@pytest.fixture(scope="session")
def wiremock() -> Iterator[WireMock]:
    container = DockerContainer(WIREMOCK_IMAGE).with_exposed_ports(8080)
    with container:
        url = f"http://{container.get_container_host_ip()}:{container.get_exposed_port(8080)}"
        deadline = time.monotonic() + 60
        while True:
            try:
                if httpx.get(f"{url}/__admin/mappings", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("WireMock did not become ready")
            time.sleep(0.5)
        yield WireMock(url)


@pytest.fixture
def gmail_stub(wiremock: WireMock) -> WireMock:
    wiremock.reset()
    return wiremock
