"""Gmail adapter + full webhook flow against WireMock (mirrors the C# integration suite)."""

from __future__ import annotations

import time
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from email_labeler.adapters.gmail import AccessTokenProvider, GmailRepository
from email_labeler.config import RulesConfig, StaticRulesProvider
from email_labeler.main import AppDependencies, create_app
from tests.conftest import AUTH, FakeHeartbeat, FakeValidator, gmail_config, push_body
from tests.fakes import label, rule
from tests.integration.conftest import WireMock

pytestmark = pytest.mark.integration

USER = "/gmail/v1/users/me"
NOTIFICATION = {"emailAddress": "user@gmail.com", "historyId": 12345}


def _repo(stub: WireMock, tokens: AccessTokenProvider | None = None) -> GmailRepository:
    return GmailRepository(
        httpx.AsyncClient(timeout=10),
        tokens or AccessTokenProvider.anonymous(),
        "me",
        "projects/test/topics/gmail",
        stub.base_url,
    )


def _client(
    stub: WireMock, tokens: AccessTokenProvider | None = None, renew: bool = False
) -> TestClient:
    deps = AppDependencies(
        gmail_config=gmail_config(),
        rules=StaticRulesProvider(
            RulesConfig(rules=[rule("@newsletter.com", label("Newsletters"))])
        ),
        repository=_repo(stub, tokens),
        token_validator=FakeValidator(),
        heartbeat=FakeHeartbeat(),
        run_watch_renewal=renew,
    )
    return TestClient(create_app(deps))


@pytest.fixture
def app_client(gmail_stub: WireMock) -> Iterator[TestClient]:
    with _client(gmail_stub) as client:
        yield client


def _message(id_: str, sender: str) -> dict[str, object]:
    return {
        "id": id_,
        "threadId": "t",
        "labelIds": ["INBOX", "UNREAD"],
        "payload": {
            "headers": [
                {"name": "From", "value": sender},
                {"name": "Subject", "value": "Weekly digest"},
            ]
        },
    }


# ----------------------------------------------------------------- adapter


async def test_get_email_returns_email_with_headers_and_labels(gmail_stub: WireMock) -> None:
    gmail_stub.stub("GET", f"{USER}/messages/msg1", json=_message("msg1", "a@b.com"))
    email = await _repo(gmail_stub).get_email("msg1")
    assert email is not None
    assert (email.from_, email.subject, email.label_ids) == (
        "a@b.com",
        "Weekly digest",
        ("INBOX", "UNREAD"),
    )


async def test_get_email_returns_none_when_message_no_longer_exists(gmail_stub: WireMock) -> None:
    gmail_stub.stub("GET", f"{USER}/messages/gone", status=404, json={"error": {"code": 404}})
    assert await _repo(gmail_stub).get_email("gone") is None


async def test_label_exists_applies_without_creating(gmail_stub: WireMock) -> None:
    gmail_stub.stub(
        "GET", f"{USER}/labels", json={"labels": [{"id": "Label_1", "name": "Newsletters"}]}
    )
    gmail_stub.stub("POST", f"{USER}/messages/msg1/modify", json={"id": "msg1"})
    repo = _repo(gmail_stub)
    await repo.ensure_label_exists("Newsletters")
    await repo.apply_label("msg1", "Newsletters")
    methods = [(r["method"], r["url"]) for r in gmail_stub.requests()]
    assert ("POST", f"{USER}/labels") not in methods


async def test_label_does_not_exist_creates_and_applies(gmail_stub: WireMock) -> None:
    gmail_stub.stub("GET", f"{USER}/labels", json={"labels": []})
    gmail_stub.stub("POST", f"{USER}/labels", json={"id": "Label_new", "name": "New"})
    gmail_stub.stub("POST", f"{USER}/messages/msg1/modify", json={"id": "msg1"})
    await _repo(gmail_stub).apply_label("msg1", "New")
    modify = [r for r in gmail_stub.requests() if r["url"].endswith("/modify")]
    assert "Label_new" in modify[0]["body"]


async def test_archive_removes_inbox_label(gmail_stub: WireMock) -> None:
    gmail_stub.stub("POST", f"{USER}/messages/msg1/modify", json={"id": "msg1"})
    await _repo(gmail_stub).archive("msg1")
    body = gmail_stub.requests()[0]["body"]
    assert "removeLabelIds" in body
    assert "INBOX" in body


