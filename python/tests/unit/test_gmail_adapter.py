import json
from types import SimpleNamespace

import httpx
import pytest
import respx

from email_labeler.adapters.gmail import AccessTokenProvider, GmailApiError, GmailRepository
from email_labeler.ports import EmailAuthenticationError

BASE = "https://gmail.test"
USER = f"{BASE}/gmail/v1/users/me"


@pytest.fixture
async def gmail() -> GmailRepository:
    return GmailRepository(
        httpx.AsyncClient(), AccessTokenProvider.anonymous(), "me", "projects/t/topics/g", BASE
    )


@respx.mock
async def test_get_email_returns_headers_and_labels(gmail: GmailRepository) -> None:
    respx.get(f"{USER}/messages/msg1").respond(
        json={
            "id": "msg1",
            "labelIds": ["INBOX", "UNREAD"],
            "payload": {
                "headers": [
                    {"name": "from", "value": "a@b.com"},
                    {"name": "Subject", "value": "Hi"},
                ]
            },
        }
    )
    email = await gmail.get_email("msg1")
    assert email is not None
    assert (email.id, email.from_, email.subject, email.label_ids) == (
        "msg1",
        "a@b.com",
        "Hi",
        ("INBOX", "UNREAD"),
    )


@respx.mock
async def test_get_email_missing_headers_default_to_empty(gmail: GmailRepository) -> None:
    respx.get(f"{USER}/messages/msg1").respond(json={"id": "msg1"})
    email = await gmail.get_email("msg1")
    assert email is not None
    assert (email.from_, email.subject, email.label_ids) == ("", "", ())


@respx.mock
async def test_get_email_returns_none_when_gone(gmail: GmailRepository) -> None:
    respx.get(f"{USER}/messages/msg1").respond(404, json={"error": {"code": 404}})
    assert await gmail.get_email("msg1") is None


@respx.mock
async def test_get_email_other_errors_raise(gmail: GmailRepository) -> None:
    respx.get(f"{USER}/messages/msg1").respond(500)
    with pytest.raises(GmailApiError):
        await gmail.get_email("msg1")


@respx.mock
async def test_existing_label_applied_without_creating_and_cached(gmail: GmailRepository) -> None:
    labels = respx.get(f"{USER}/labels").respond(
        json={"labels": [{"id": "Label_1", "name": "newsletters"}]}
    )
    create = respx.post(f"{USER}/labels")
    modify = respx.post(f"{USER}/messages/msg1/modify").respond(json={})
    await gmail.ensure_label_exists("Newsletters")
    await gmail.apply_label("msg1", "Newsletters")
    await gmail.ensure_label_exists("Newsletters")
    assert labels.call_count == 1
    assert not create.called
    assert modify.calls.last.request.content == b'{"addLabelIds":["Label_1"]}'


@respx.mock
async def test_missing_label_is_created_and_applied(gmail: GmailRepository) -> None:
    respx.get(f"{USER}/labels").respond(json={"labels": []})
    create = respx.post(f"{USER}/labels").respond(json={"id": "Label_9", "name": "New"})
    modify = respx.post(f"{USER}/messages/msg1/modify").respond(json={})
    await gmail.apply_label("msg1", "New")
    assert create.calls.last.request.content == b'{"name":"New"}'
    assert modify.calls.last.request.content == b'{"addLabelIds":["Label_9"]}'


@respx.mock
async def test_archive_removes_inbox(gmail: GmailRepository) -> None:
    modify = respx.post(f"{USER}/messages/msg1/modify").respond(json={})
    await gmail.archive("msg1")
    assert modify.calls.last.request.content == b'{"removeLabelIds":["INBOX"]}'


