import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sentry_sdk.crons import MonitorStatus, capture_checkin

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
            _check_in(MonitorStatus.ERROR)
            return False
        _check_in(MonitorStatus.OK)
        logger.info("Watch renewed until %s", watch.expires_at.isoformat())
        return True


def _check_in(status: str) -> None:
    """Tell Sentry, which raises an alert when check-ins fail or stop."""
    capture_checkin(
        monitor_slug="gmail-watch-renewal",
        status=status,
        monitor_config={
            "schedule": {"type": "interval", "value": 1, "unit": "day"},
            "checkin_margin": 6 * 60,
        },
    )
