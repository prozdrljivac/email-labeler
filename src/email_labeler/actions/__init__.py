"""Action handlers."""

from email_labeler.actions.archive import ArchiveAction
from email_labeler.actions.label import LabelAction

__all__ = ["ArchiveAction", "LabelAction", "default_actions"]


def default_actions() -> list[ArchiveAction | LabelAction]:
    return [LabelAction(), ArchiveAction()]
