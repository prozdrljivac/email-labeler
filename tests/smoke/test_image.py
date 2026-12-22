"""Checks the image alone, as the deployment runs it. Google is not reachable."""

import json
import subprocess
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest

from tests.conftest import ENVIRONMENT
from tests.docker import IMAGE, RESTRICTED, Container, docker, running, share, wait_until


@pytest.fixture
def rules(rules_file: Path) -> Path:
    return share(rules_file.parent)


@pytest.fixture
def service(rules: Path) -> Iterator[Container]:
    options = (*RESTRICTED, "--publish=127.0.0.1::8000", "--volume=/data")
    with running(*options, f"--volume={rules}:/config:ro", environment=ENVIRONMENT) as container:
        url = container.url(8000)
        wait_until(lambda: httpx2.get(f"{url}/health/live").is_success, container)
        yield container


def test_the_service_starts_with_the_restrictions_of_the_deployment(service: Container) -> None:
    url = service.url(8000)

    assert httpx2.get(f"{url}/health/ready").status_code == 200
    assert httpx2.post(f"{url}/webhook").status_code == 401
    for line in service.logs().splitlines():
        json.loads(line)


def test_the_service_stops_quickly(service: Container) -> None:
    docker("stop", "--timeout=5", service.id)

    # 137 would mean that it ignored the request and was killed.
    assert docker("inspect", "--format={{.State.ExitCode}}", service.id).strip() in ("0", "143")


def test_the_image_runs_as_an_unprivileged_user() -> None:
    assert docker("inspect", "--format={{.Config.User}}", IMAGE).strip() == "10001:10001"


@pytest.mark.parametrize("missing", ["GMAIL_REFRESH_TOKEN", "PUBSUB_AUDIENCE"])
def test_a_missing_setting_stops_the_service_and_is_named(rules: Path, missing: str) -> None:
    variables = [f"--env={name}={value}" for name, value in ENVIRONMENT.items() if name != missing]
    command = ["docker", "run", "--rm", *variables, f"--volume={rules}:/config:ro", IMAGE]

    result = subprocess.run(command, capture_output=True, text=True, timeout=30)

    assert result.returncode == 1
    assert missing in result.stdout
