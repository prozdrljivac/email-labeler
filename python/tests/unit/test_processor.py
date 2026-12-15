import logging
from collections.abc import Sequence

import pytest

from email_labeler.actions import default_actions
from email_labeler.actions.label import LabelAction
from email_labeler.config import RulesConfig, StaticRulesProvider
from email_labeler.domain import Rule
from email_labeler.engine.processor import EmailProcessor
from email_labeler.ports import EmailAction
from tests.fakes import FakeRepository, archive, label, make_email, rule


def _processor(
    repo: FakeRepository, *rules: Rule, actions: Sequence[EmailAction] | None = None
) -> EmailProcessor:
    handlers = list(actions) if actions is not None else default_actions()
    return EmailProcessor(repo, StaticRulesProvider(RulesConfig(rules=list(rules))), handlers)


async def test_matches_two_rules_both_handlers_called() -> None:
    repo = FakeRepository(emails={"msg1": make_email("alerts@newsletter.com")})
    await _processor(
        repo, rule("@newsletter.com", label("Newsletters")), rule("alerts@", archive())
    ).process("msg1")
    assert repo.mutations() == [
        ("ensure_label_exists", "Newsletters"),
        ("apply_label", "msg1", "Newsletters"),
        ("archive", "msg1"),
    ]


async def test_email_no_longer_exists_no_actions() -> None:
    repo = FakeRepository()
    await _processor(repo, rule("@newsletter.com", label("N"))).process("msg1")
    assert repo.mutations() == []


async def test_no_rules_match_logs_information(caplog: pytest.LogCaptureFixture) -> None:
    repo = FakeRepository(emails={"msg1": make_email("user@other.com")})
    with caplog.at_level(logging.INFO):
        await _processor(repo, rule("@newsletter.com", label("N"))).process("msg1")
    assert repo.mutations() == []
    assert "No rules matched" in caplog.text


async def test_unknown_action_type_logs_warning_and_continues(
    caplog: pytest.LogCaptureFixture,
) -> None:
    repo = FakeRepository(emails={"msg1": make_email()})
    processor = _processor(
        repo, rule("@newsletter.com", archive(), label("Newsletters")), actions=[LabelAction()]
    )
    await processor.process("msg1")
    assert "No handler for action type Archive" in caplog.text
    assert ("apply_label", "msg1", "Newsletters") in repo.mutations()


async def test_action_failure_logs_error_and_continues(caplog: pytest.LogCaptureFixture) -> None:
    repo = FakeRepository(
        emails={"msg1": make_email()}, fail_on={"apply_label": RuntimeError("Label failed")}
    )
    await _processor(repo, rule("@newsletter.com", label("Newsletters"), archive())).process("msg1")
    assert ("archive", "msg1") in repo.mutations()
    assert "Action Label failed for email msg1" in caplog.text