# ----------------------------------------------------------------- full webhook flow


def test_labler_payload_processes_email_and_applies_label(
    gmail_stub: WireMock, app_client: TestClient
) -> None:
    gmail_stub.stub(
        "GET",
        f"{USER}/history",
        json={"history": [{"messagesAdded": [{"message": {"id": "msg123"}}]}]},
    )
    gmail_stub.stub(
        "GET", f"{USER}/messages/msg123", json=_message("msg123", "sender@newsletter.com")
    )
    gmail_stub.stub(
        "GET", f"{USER}/labels", json={"labels": [{"id": "Label_1", "name": "Newsletters"}]}
    )
    gmail_stub.stub("POST", f"{USER}/messages/msg123/modify", json={"id": "msg123"})

    assert app_client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH).status_code == 200

    modify = [
        r
        for r in gmail_stub.requests()
        if r["method"] == "POST" and r["url"].endswith("/messages/msg123/modify")
    ]
    assert len(modify) == 1
    assert "addLabelIds" in modify[0]["body"]
    assert "Label_1" in modify[0]["body"]


def test_no_matching_rules_returns_ok_without_modify(
    gmail_stub: WireMock, app_client: TestClient
) -> None:
    gmail_stub.stub(
        "GET",
        f"{USER}/history",
        json={"history": [{"messagesAdded": [{"message": {"id": "msg456"}}]}]},
    )
    gmail_stub.stub("GET", f"{USER}/messages/msg456", json=_message("msg456", "someone@other.com"))

    assert app_client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH).status_code == 200
    assert not [r for r in gmail_stub.requests() if r["url"].endswith("/modify")]


def test_stale_history_id_returns_ok_without_processing(
    gmail_stub: WireMock, app_client: TestClient
) -> None:
    gmail_stub.stub(
        "GET",
        f"{USER}/history",
        status=404,
        json={"error": {"code": 404, "message": "Requested entity was not found."}},
    )

    assert app_client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH).status_code == 200
    assert not [r for r in gmail_stub.requests() if "/messages/" in r["url"]]


def test_invalid_grant_from_token_endpoint_returns_service_unavailable(
    gmail_stub: WireMock,
) -> None:
    gmail_stub.stub(
        "POST",
        "/token",
        status=400,
        json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."},
    )
    tokens = AccessTokenProvider.from_refresh_token(
        "test-client-id", "test-client-secret", "test-refresh-token", f"{gmail_stub.base_url}/token"
    )
    with _client(gmail_stub, tokens) as client:
        assert client.post("/labler", json=push_body(NOTIFICATION), headers=AUTH).status_code == 503


# ----------------------------------------------------------------- health + renewal


def test_health_when_gmail_reachable_returns_ok_with_check_details(
    gmail_stub: WireMock, app_client: TestClient
) -> None:
    gmail_stub.stub(
        "GET", f"{USER}/profile", json={"emailAddress": "user@gmail.com", "messagesTotal": 1}
    )
    response = app_client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "Degraded"
    checks = {c["name"]: c for c in body["checks"]}
    assert checks["gmail"]["status"] == "Healthy"
    assert checks["gmail"]["description"] == "Gmail API reachable and credentials valid."
    assert checks["gmail"]["error"] is None
    assert checks["watch-renewal"]["status"] == "Degraded"


def test_health_when_gmail_unreachable_returns_service_unavailable(app_client: TestClient) -> None:
    assert app_client.get("/health").status_code == 503


def test_liveness_stays_healthy_even_when_gmail_unreachable(app_client: TestClient) -> None:
    response = app_client.get("/health/live")
    assert (response.status_code, response.text) == (200, "Healthy")


def test_background_service_renews_watch_via_gmail_api(gmail_stub: WireMock) -> None:
    gmail_stub.stub("POST", f"{USER}/watch", json={"historyId": 123, "expiration": 9999999999})
    gmail_stub.stub("GET", f"{USER}/profile", json={})
    with _client(gmail_stub, renew=True) as client:
        for _ in range(50):
            if client.get("/health").json()["status"] == "Healthy":
                break
            time.sleep(0.1)
        watch = [r for r in gmail_stub.requests() if r["url"] == f"{USER}/watch"]
        assert len(watch) == 1
        assert "projects/test/topics/gmail" in watch[0]["body"]
        assert client.get("/health").json()["status"] == "Healthy"
