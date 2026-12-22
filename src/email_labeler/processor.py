import asyncio
import logging
from datetime import UTC, datetime

import sentry_sdk

from email_labeler.gmail import GmailClient, NewMail, NotFoundError, RejectedError
from email_labeler.rules import ArchiveAction, LabelAction, RuleBook, RuleSet
from email_labeler.state import StateStore

logger = logging.getLogger(__name__)

# Covers the switch from another instance, or a lost database.
FIRST_START_DAYS = 1


class MailProcessor:
    """Applies the rules to all mail that arrived since the stored history position."""

    def __init__(
        self, gmail: GmailClient, rules: RuleBook, store: StateStore, *, rescan_days: int
    ) -> None:
        self._gmail = gmail
        self._rules = rules
        self._store = store
        self._rescan_days = rescan_days
        self._lock = asyncio.Lock()
        # Lets a retry continue where the last attempt stopped. Otherwise a backlog beyond
        # Gmail's quota per minute would fail at the same point every time.
        self._handled: set[str] = set()

    async def process_new_mail(self) -> None:
        async with self._lock:
            await self._process()

    async def _process(self) -> None:
        state = self._store.load()
        if state.history_position is None:
            await self._rescan(FIRST_START_DAYS, "this is the first run")
            return
        try:
            mail = await self._gmail.new_mail(state.history_position)
        except NotFoundError:
            await self._rescan(self._rescan_days, "Gmail no longer has the stored position")
            return
        if state.last_processed_at is None:
            # The position comes from the first watch. Mail since then counts, even if the
            # first run only succeeds days later.
            await self._rescan(FIRST_START_DAYS, "this is the first run", mail)
            return
        await self._finish(mail.message_ids, mail.history_id)

    async def _rescan(self, days: int, reason: str, mail: NewMail | None = None) -> None:
        # The position is from before the search, so mail that arrives meanwhile is processed next.
        if mail is None:
            mail = NewMail(message_ids=[], history_id=(await self._gmail.profile()).history_id)
        found = await self._gmail.search(f"in:inbox newer_than:{days}d")
        message_ids = list(dict.fromkeys([*mail.message_ids, *found]))
        await self._finish(message_ids, mail.history_id)
        summary = f"Rescanned {len(message_ids)} inbox messages from the last {days} days: {reason}"
        logger.warning(summary)
        sentry_sdk.capture_message(summary, level="warning")

    async def _finish(self, message_ids: list[str], position: int) -> None:
        rules = self._rules.current()
        for message_id in message_ids:
            if message_id not in self._handled:
                await self._organize(message_id, rules)
                self._handled.add(message_id)
        # Saved last: a failure above leaves the position, so the batch runs again.
        self._store.save_processed(position, datetime.now(UTC))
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
