"""Periodic Gmail watch renewal (mirrors Services/WatchRenewalService.cs + WatchRenewalState.cs)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from email_labeler.ports import EmailRepository
from email_labeler.services.heartbeat import HeartbeatNotifier

logger = logging.getLogger("EmailLabeler.Services.WatchRenewalService")

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


class WatchRenewalState:
    """Timestamp of the last successful renewal (in-memory, like the C# service)."""

    def __init__(self) -> None:
        self.last_successful_renewal: datetime | None = None

    def mark_renewed(self, timestamp: datetime) -> None:
        self.last_successful_renewal = timestamp


class WatchRenewalService:
    """Renews immediately, then every interval; failures never stop the loop."""

    def __init__(
        self,
        repo: EmailRepository,
        state: WatchRenewalState,
        heartbeat: HeartbeatNotifier,
        interval_seconds: float,
        clock: Clock = utc_now,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._repo = repo
        self._state = state
        self._heartbeat = heartbeat
        self._interval = interval_seconds
        self._clock = clock
        self._sleep = sleep

    async def renew_once(self) -> None:
        try:
            await self._repo.renew_watch()
            self._state.mark_renewed(self._clock())
            logger.info("Watch subscription renewed successfully")
            await self._heartbeat.signal_success()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed to renew watch subscription")
            await self._heartbeat.signal_failure()

    async def run(self) -> None:
        while True:
            await self.renew_once()
            await self._sleep(self._interval)
