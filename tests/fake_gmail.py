import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import httpx2

PAGE_SIZE = 2


@dataclass
class Failure:
    path: str
    outcome: int | Exception


@dataclass
class FakeGmail:
    """An in-memory mailbox that answers the Gmail and token endpoints the app calls."""

    refresh_token: str = "refresh-token"
    history_id: int = 100
    oldest_history_id: int = 1
    messages: dict[str, dict[str, object]] = field(default_factory=dict)
    history: list[tuple[int, str]] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=lambda: {"INBOX": "INBOX"})
    hidden_labels: set[str] = field(default_factory=set)
    failures: list[Failure] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    watches: list[dict[str, object]] = field(default_factory=list)
    access_token: str = ""
    tokens_issued: int = 0

    def receive(self, message_id: str, sender: str | None) -> None:
        self.history_id += 1
        self.messages[message_id] = {"from": sender, "labels": {"INBOX"}}
        self.history.append((self.history_id, message_id))

    def labels_of(self, message_id: str) -> set[str]:
        names = {label_id: name for name, label_id in self.labels.items()}
        labels = self.messages[message_id]["labels"]
        assert isinstance(labels, set)
        return {names[label_id] for label_id in labels}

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
                return _ok(historyId=str(self.history_id), expiration="1798000000000")
            case "GET", ["history"]:
                return self._history(params)
            case "GET", ["messages"]:
                self.queries.append(params["q"])
                inbox = [{"id": i} for i, m in self.messages.items() if "INBOX" in str(m["labels"])]
                return _page("messages", inbox, params)
            case "GET", ["messages", message_id] if message_id in self.messages:
                sender = self.messages[message_id]["from"]
                headers = [] if sender is None else [{"name": "FROM", "value": sender}]
                return _ok(id=message_id, payload={"headers": headers} if headers else {})
            case "POST", ["messages", message_id, "modify"] if message_id in self.messages:
                return self._modify(message_id, body)
            case "GET", ["labels"]:
                visible = {n: i for n, i in self.labels.items() if n not in self.hidden_labels}
                return _ok(labels=[{"id": i, "name": n} for n, i in visible.items()])
            case "POST", ["labels"]:
                return self._create_label(body["name"])
        return httpx2.Response(404)

    def _token(self, form: dict[str, list[str]]) -> httpx2.Response:
        if form["grant_type"] != ["refresh_token"] or form["refresh_token"] != [self.refresh_token]:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        self.tokens_issued += 1
        self.access_token = f"access-{self.tokens_issued}"
        return _ok(access_token=self.access_token, expires_in=3599)

    def _history(self, params: dict[str, str]) -> httpx2.Response:
        start = int(params["startHistoryId"])
        if start < self.oldest_history_id:
            return httpx2.Response(404)
        records = [
            {"id": str(position), "messagesAdded": [{"message": {"id": message_id}}]}
            for position, message_id in self.history
            if position > start
        ]
        return _page("history", records, params, historyId=str(self.history_id))

    def _modify(self, message_id: str, body: dict[str, list[str]]) -> httpx2.Response:
        if not set(body["addLabelIds"]) <= set(self.labels.values()):
            return httpx2.Response(400, json={"error": "invalid label"})
        labels = self.messages[message_id]["labels"]
        assert isinstance(labels, set)
        labels.update(body["addLabelIds"])
        labels.difference_update(body["removeLabelIds"])
        return _ok(id=message_id)

    def _create_label(self, name: str) -> httpx2.Response:
        if name.casefold() in {existing.casefold() for existing in self.labels}:
            self.hidden_labels.clear()
            return httpx2.Response(409)
        self.labels[name] = f"Label_{len(self.labels)}"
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
