import pytest

from email_labeler.actions import ArchiveAction, LabelAction
from email_labeler.domain import ActionConfig, ActionType
from tests.fakes import FakeRepository, archive, label, make_email


async def test_archive_calls_archive_once() -> None:
    repo = FakeRepository()
    await ArchiveAction().execute(make_email(), archive(), repo)
    assert repo.calls == [("archive", "msg1")]


def test_archive_type() -> None:
    assert ArchiveAction().type is ActionType.ARCHIVE


async def test_label_ensures_label_exists_then_applies_it() -> None:
    repo = FakeRepository()
    await LabelAction().execute(make_email(), label("Newsletters"), repo)
    assert repo.calls == [
        ("ensure_label_exists", "Newsletters"),
        ("apply_label", "msg1", "Newsletters"),
    ]


@pytest.mark.parametrize("value", [None, "", "   "])
async def test_label_with_missing_label_raises(value: str | None) -> None:
    repo = FakeRepository()
    with pytest.raises(ValueError, match="Label"):
        await LabelAction().execute(
            make_email(), ActionConfig(type=ActionType.LABEL, label=value), repo
        )
    assert repo.calls == []


def test_label_type() -> None:
    assert LabelAction().type is ActionType.LABEL
