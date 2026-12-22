import asyncio
import traceback
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx2
import pytest

from email_labeler.gmail import (
    CredentialsRejectedError,
    GmailClient,
    GmailError,
    NotFoundError,
    RejectedError,
    UnavailableError,
)
from tests.fake_gmail import FakeGmail

pytestmark = pytest.mark.anyio


@pytest.fixture
def gmail() -> FakeGmail:
    return FakeGmail()


@pytest.fixture
async def client(gmail: FakeGmail) -> AsyncIterator[GmailClient]:
    async def answer(request: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(0)  # Let concurrent calls overlap, as on a real network.
        return gmail(request)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as http:
        yield GmailClient(
            http,
            client_id="client-id",
            client_secret="client-secret",
            refresh_token="refresh-token",
            retry_delay=0,
        )


async def test_profile(client: GmailClient) -> None:
    profile = await client.profile()

    assert (profile.email, profile.history_id) == ("owner@example.com", 100)


async def test_watch_covers_the_inbox_only(client: GmailClient, gmail: FakeGmail) -> None:
    gmail.watch_expires_at = datetime(2026, 12, 29, 9, 30, tzinfo=UTC)

    watch = await client.watch("projects/demo/topics/gmail")

    assert watch.history_id == 100
    assert watch.expires_at == gmail.watch_expires_at
    assert gmail.watches == [
        {
            "topicName": "projects/demo/topics/gmail",
            "labelIds": ["INBOX"],
            "labelFilterBehavior": "include",
        }
    ]


async def test_new_mail_reads_every_page_once_per_message(
    client: GmailClient, gmail: FakeGmail
) -> None:
    for number in range(5):
        gmail.receive(f"m{number}", "a@news.com")
    gmail.history.append((106, "messagesAdded", "m0"))

    mail = await client.new_mail(since=101)

    assert mail.message_ids == ["m1", "m2", "m3", "m4", "m0"]
    assert mail.history_id == 105


async def test_mail_arriving_between_pages_is_not_skipped_next_time(
    client: GmailClient, gmail: FakeGmail, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(3):
        gmail.receive(f"m{number}", "a@news.com")
    answer = gmail._history

    def answer_then_receive(params: dict[str, str]) -> httpx2.Response:
        response = answer(params)
        gmail.history_id += 1
        return response

    monkeypatch.setattr(gmail, "_history", answer_then_receive)

    assert (await client.new_mail(since=100)).history_id == 103


async def test_new_mail_when_nothing_arrived(client: GmailClient) -> None:
    mail = await client.new_mail(since=100)

    assert mail.message_ids == []
    assert mail.history_id == 100


async def test_an_expired_history_position_is_not_found(
    client: GmailClient, gmail: FakeGmail
) -> None:
    gmail.oldest_history_id = 50

    with pytest.raises(NotFoundError):
        await client.new_mail(since=49)


async def test_search_reads_every_page(client: GmailClient, gmail: FakeGmail) -> None:
    for number in range(5):
        gmail.receive(f"m{number}", "a@news.com")

    assert await client.search("in:inbox newer_than:7d") == ["m4", "m3", "m2", "m1", "m0"]


async def test_search_asks_for_the_largest_page_gmail_allows(gmail: FakeGmail) -> None:
    sizes = []

    def record(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/messages"):
            sizes.append(request.url.params["maxResults"])
        return gmail(request)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(record)) as http:
        client = GmailClient(
            http,
            client_id="client-id",
            client_secret="client-secret",
            refresh_token="refresh-token",
        )
        await client.search("in:inbox newer_than:7d")

    assert sizes == ["500"]


async def test_search_without_results(client: GmailClient) -> None:
    assert await client.search("in:inbox newer_than:7d") == []


@pytest.mark.parametrize(
    ("header", "sender"), [("Daily <a@news.com>", "Daily <a@news.com>"), (None, "")]
)
async def test_sender(
    client: GmailClient, gmail: FakeGmail, header: str | None, sender: str
) -> None:
    gmail.receive("m1", header)

    assert await client.sender("m1") == sender


async def test_a_sender_header_without_a_value_is_empty(
    client: GmailClient, gmail: FakeGmail, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = httpx2.Response(200, json={"payload": {"headers": [{"name": "From"}]}})
    monkeypatch.setattr(gmail, "_message", lambda *_: response)
    gmail.receive("m1", "")

    assert await client.sender("m1") == ""


async def test_sender_of_a_deleted_message_is_not_found(client: GmailClient) -> None:
    with pytest.raises(NotFoundError):
        await client.sender("gone")


async def test_organize_creates_a_missing_label_and_archives(
    client: GmailClient, gmail: FakeGmail
) -> None:
    gmail.receive("m1", "a@news.com")

    await client.organize("m1", labels=["News"], archive=True)

    assert gmail.labels_of("m1") == {"UNREAD", "News"}
    assert gmail.count("POST /messages/m1/modify") == 1


async def test_organize_without_archiving_keeps_the_message_in_the_inbox(
    client: GmailClient, gmail: FakeGmail
) -> None:
    gmail.receive("m1", "a@news.com")

    await client.organize("m1", labels=["News", "Work"], archive=False)

    assert gmail.labels_of("m1") == {"INBOX", "UNREAD", "News", "Work"}


async def test_an_existing_label_is_found_in_any_case_and_remembered(
    client: GmailClient, gmail: FakeGmail
) -> None:
    gmail.labels["news"] = "Label_1"
    gmail.receive("m1", "a@news.com")

    for _ in range(2):
        await client.organize("m1", labels=["News"], archive=False)

    assert gmail.labels_of("m1") == {"INBOX", "UNREAD", "news"}
    assert gmail.count("GET /labels") == 1
    assert gmail.count("POST /labels") == 0


async def test_a_label_created_elsewhere_in_the_meantime_is_used(
    client: GmailClient, gmail: FakeGmail
) -> None:
    gmail.labels["News"] = "Label_1"
    gmail.hidden_labels.add("News")
    gmail.receive("m1", "a@news.com")

    await client.organize("m1", labels=["News"], archive=False)

    assert gmail.labels_of("m1") == {"INBOX", "UNREAD", "News"}


async def test_a_label_gmail_neither_lists_nor_creates_is_rejected(
    client: GmailClient, gmail: FakeGmail
) -> None:
    gmail.receive("m1", "a@news.com")
    gmail.labels["News"] = "Label_1"

    class NeverListed(set[str]):
        def clear(self) -> None: ...

    gmail.hidden_labels = NeverListed({"News"})

    with pytest.raises(RejectedError):
        await client.organize("m1", labels=["News"], archive=False)


@pytest.mark.parametrize("labels", [["News"], ["News", "Work"], ["Work", "News"]])
async def test_a_label_deleted_in_gmail_is_created_again(
    client: GmailClient, gmail: FakeGmail, labels: list[str]
) -> None:
    gmail.receive("m1", "a@news.com")
    gmail.receive("m2", "a@news.com")
    await client.organize("m1", labels=["News"], archive=False)
    del gmail.labels["News"]

    await client.organize("m2", labels=labels, archive=False)

    assert gmail.labels_of("m2") == {"INBOX", "UNREAD", *labels}


async def test_a_conflict_while_organizing_can_be_tried_again_later(
    client: GmailClient, gmail: FakeGmail
) -> None:
    gmail.receive("m1", "a@news.com")
    gmail.fail("/modify", 409)

    with pytest.raises(UnavailableError):
        await client.organize("m1", labels=[], archive=True)


@pytest.mark.parametrize("labels", [["News"], []])
async def test_organizing_a_deleted_message_is_not_found(
    client: GmailClient, labels: list[str]
) -> None:
    with pytest.raises(NotFoundError):
        await client.organize("gone", labels=labels, archive=True)


@pytest.mark.parametrize("outcome", [403, 429, 500, 503, httpx2.ReadTimeout("slow")])
async def test_a_passing_failure_is_retried(
    client: GmailClient, gmail: FakeGmail, outcome: int | Exception
) -> None:
    gmail.fail("/profile", outcome, outcome)

    await client.profile()

    assert gmail.count("GET /profile") == 3


@pytest.mark.parametrize("outcome", [403, 429, 503, httpx2.ConnectError("down")])
async def test_a_lasting_failure_is_unavailable_after_three_attempts(
    client: GmailClient, gmail: FakeGmail, outcome: int | Exception
) -> None:
    gmail.fail("/profile", *[outcome] * 4)

    with pytest.raises(UnavailableError):
        await client.profile()

    assert gmail.count("GET /profile") == 3


async def test_retries_wait_longer_each_time(
    client: GmailClient, gmail: FakeGmail, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        if seconds:
            waits.append(seconds)

    monkeypatch.setattr("email_labeler.gmail.asyncio.sleep", sleep)
    monkeypatch.setattr("email_labeler.gmail.random.uniform", lambda low, high: high)
    client._retry_delay = 1
    gmail.fail("/profile", 503, 503)

    await client.profile()

    assert waits == [1.5, 3]


async def test_a_refused_request_is_not_retried(client: GmailClient, gmail: FakeGmail) -> None:
    gmail.fail("/profile", 400)

    with pytest.raises(RejectedError):
        await client.profile()

    assert gmail.count("GET /profile") == 1


async def test_an_expired_access_token_is_replaced(client: GmailClient, gmail: FakeGmail) -> None:
    await client.profile()
    gmail.access_token = "rotated"

    await client.profile()

    assert gmail.tokens_issued == 2


async def test_concurrent_calls_share_one_refresh(client: GmailClient, gmail: FakeGmail) -> None:
    await asyncio.gather(*(client.profile() for _ in range(5)))

    assert gmail.tokens_issued == 1


async def test_concurrent_calls_with_an_expired_token_share_one_refresh(
    client: GmailClient, gmail: FakeGmail
) -> None:
    await client.profile()
    gmail.access_token = "rotated"

    await asyncio.gather(*(client.profile() for _ in range(5)))

    assert gmail.tokens_issued == 2


async def test_a_revoked_refresh_token_is_rejected(client: GmailClient, gmail: FakeGmail) -> None:
    gmail.credentials["refresh_token"] = "another"

    with pytest.raises(CredentialsRejectedError):
        await client.profile()


async def test_an_unavailable_token_endpoint_is_not_a_rejection(
    client: GmailClient, gmail: FakeGmail
) -> None:
    gmail.fail("/token", 503, 503, 503)

    with pytest.raises(UnavailableError):
        await client.profile()


async def test_a_refused_new_access_token_is_rejected(
    client: GmailClient, gmail: FakeGmail
) -> None:
    gmail.fail("/profile", 401, 401)

    with pytest.raises(CredentialsRejectedError):
        await client.profile()


async def test_an_unexpected_response_is_unavailable(client: GmailClient, gmail: FakeGmail) -> None:
    gmail.fail("/profile", 200)

    with pytest.raises(UnavailableError, match="unexpected response"):
        await client.profile()


@pytest.mark.parametrize("path", ["/profile", "/token"])
@pytest.mark.parametrize("outcome", [200, 400, 401, 404, 409, 503, httpx2.ReadError("friend")])
@pytest.mark.parametrize("signed_in", [True, False])
async def test_errors_do_not_reveal_secrets_or_response_content(
    client: GmailClient, gmail: FakeGmail, path: str, outcome: int | Exception, signed_in: bool
) -> None:
    if signed_in:
        await client.profile()
        if path == "/token":
            gmail.access_token = "rotated"
    gmail.fail(path, outcome, outcome, outcome)

    with pytest.raises(GmailError) as caught:
        await client.profile()

    # Follows chained exceptions, as logs and Sentry do. Source lines are left out.
    text = "".join(
        line for line in traceback.format_exception(caught.value) if not line.startswith("  File")
    )
    # Sentry also attaches the local variables of every frame.
    text += "".join(
        repr(frame.f_locals)
        for frame, _ in traceback.walk_tb(caught.tb)
        if frame.f_globals["__name__"] == "email_labeler.gmail"
    )
    for secret in ("friend", "client-secret", "refresh-token", "access-1"):
        assert secret not in text
