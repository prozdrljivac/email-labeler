import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from email_labeler.gmail import CredentialsRejectedError, GmailClient, GmailError
from email_labeler.state import StateError, StateStore
from email_labeler.webhook import Webhook

GMAIL_TIMEOUT = 10
GMAIL_CACHE = 60
WATCH_MARGIN = timedelta(days=1)
# Renewed daily, with the same margin of 6 hours as the Sentry cron monitor.
WATCH_MAX_AGE = timedelta(hours=30)
UNHEALTHY_FAILURES = 5


class Status(StrEnum):
    # From best to worst.
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


@dataclass(frozen=True)
class Check:
    status: Status
    detail: str


@dataclass(frozen=True)
class Report:
    status: Status
    checks: Mapping[str, Check]


class Health:
    """Diagnostics for monitoring. The answers are public, so details stay generic."""

    def __init__(self, gmail: GmailClient, store: StateStore, webhook: Webhook) -> None:
        self._gmail = gmail
        self._store = store
        self._webhook = webhook
        self._checking_gmail = asyncio.Lock()
        self._gmail_check: Check | None = None
        self._gmail_checked_at = 0.0

    def ready(self) -> bool:
        try:
            self._store.load()
        except StateError:
            return False
        return True

    async def report(self) -> Report:
        checks = {
            "gmail": await self._cached_gmail(),
            "watch": self._watch(),
            "processing": self._processing(),
        }
        worst = max((check.status for check in checks.values()), key=list(Status).index)
        return Report(worst, checks)

    async def _cached_gmail(self) -> Check:
        # Anyone can call this endpoint, so it must not cause a Gmail call each time.
        async with self._checking_gmail:
            age = time.monotonic() - self._gmail_checked_at
            if self._gmail_check is None or age > GMAIL_CACHE:
                self._gmail_check = await self._check_gmail()
                self._gmail_checked_at = time.monotonic()
            return self._gmail_check

    async def _check_gmail(self) -> Check:
        try:
            async with asyncio.timeout(GMAIL_TIMEOUT):
                await self._gmail.profile()
        except CredentialsRejectedError:
            return Check(Status.UNHEALTHY, "Google rejects the credentials")
        except GmailError, TimeoutError:
            return Check(Status.UNHEALTHY, "Gmail cannot be reached")
        return Check(Status.HEALTHY, "Gmail answers")

    def _watch(self) -> Check:
        try:
            state = self._store.load()
        except StateError:
            return Check(Status.UNHEALTHY, "the database cannot be read")
        renewed_at, expires_at = state.last_watch_renewal_at, state.watch_expires_at
        if renewed_at is None or expires_at is None:
            return Check(Status.UNHEALTHY, "there is no watch yet")
        now = datetime.now(UTC)
        late = now - renewed_at > WATCH_MAX_AGE or expires_at - now <= WATCH_MARGIN
        return Check(
            Status.UNHEALTHY if late else Status.HEALTHY,
            f"renewed at {renewed_at.isoformat()}, expires at {expires_at.isoformat()}",
        )

    def _processing(self) -> Check:
        failures = self._webhook.failures
        if failures == 0:
            return Check(Status.HEALTHY, "no recent failures")
        status = Status.UNHEALTHY if failures >= UNHEALTHY_FAILURES else Status.DEGRADED
        return Check(status, f"failed {failures} times in a row: {self._webhook.last_error}")
