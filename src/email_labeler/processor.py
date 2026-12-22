import asyncio
import logging
from datetime import UTC, datetime

from email_labeler.gmail import GmailClient, NotFoundError, RejectedError
from email_labeler.rules import ArchiveAction, LabelAction, RuleBook, RuleSet
from email_labeler.state import StateStore

logger = logging.getLogger(__name__)


class MailProcessor:
    """Applies the rules to all mail that arrived since the stored history position."""

    def __init__(self, gmail: GmailClient, rules: RuleBook, store: StateStore) -> None:
        self._gmail = gmail
        self._rules = rules
        self._store = store
        self._lock = asyncio.Lock()
        # Lets a retry continue where the last attempt stopped. Otherwise a backlog beyond
        # Gmail's quota per minute would fail at the same point every time.
        self._handled: set[str] = set()

    async def process_new_mail(self) -> None:
        async with self._lock:
            position = self._store.load().history_position
            if position is None:
                self._store.save_position((await self._gmail.profile()).history_id)
                return

            mail = await self._gmail.new_mail(position)
            rules = self._rules.current()
            for message_id in mail.message_ids:
                if message_id not in self._handled:
                    await self._organize(message_id, rules)
                    self._handled.add(message_id)
            # Saved last: a failure above leaves the position, so the batch runs again.
            self._store.save_processed(mail.history_id, datetime.now(UTC))
            self._handled.clear()

    async def _organize(self, message_id: str, rules: RuleSet) -> None:
        try:
            actions = rules.actions_for(await self._gmail.sender(message_id))
            if not actions:
                return
            await self._gmail.organize(
                message_id,
                labels=[action.label for action in actions if isinstance(action, LabelAction)],
                archive=any(isinstance(action, ArchiveAction) for action in actions),
            )
        except NotFoundError:
            logger.info("Message %s is gone, skipping it", message_id)
        except RejectedError as error:
            logger.error("Message %s cannot be organized, skipping it: %s", message_id, error)
        else:
            for action, rule in actions.items():
                logger.info("Message %s: %s (rule %d)", message_id, action.type, rule)
