"""Label Action (mirrors Actions/LabelAction.cs)."""

from __future__ import annotations

from email_labeler.domain import ActionConfig, ActionType, Email
from email_labeler.ports import EmailRepository


class LabelAction:
    """Creates the label if needed and applies it to the email."""

    @property
    def type(self) -> ActionType:
        return ActionType.LABEL

    async def execute(self, email: Email, config: ActionConfig, repo: EmailRepository) -> None:
        if config.label is None or not config.label.strip():
            raise ValueError(
                "The value cannot be an empty string or composed entirely of whitespace. "
                "(Parameter 'Label')"
            )
        await repo.ensure_label_exists(config.label)
        await repo.apply_label(email.id, config.label)
