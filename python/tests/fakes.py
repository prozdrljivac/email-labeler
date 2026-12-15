"""Hand-written test doubles shared by unit tests (replace NSubstitute/Moq)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from email_labeler.domain import ActionConfig, ActionType, Email, MatchCondition, Rule


@dataclass
class FakeRepository:
    emails: dict[str, Email] = field(default_factory=dict)
    new_message_ids: list[str] = field(default_factory=list)
    calls: list[tuple[str, ...]] = field(default_factory=list)
    fail_on: dict[str, Exception] = field(default_factory=dict)

    def _record(self, name: str, *args: str) -> None:
        self.calls.append((name, *args))
        if name in self.fail_on:
            raise self.fail_on[name]

    async def get_email(self, message_id: str) -> Email | None:
        self._record("get_email", message_id)
        return self.emails.get(message_id)

    async def apply_label(self, message_id: str, label_name: str) -> None:
        self._record("apply_label", message_id, label_name)

    async def archive(self, message_id: str) -> None:
        self._record("archive", message_id)

    async def ensure_label_exists(self, label_name: str) -> None:
        self._record("ensure_label_exists", label_name)

    async def renew_watch(self) -> None:
        self._record("renew_watch")

    async def get_new_message_ids(self, history_id: int) -> Sequence[str]:
        self._record("get_new_message_ids", str(history_id))
        return list(self.new_message_ids)

    async def check_connectivity(self) -> None:
        self._record("check_connectivity")

    def mutations(self) -> list[tuple[str, ...]]:
        return [c for c in self.calls if c[0] in {"apply_label", "archive", "ensure_label_exists"}]


def make_email(from_: str = "sender@newsletter.com", id_: str = "msg1") -> Email:
    return Email(id_, from_, "Test Subject", ("INBOX",))


def label(name: str) -> ActionConfig:
    return ActionConfig(type=ActionType.LABEL, label=name)


def archive() -> ActionConfig:
    return ActionConfig(type=ActionType.ARCHIVE)


def rule(from_: str | None, *actions: ActionConfig) -> Rule:
    return Rule(match=MatchCondition(**{"from": from_}), actions=actions)
