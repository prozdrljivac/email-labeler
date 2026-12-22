import ssl
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from tests.conftest import ENVIRONMENT
from tests.docker import RESTRICTED, Container, docker, running, share, wait_until
from tests.fake_google import notification

HOSTS = (
    "gmail.googleapis.com",
    "oauth2.googleapis.com",
    "www.googleapis.com",
    "sentry.example.com",
)
TESTS = Path(__file__).parent.parent


@dataclass(frozen=True)
class Google:
    """The fake Google in its container."""

    http: httpx2.Client

    def control(self, action: str, **params: str | int) -> None:
        self.http.post(f"/control/{action}", params=params).raise_for_status()

    def receive(self, message_id: str, sender: str = "a@news.com", *, days_old: int = 0) -> None:
        self.control("receive", message_id=message_id, sender=sender, days_old=days_old)

    def token(self, **claims: object) -> str:
        return str(self.http.post("/control/token", json=claims).raise_for_status().json())

    def _state(self) -> Mapping[str, Any]:
        return dict(self.http.get("/control/state").raise_for_status().json())

    def labels_of(self, message_id: str) -> set[str]:
        return set(self._state()["labels"][message_id])

    def calls(self) -> list[str]:
        return list(self._state()["calls"])

    def sentry(self) -> str:
        return "\n".join(self._state()["sentry"])


@dataclass(frozen=True)
class Service:
    """The image under test."""

    container: Container
    http: httpx2.Client
    google: Google
    rules: Path

    def edit_rules(self, content: str) -> None:
        self.rules.write_text(content)
        # Docker Desktop shows the old file for some milliseconds.
        path = f"/config/{self.rules.name}"
        wait_until(
            lambda: docker("exec", self.container.id, "cat", path) == content, self.container
        )

    def notify(self, body: Mapping[str, object] | None = None, **claims: object) -> int:
        headers = {"Authorization": f"Bearer {self.google.token(**claims)}"}
        body = notification() if body is None else body
        return self.http.post("/webhook", json=body, headers=headers).status_code


type StartService = Callable[[], AbstractContextManager[Service]]


@pytest.fixture(scope="session")
def certificates(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("certificates")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Fake Google")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host) for host in (*HOSTS, "localhost")]),
            critical=False,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    (directory / "server.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    (directory / "server.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return share(directory)


@pytest.fixture
def network() -> Iterator[str]:
    name = f"email-labeler-{uuid.uuid4().hex[:8]}"
    docker("network", "create", name)
    yield name
    docker("network", "rm", name)


@pytest.fixture
def google(network: str, certificates: Path) -> Iterator[Google]:
    options = (
        f"--network={network}",
        *(f"--network-alias={host}" for host in HOSTS),
        "--publish=127.0.0.1::443",
        "--user=0",
        f"--volume={TESTS}:/fake/tests:ro",
        f"--volume={certificates}:/certificates:ro",
        "--workdir=/fake",
    )
    command = ("/app/bin/python", "-m", "tests.e2e.google_server")
    with running(*options, environment={}, command=command) as container:
        url = container.url(443, "https").replace("127.0.0.1", "localhost")
        trust = ssl.create_default_context(cafile=certificates / "server.pem")
        with httpx2.Client(base_url=url, verify=trust) as http:
            wait_until(lambda: http.get("/control/state").is_success, container)
            yield Google(http)


@pytest.fixture
def rules(rules_file: Path) -> Path:
    share(rules_file.parent)
    return rules_file


@pytest.fixture
def start_service(
    network: str, google: Google, certificates: Path, rules: Path
) -> Iterator[StartService]:
    """Start the image; every start uses the same database volume."""
    volume = f"{network}-data"
    docker("volume", "create", volume)
    options = (
        *RESTRICTED,
        f"--network={network}",
        "--publish=127.0.0.1::8000",
        f"--volume={volume}:/data",
        f"--volume={rules.parent}:/config:ro",
        f"--volume={certificates}:/certificates:ro",
    )
    environment = ENVIRONMENT | {
        "SENTRY_DSN": "https://key@sentry.example.com/1",
        "SENTRY_RELEASE": "e2e",
        "SSL_CERT_FILE": "/certificates/server.pem",
    }

    @contextmanager
    def start() -> Iterator[Service]:
        with (
            running(*options, environment=environment) as container,
            httpx2.Client(base_url=container.url(8000), timeout=30) as http,
        ):
            wait_until(lambda: http.get("/health/ready").is_success, container)
            yield Service(container, http, google, rules)

    yield start
    docker("volume", "rm", volume)


@pytest.fixture
def service(start_service: StartService) -> Iterator[Service]:
    """A service that has renewed its watch and finished its first run."""
    with start_service() as service:
        wait_until(lambda: "Watch renewed" in service.container.logs(), service.container)
        assert service.notify() == 204
        yield service
