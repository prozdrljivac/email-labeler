import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

import httpx2

PAGE_SIZE = 2
CHANGES = {
    "messageAdded": "messagesAdded",
    "labelAdded": "labelsAdded",
    "labelRemoved": "labelsRemoved",
}


@dataclass
class Failure:
    path: str
    outcome: int | Exception


@dataclass
class FakeGmail:
    """An in-memory mailbox that answers the Gmail and token endpoints the app calls."""

    credentials: dict[str, str] = field(
        default_factory=lambda: {
            "grant_type": "refresh_token",
            "client_id": "client-id",
            "client_secret": "client-secret",
            "refresh_token": "refresh-token",
        }
    )
    history_id: int = 100
    oldest_history_id: int = 1
    messages: dict[str, dict[str, Any]] = field(default_factory=dict)
    history: list[tuple[int, str, str]] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=lambda: {"INBOX": "INBOX", "UNREAD": "UNREAD"})
    hidden_labels: set[str] = field(default_factory=set)
    failures: list[Failure] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    watches: list[dict[str, object]] = field(default_factory=list)
    watch_expires_at: datetime = field(default_factory=lambda: datetime.now(UTC) + timedelta(7))
    access_token: str = ""
    tokens_issued: int = 0
    labels_created: int = 0

    def receive(self, message_id: str, sender: str | None, *, days_old: int = 0) -> None:
        headers = {"Subject": "Secret plans", "To": "owner@example.com"}
        if sender is not None:
            headers["FROM"] = sender
        self.messages[message_id] = {
            "headers": headers,
            "labels": {"INBOX", "UNREAD"},
            "days_old": days_old,
        }
        self._record("messagesAdded", message_id)

    def _record(self, change: str, message_id: str) -> None:
        self.history_id += 1
        self.history.append((self.history_id, change, message_id))

    def labels_of(self, message_id: str) -> set[str]:
        names = {label_id: name for name, label_id in self.labels.items()}
        return {names[label_id] for label_id in self.messages[message_id]["labels"]}

    def fail(self, path: str, *outcomes: int | Exception) -> None:
        self.failures.extend(Failure(path, outcome) for outcome in outcomes)

    def count(self, call: str) -> int:
        return Counter(self.calls)[call]

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path.removeprefix("/gmail/v1/users/me")
        self.calls.append(f"{request.method} {path}")
        for failure in self.failures:
            if path.endswith(failure.path):
                self.failures.remove(failure)
                if isinstance(failure.outcome, Exception):
                    raise failure.outcome
                return httpx2.Response(failure.outcome, json={"error": "friend@example.com"})

        if path == "/token":
            return self._token(parse_qs(request.content.decode()))
        if request.headers.get("Authorization") != f"Bearer {self.access_token}":
            return httpx2.Response(401)

        body = json.loads(request.content) if request.content else {}
        params = dict(request.url.params)
        match request.method, path.strip("/").split("/"):
            case "GET", ["profile"]:
                return _ok(emailAddress="owner@example.com", historyId=str(self.history_id))
            case "POST", ["watch"]:
                self.watches.append(body)
                return _ok(
                    historyId=str(self.history_id),
                    expiration=str(int(self.watch_expires_at.timestamp() * 1000)),
                )
            case "GET", ["history"]:
                return self._history(params)
            case "GET", ["messages"]:
                if "pageToken" not in params:
                    self.queries.append(params["q"])
                return _page("messages", self._search(params["q"]), params)
            case "GET", ["messages", message_id] if message_id in self.messages:
                return self._message(message_id, request.url.params)
            case "POST", ["messages", message_id, "modify"] if message_id in self.messages:
                return self._modify(message_id, body)
            case "GET", ["labels"]:
                visible = {n: i for n, i in self.labels.items() if n not in self.hidden_labels}
                return _ok(labels=[{"id": i, "name": n} for n, i in visible.items()])
            case "POST", ["labels"]:
                return self._create_label(body["name"])
        return httpx2.Response(404)

    def _token(self, form: dict[str, list[str]]) -> httpx2.Response:
        if form != {name: [value] for name, value in self.credentials.items()}:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        self.tokens_issued += 1
        self.access_token = f"access-{self.tokens_issued}"
        return _ok(access_token=self.access_token, expires_in=3599)

    def _search(self, query: str) -> list[dict[str, str]]:
        match = re.fullmatch(r"in:inbox newer_than:(\d+)d", query)
        assert match, f"the fake does not support the query {query!r}"
        return [
            {"id": message_id}
            for message_id, message in reversed(self.messages.items())
            if "INBOX" in message["labels"] and message["days_old"] < int(match[1])
        ]

    def _message(self, message_id: str, params: httpx2.QueryParams) -> httpx2.Response:
        assert params["format"] == "metadata"
        wanted = {name.lower() for name in params.get_list("metadataHeaders")}
        headers = [
            {"name": name, "value": value}
            for name, value in self.messages[message_id]["headers"].items()
            if name.lower() in wanted
        ]
        return _ok(id=message_id, payload={"headers": headers} if headers else {})

    def _history(self, params: dict[str, str]) -> httpx2.Response:
        start = int(params["startHistoryId"])
        if start < self.oldest_history_id:
            return httpx2.Response(404)
        records = [
            {"id": str(position), change: [{"message": {"id": message_id}}]}
            for position, change, message_id in self.history
            if position > start and change == CHANGES[params["historyTypes"]]
        ]
        return _page("history", records, params, historyId=str(self.history_id))

    def _modify(self, message_id: str, body: dict[str, list[str]]) -> httpx2.Response:
        if not set(body["addLabelIds"]) <= set(self.labels.values()):
            return httpx2.Response(400, json={"error": "invalid label"})
        labels = self.messages[message_id]["labels"]
        if added := set(body["addLabelIds"]) - labels:
            labels |= added
            self._record("labelsAdded", message_id)
        if removed := set(body["removeLabelIds"]) & labels:
            labels -= removed
            self._record("labelsRemoved", message_id)
        return _ok(id=message_id)

    def _create_label(self, name: str) -> httpx2.Response:
        if name.casefold() in {existing.casefold() for existing in self.labels}:
            self.hidden_labels.clear()
            return httpx2.Response(409)
        self.labels_created += 1
        self.labels[name] = f"Created_{self.labels_created}"
        return _ok(id=self.labels[name], name=name)


def _ok(**body: object) -> httpx2.Response:
    return httpx2.Response(200, json=body)


def _page(
    key: str, items: Sequence[object], params: dict[str, str], **extra: object
) -> httpx2.Response:
    start = int(params.get("pageToken", 0))
    end = start + PAGE_SIZE
    # Gmail leaves out empty lists and the token of a page that does not exist.
    found = {key: items[start:end]} if items[start:end] else {}
    following = {"nextPageToken": str(end)} if end < len(items) else {}
    return _ok(**found, **following, **extra)
