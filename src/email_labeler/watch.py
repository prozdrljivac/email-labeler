import asyncio
import logging
from datetime import UTC, datetime, timedelta

from email_labeler.gmail import GmailClient
from email_labeler.state import StateStore

logger = logging.getLogger(__name__)

# Gmail ends a watch after 7 days and recommends renewing it daily.
RENEWAL_INTERVAL = timedelta(days=1)
RETRY_INTERVAL = timedelta(minutes=15)


class WatchRenewal:
    """Keeps Gmail sending notifications to the Pub/Sub topic."""

    def __init__(self, gmail: GmailClient, store: StateStore, topic: str) -> None:
        self._gmail = gmail
        self._store = store
        self._topic = topic

    async def run(self) -> None:
        while True:
            renewed = await self._renew()
            await asyncio.sleep((RENEWAL_INTERVAL if renewed else RETRY_INTERVAL).total_seconds())

    async def _renew(self) -> bool:
        try:
            watch = await self._gmail.watch(self._topic)
            self._store.save_watch(watch.history_id, datetime.now(UTC), watch.expires_at)
        except Exception:
            # Whatever went wrong, the loop has to survive: without it, mail stops silently.
            logger.exception("Watch renewal failed, trying again in %s", RETRY_INTERVAL)
            return False
        logger.info("Watch renewed until %s", watch.expires_at.isoformat())
        return True