@respx.mock
async def test_history_paginates_dedups_and_uses_watch_baseline(gmail: GmailRepository) -> None:
    respx.post(f"{USER}/watch").respond(json={"historyId": "100", "expiration": "1"})
    history = respx.get(f"{USER}/history")
    history.side_effect = [
        httpx.Response(
            200,
            json={
                "history": [
                    {"messagesAdded": [{"message": {"id": "a"}}, {"message": {"id": "b"}}]}
                ],
                "nextPageToken": "p2",
            },
        ),
        httpx.Response(
            200, json={"history": [{"messagesAdded": [{"message": {"id": "a"}}]}, {"id": "x"}]}
        ),
        httpx.Response(200, json={}),
    ]
    await gmail.renew_watch()
    assert await gmail.get_new_message_ids(150) == ["a", "b"]
    first, second = history.calls[0].request.url.params, history.calls[1].request.url.params
    assert first["startHistoryId"] == "100"
    assert first["historyTypes"] == "messageAdded"
    assert second["pageToken"] == "p2"

    # The cursor advanced to the notification; a later watch must not rewind it.
    await gmail.renew_watch()
    await gmail.get_new_message_ids(160)
    assert history.calls[2].request.url.params["startHistoryId"] == "150"


@respx.mock
async def test_history_cold_start_uses_notification_id(gmail: GmailRepository) -> None:
    history = respx.get(f"{USER}/history").respond(json={})
    assert await gmail.get_new_message_ids(42) == []
    assert history.calls.last.request.url.params["startHistoryId"] == "42"


@respx.mock
async def test_stale_history_resets_cursor_and_returns_empty(gmail: GmailRepository) -> None:
    history = respx.get(f"{USER}/history")
    history.side_effect = [httpx.Response(404), httpx.Response(200, json={})]
    assert await gmail.get_new_message_ids(500) == []
    await gmail.get_new_message_ids(600)
    assert history.calls[1].request.url.params["startHistoryId"] == "500"


@respx.mock
async def test_cursor_never_moves_backwards(gmail: GmailRepository) -> None:
    history = respx.get(f"{USER}/history").respond(json={})
    await gmail.get_new_message_ids(500)
    await gmail.get_new_message_ids(400)
    await gmail.get_new_message_ids(450)
    assert history.calls[2].request.url.params["startHistoryId"] == "500"


@respx.mock
async def test_check_connectivity_calls_profile(gmail: GmailRepository) -> None:
    profile = respx.get(f"{USER}/profile").respond(json={"emailAddress": "me"})
    await gmail.check_connectivity()
    assert profile.called


class FakeTokenTransport:
    """Minimal google.auth.transport.Request returning a canned token response."""

    def __init__(self, status: int, body: dict[str, object]) -> None:
        self.status, self.body = status, body
        self.urls: list[str] = []

    def __call__(self, url: str, method: str = "GET", **_: object) -> object:
        self.urls.append(url)
        return SimpleNamespace(status=self.status, headers={}, data=json.dumps(self.body).encode())


def _tokens(transport: FakeTokenTransport) -> AccessTokenProvider:
    return AccessTokenProvider.from_refresh_token(
        "id",
        "secret",
        "refresh",
        "https://token.test/token",
        transport,  # type: ignore[arg-type]
    )


async def test_refresh_token_rejection_maps_to_authentication_error() -> None:
    tokens = _tokens(FakeTokenTransport(400, {"error": "invalid_grant"}))
    with pytest.raises(EmailAuthenticationError):
        await tokens.headers()


@respx.mock
async def test_access_token_is_sent_as_bearer_and_reused() -> None:
    transport = FakeTokenTransport(200, {"access_token": "at-1", "expires_in": 3600})
    profile = respx.get(f"{USER}/profile").respond(json={})
    repo = GmailRepository(httpx.AsyncClient(), _tokens(transport), "me", "t", BASE)
    await repo.check_connectivity()
    await repo.check_connectivity()
    assert profile.calls.last.request.headers["Authorization"] == "Bearer at-1"
    assert transport.urls == ["https://token.test/token"]
