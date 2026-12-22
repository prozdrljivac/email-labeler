import logging
import os
from pathlib import Path

import pytest

from email_labeler.rules import ArchiveAction, LabelAction, RuleBook, RulesError

NEWS = LabelAction(type="label", label="News")
ARCHIVE = ArchiveAction(type="archive")


def rule(sender: str, *actions: str) -> str:
    return f'  - match: {{from: "{sender}"}}\n    actions: [{", ".join(actions)}]\n'


def write(path: Path, *rules: str) -> None:
    path.write_text("rules:\n" + "".join(rules))


LABEL_NEWS = "{type: label, label: News}"
LABEL_WORK = "{type: label, label: Work}"


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "config.yaml"


@pytest.mark.parametrize(
    ("condition", "sender", "matches"),
    [
        ("@news.com", "Daily <a@news.com>", True),
        ("@NEWS.com", "Daily <a@news.COM>", True),
        ("daily", "Daily <a@news.com>", True),
        ("STRASSE", "Straße <a@news.com>", True),
        ("@news.com", "Daily <a@other.com>", False),
        ("@news.com", "", False),
    ],
)
def test_sender_is_matched_as_a_case_insensitive_substring(
    path: Path, condition: str, sender: str, matches: bool
) -> None:
    write(path, rule(condition, LABEL_NEWS))

    assert bool(RuleBook(path).current().actions_for(sender)) is matches


def test_every_matching_rule_contributes_its_actions_in_file_order(path: Path) -> None:
    write(
        path,
        rule("@news.com", LABEL_WORK),
        rule("@other.com", "{type: archive}"),
        rule("daily", LABEL_NEWS, "{type: archive}"),
    )

    actions = RuleBook(path).current().actions_for("Daily <a@news.com>")

    assert list(actions.items()) == [
        (LabelAction(type="label", label="Work"), 0),
        (NEWS, 2),
        (ARCHIVE, 2),
    ]


def test_an_action_requested_by_two_rules_is_returned_once(path: Path) -> None:
    write(path, rule("@news.com", LABEL_NEWS), rule("daily", LABEL_NEWS, "{type: archive}"))

    actions = RuleBook(path).current().actions_for("Daily <a@news.com>")

    assert actions == {NEWS: 0, ARCHIVE: 1}


@pytest.mark.parametrize(
    ("text", "location"),
    [
        ("", "file"),
        ("- a\n", "file"),
        ("rules: []\n", "rules"),
        ("Rules:\n" + rule("x", LABEL_NEWS), "Rules"),
        ("rules:\n" + rule("x", LABEL_NEWS) + "extra: 1\n", "extra"),
        ("rules:\n  - Match: {from: x}\n    actions: [{type: archive}]\n", "rules.0.Match"),
        ("rules:\n  - match: {From: x}\n    actions: [{type: archive}]\n", "rules.0.match.From"),
        ("rules:\n  - match: {subject: x}\n    actions: [{type: archive}]\n", "match.subject"),
        ("rules:\n  - match: {}\n    actions: [{type: archive}]\n", "rules.0.match.from"),
        ("rules:\n  - actions: [{type: archive}]\n", "rules.0.match"),
        ('rules:\n  - match: {from: " "}\n    actions: [{type: archive}]\n', "rules.0.match.from"),
        ("rules:\n  - match: {from: x}\n", "rules.0.actions"),
        ("rules:\n" + rule("x"), "rules.0.actions"),
        ("rules:\n" + rule("x", "{type: label}"), "rules.0.actions.0.label.label"),
        ("rules:\n" + rule("x", "{type: label, label: ' '}"), "rules.0.actions.0.label.label"),
        ("rules:\n" + rule("x", "{type: archive, label: A}"), "rules.0.actions.0.archive.label"),
        ("rules:\n" + rule("x", "{type: delete}"), "rules.0.actions.0"),
        ("rules:\n  - match: {from: x, from: y}\n    actions: [{type: archive}]\n", "repeated key"),
        ("rules:\n" + rule("x", LABEL_NEWS) + "rules:\n" + rule("y", LABEL_NEWS), "repeated key"),
        ("rules: [\n", "line 2"),
    ],
)
def test_an_unusable_file_is_rejected_with_the_location(
    path: Path, text: str, location: str
) -> None:
    path.write_text(text)

    with pytest.raises(RulesError) as caught:
        RuleBook(path)

    assert location in str(caught.value)


def test_a_missing_file_is_rejected(path: Path) -> None:
    with pytest.raises(RulesError, match="cannot read"):
        RuleBook(path)


def test_a_file_that_is_not_text_is_rejected(path: Path) -> None:
    path.write_bytes(b"\xff\xfe\x00")

    with pytest.raises(RulesError, match="not UTF-8"):
        RuleBook(path)


@pytest.mark.parametrize(
    "text",
    [
        "rules:\n  - Match: {from: friend@example.com}\n    actions: [{type: archive}]\n",
        'rules:\n  - match: {from: "friend@example.com}\n',
    ],
)
def test_errors_do_not_reveal_addresses(path: Path, text: str) -> None:
    path.write_text(text)

    with pytest.raises(RulesError) as caught:
        RuleBook(path)

    assert "friend" not in str(caught.value)


def test_an_edited_file_applies_to_the_next_read(path: Path) -> None:
    write(path, rule("@news.com", LABEL_NEWS))
    book = RuleBook(path)

    write(path, rule("@news.com", "{type: archive}"))

    assert book.current().actions_for("a@news.com") == {ARCHIVE: 0}


def test_a_file_replaced_through_a_symlink_applies(tmp_path: Path, path: Path) -> None:
    """Kubernetes updates a mounted ConfigMap by switching a symlink."""
    old, new = tmp_path / "old.yaml", tmp_path / "new.yaml"
    write(old, rule("@news.com", LABEL_NEWS))
    write(new, rule("@news.com", LABEL_WORK))
    os.utime(new, ns=(old.stat().st_atime_ns, old.stat().st_mtime_ns))
    path.symlink_to(old)
    book = RuleBook(path)

    path.unlink()
    path.symlink_to(new)

    assert book.current().actions_for("a@news.com") == {LabelAction(type="label", label="Work"): 0}


@pytest.mark.parametrize("break_file", [lambda p: p.write_text("Rules: []"), Path.unlink])
def test_a_broken_edit_keeps_the_last_good_rules_and_logs_once(
    path: Path, caplog: pytest.LogCaptureFixture, break_file: object
) -> None:
    write(path, rule("@news.com", LABEL_NEWS))
    book = RuleBook(path)
    assert callable(break_file)
    break_file(path)

    for _ in range(2):
        assert book.current().actions_for("a@news.com") == {NEWS: 0}

    assert [record.levelno for record in caplog.records] == [logging.ERROR]


def test_a_repaired_file_applies_after_a_broken_edit(path: Path) -> None:
    write(path, rule("@news.com", LABEL_NEWS))
    book = RuleBook(path)
    path.write_text("Rules: []")
    book.current()

    write(path, rule("@news.com", "{type: archive}"))

    assert book.current().actions_for("a@news.com") == {ARCHIVE: 0}
