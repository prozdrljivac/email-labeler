"""Archive Action (mirrors Actions/ArchiveAction.cs)."""

from __future__ import annotations

from email_labeler.domain import ActionConfig, ActionType, Email
from email_labeler.ports import EmailRepository


class ArchiveAction:
    """Removes the email from the inbox."""

    @property
    def type(self) -> ActionType:
        return ActionType.ARCHIVE

    async def execute(self, email: Email, config: ActionConfig, repo: EmailRepository) -> None:
        await repo.archive(email.id)
