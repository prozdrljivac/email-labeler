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


@pytest.mark.parametrize(
    ("address", "sender", "matches"),
    [
        ("@bank.com", "Bank <INFO@Bank.com>", True),
        ("@BANK.com", "info@bank.com", True),
        ("info@bank.com", "Bank <Info@bank.com>", True),
        ("@bank.com", '"Lee, Ann" <ann@bank.com>', True),
        ("@bank.com", '"info@bank.com" <other@bad.com>', False),
        ("@bank.com", "other@bad.com (info@bank.com)", False),
        ("@bank.com", '"info@bank.com"@bad.com', False),
        ("@bank.com", "Bank <info@bank.com.bad.com>", False),
        ("@bank.com", "Bank <info@mail.bank.com>", False),
        ("@bank.com", "Bank <info@mybank.com>", False),
        ("info@bank.com", "Bank <myinfo@bank.com>", False),
        ("@strasse.de", "Bank <info@straße.de>", False),
        ("@bank.com", "a@bank.com, b@bad.com", False),
        ("@bank.com", "b@bad.com, a@bank.com", False),
        ("@bank.com", "<b@bad.com> <a@bank.com>", False),
        ("@bank.com", "info@bank.com <info@bank.com>", False),
        ("@bank.com", "", False),
    ],
)
def test_address_matches_only_the_exact_address_or_domain(
    path: Path, address: str, sender: str, matches: bool
) -> None:
    write(path, f'  - match: {{address: "{address}"}}\n    actions: [{LABEL_NEWS}]\n')

    assert bool(RuleBook(path).current().actions_for(sender)) is matches


@pytest.mark.parametrize(
    ("sender", "matches"),
    [
        ("Ann Lee <ann@bank.com>", True),
        ("Bob <bob@bank.com>", False),
        ("Ann Lee <ann@bad.com>", False),
    ],
)
def test_from_and_address_must_both_match(path: Path, sender: str, matches: bool) -> None:
    write(path, f'  - match: {{from: Ann, address: "@bank.com"}}\n    actions: [{LABEL_NEWS}]\n')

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
        ("rules:\n  - match: {}\n    actions: [{type: archive}]\n", "rules.0.match: "),
        ("rules:\n  - match: {address: a.com}\n    actions: [{type: archive}]\n", "match.address"),
        ("rules:\n  - match: {address: '@'}\n    actions: [{type: archive}]\n", "match.address"),
        ("rules:\n  - actions: [{type: archive}]\n", "rules.0.match"),
        ('rules:\n  - match: {from: " "}\n    actions: [{type: archive}]\n', "rules.0.match.from"),
        ("rules:\n  - match: {from: x}\n", "rules.0.actions"),
        ("rules:\n" + rule("x"), "rules.0.actions"),
        ("rules:\n" + rule("x", "{type: label}"), "rules.0.actions.0.label.label"),
        ("rules:\n" + rule("x", "{type: label, label: ' '}"), "rules.0.actions.0.label.label"),
        ("rules:\n" + rule("x", "{type: archive, label: A}"), "rules.0.actions.0.archive.label"),
        ("rules:\n" + rule("x", "{type: delete}"), "rules.0.actions.0: Unknown action type"),
        ("rules:\n" + rule("x", "{type: archive, label-2: A}"), "archive.label-2: Extra"),
        ('rules: "\\UFFFFFFFF"\n', "invalid YAML"),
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


def test_excessive_nesting_is_rejected(path: Path) -> None:
    path.write_text("[" * 100_000)

    with pytest.raises(RulesError, match="invalid YAML"):
        RuleBook(path)


def test_unquoted_numbers_and_dates_are_text(path: Path) -> None:
    write(path, rule("x", "{type: label, label: 2025}", "{type: label, label: 2026-02-30}"))

    labels = [LabelAction(type="label", label=name) for name in ("2025", "2026-02-30")]
    assert list(RuleBook(path).current().actions_for("x")) == labels


