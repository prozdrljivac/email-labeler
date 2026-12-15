"""Provider-agnostic ports (mirrors EmailLabeler.Ports)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from email_labeler.domain import ActionConfig, ActionType, Email


class EmailAuthenticationError(Exception):
    """Raised when the email provider rejects the configured credentials."""


class EmailRepository(Protocol):
    """Operations the service needs from the email provider."""

    async def get_email(self, message_id: str) -> Email | None: ...

    async def apply_label(self, message_id: str, label_name: str) -> None: ...

    async def archive(self, message_id: str) -> None: ...

    async def ensure_label_exists(self, label_name: str) -> None: ...

    async def renew_watch(self) -> None: ...

    async def get_new_message_ids(self, history_id: int) -> Sequence[str]: ...


class GmailRepositoryPort(EmailRepository, Protocol):
    """Gmail-specific extension used by the connectivity health check."""

    async def check_connectivity(self) -> None: ...


class EmailAction(Protocol):
    """An executable Action handler."""

    @property
    def type(self) -> ActionType: ...

    async def execute(self, email: Email, config: ActionConfig, repo: EmailRepository) -> None: ...
