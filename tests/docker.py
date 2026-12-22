import os
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

import httpx2

IMAGE = os.environ.get("IMAGE", "email-labeler:test")

# The restrictions the deployment runs with.
RESTRICTED = ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges")


def docker(*arguments: str) -> str:
    """Run a docker command and return its output, without Docker's own warnings."""
    result = subprocess.run(["docker", *arguments], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout


def share(directory: Path) -> Path:
    """Let the container's user read files from a private temporary directory."""
    directory.chmod(0o755)
    for path in directory.iterdir():
        path.chmod(0o644)
    return directory


class Container:
    def __init__(self, container_id: str) -> None:
        self.id = container_id

    def url(self, port: int, scheme: str = "http") -> str:
        address = docker("port", self.id, str(port)).splitlines()[0]
        return f"{scheme}://{address}"

    def logs(self) -> str:
        command = ["docker", "logs", self.id]
        result = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        return result.stdout


@contextmanager
def running(
    *options: str, environment: Mapping[str, str], command: Sequence[str] = ()
) -> Iterator[Container]:
    variables = [f"--env={name}={value}" for name, value in environment.items()]
    container = Container(docker("run", "--detach", *options, *variables, IMAGE, *command).strip())
    try:
        yield container
    finally:
        docker("rm", "--force", "--volumes", container.id)


def wait_until(condition: Callable[[], bool], container: Container, seconds: int = 30) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            if condition():
                return
        except httpx2.TransportError:
            pass
        assert time.monotonic() < deadline, container.logs()
        time.sleep(0.1)