def test_spaces_in_the_sender_condition_count(path: Path) -> None:
    write(path, rule("Ann ", LABEL_NEWS))
    rules = RuleBook(path).current()

    assert rules.actions_for("Ann Lee <a@example.com>")
    assert not rules.actions_for("Annette <b@example.com>")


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
        "rules:\n  - match: {friend@example.com: x}\n    actions: [{type: archive}]\n",
        "rules:\n  - match: {address: friend@example@com}\n    actions: [{type: archive}]\n",
        "rules:\n" + rule("x", "{type: friend@example.com}"),
        "rules:\n  - match: {from: *friend@example.com}\n",
        "rules:\n  - match: {from: &friend a, from: !friend@example.com b}\n",
        'rules: !!int "friend@example.com"\n',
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


def test_an_edit_of_the_same_length_applies(path: Path) -> None:
    write(path, rule("@news.com", LABEL_NEWS))
    book = RuleBook(path)
    before = path.stat()

    write(path, rule("@news.com", LABEL_WORK))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))

    assert book.current().actions_for("a@news.com") == {LabelAction(type="label", label="Work"): 0}


@pytest.mark.parametrize("during", ["startup", "reload"])
def test_an_edit_made_during_a_load_applies_to_the_next_read(
    path: Path, monkeypatch: pytest.MonkeyPatch, during: str
) -> None:
    read_text = Path.read_text

    def read_then_edit(self: Path, encoding: str) -> str:
        text = read_text(self, encoding)
        monkeypatch.undo()
        write(path, rule("@news.com", "{type: archive}"))
        return text

    write(path, rule("@news.com", LABEL_NEWS))
    if during == "startup":
        monkeypatch.setattr(Path, "read_text", read_then_edit)
        book = RuleBook(path)
    else:
        book = RuleBook(path)
        write(path, rule("@news.com", LABEL_NEWS), rule("@other.com", LABEL_NEWS))
        monkeypatch.setattr(Path, "read_text", read_then_edit)
        book.current()

    assert book.current().actions_for("a@news.com") == {ARCHIVE: 0}


def test_an_unknown_key_is_the_only_problem_reported(path: Path) -> None:
    write(path, "  - {Match: {from: x}, match: {from: x}, actions: [{type: archive}]}\n")

    with pytest.raises(RulesError) as caught:
        RuleBook(path)

    assert str(caught.value) == f"{path}: rules.0.Match: Extra inputs are not permitted"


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


def test_a_broken_edit_keeps_the_last_good_rules_and_logs_once(
    path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write(path, rule("@news.com", LABEL_NEWS))
    book = RuleBook(path)
    path.write_text("Rules: []")

    for _ in range(2):
        assert book.current().actions_for("a@news.com") == {NEWS: 0}

    assert [record.levelno for record in caplog.records] == [logging.ERROR]
    assert "Rules: Extra inputs are not permitted" in caplog.text


def test_a_deleted_file_keeps_the_last_good_rules(
    path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write(path, rule("@news.com", LABEL_NEWS))
    book = RuleBook(path)
    path.unlink()

    assert book.current().actions_for("a@news.com") == {NEWS: 0}
    assert "cannot read" in caplog.text


def test_an_edit_that_was_unreadable_at_first_applies_once_readable(path: Path) -> None:
    write(path, rule("@news.com", LABEL_NEWS))
    book = RuleBook(path)
    write(path, rule("@news.com", "{type: archive}"))
    path.chmod(0)
    assert book.current().actions_for("a@news.com") == {NEWS: 0}

    path.chmod(0o600)

    assert book.current().actions_for("a@news.com") == {ARCHIVE: 0}


def test_a_repaired_file_applies_after_a_broken_edit(path: Path) -> None:
    write(path, rule("@news.com", LABEL_NEWS))
    book = RuleBook(path)
    path.write_text("Rules: []")
    book.current()

    write(path, rule("@news.com", "{type: archive}"))

    assert book.current().actions_for("a@news.com") == {ARCHIVE: 0}
