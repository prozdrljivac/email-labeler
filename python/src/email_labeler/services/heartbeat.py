"""Sentry cron heartbeat for watch renewal (mirrors Services/SentryCheckInNotifier.cs)."""

from __future__ import annotations

from typing import Protocol

from sentry_sdk.crons import capture_checkin
from sentry_sdk.crons.consts import MonitorStatus

from email_labeler.config import WatchRenewalSettings

MONITOR_SLUG = "gmail-watch-renewal"


class HeartbeatNotifier(Protocol):
    async def signal_success(self) -> None: ...

    async def signal_failure(self) -> None: ...


class SentryCheckInNotifier:
    """Sends a terminal check-in and upserts the monitor schedule; no-op without a DSN."""

    def __init__(self, settings: WatchRenewalSettings) -> None:
        self.interval_days = max(1, round(settings.interval_days))
        # Sentry's checkin_margin is expressed in minutes.
        self.checkin_margin_minutes = int(settings.health_grace_hours * 60)

    def _capture(self, status: str) -> None:
        capture_checkin(
            monitor_slug=MONITOR_SLUG,
            status=status,
            monitor_config={
                "schedule": {"type": "interval", "value": self.interval_days, "unit": "day"},
                "checkin_margin": self.checkin_margin_minutes,
            },
        )

    async def signal_success(self) -> None:
        self._capture(MonitorStatus.OK)

    async def signal_failure(self) -> None:
        self._capture(MonitorStatus.ERROR)
