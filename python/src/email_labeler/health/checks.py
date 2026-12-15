"""Health checks (mirrors Health/*.cs)."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from typing import Any, Protocol

from email_labeler.config import WatchRenewalSettings
from email_labeler.ports import GmailRepositoryPort
from email_labeler.services.watch_renewal import Clock, WatchRenewalState

logger = logging.getLogger("EmailLabeler.Health.GmailConnectivityHealthCheck")


class HealthStatus(StrEnum):
    UNHEALTHY = "Unhealthy"
    DEGRADED = "Degraded"
    HEALTHY = "Healthy"


_RANK = {HealthStatus.UNHEALTHY: 0, HealthStatus.DEGRADED: 1, HealthStatus.HEALTHY: 2}


@dataclass(frozen=True)
class HealthCheckResult:
    status: HealthStatus
    description: str | None = None
    error: BaseException | None = None
    data: dict[str, Any] = field(default_factory=dict)


class HealthCheck(Protocol):
    name: str

    async def check(self) -> HealthCheckResult: ...


class GmailConnectivityHealthCheck:
    name = "gmail"

    def __init__(self, repo: GmailRepositoryPort) -> None:
        self._repo = repo

    async def check(self) -> HealthCheckResult:
        try:
            await self._repo.check_connectivity()
            return HealthCheckResult(
                HealthStatus.HEALTHY, "Gmail API reachable and credentials valid."
            )
        except Exception as ex:
            logger.exception("Gmail connectivity health check failed")
            return HealthCheckResult(
                HealthStatus.UNHEALTHY, "Gmail API unreachable or credentials rejected.", ex
            )


class WatchRenewalHealthCheck:
    name = "watch-renewal"

    def __init__(
        self, state: WatchRenewalState, settings: WatchRenewalSettings, clock: Clock
    ) -> None:
        self._state = state
        self._clock = clock
        self._stale = timedelta(days=settings.interval_days) + timedelta(
            hours=settings.health_grace_hours
        )

    async def check(self) -> HealthCheckResult:
        last = self._state.last_successful_renewal
        if last is None:
            return HealthCheckResult(
                HealthStatus.DEGRADED, "No watch renewal has completed yet since startup."
            )
        age = self._clock() - last
        hours = age.total_seconds() / 3600
        threshold_hours = self._stale.total_seconds() / 3600
        data = {
            "lastSuccessfulRenewal": last.isoformat(),
            "ageSeconds": int(age.total_seconds()),
            "staleThresholdSeconds": int(self._stale.total_seconds()),
        }
        if age > self._stale:
            return HealthCheckResult(
                HealthStatus.UNHEALTHY,
                f"Watch last renewed {hours:.1f}h ago, "
                f"exceeding the {threshold_hours:.1f}h threshold.",
                data=data,
            )
        return HealthCheckResult(
            HealthStatus.HEALTHY, f"Watch renewed {hours:.1f}h ago.", data=data
        )


async def run_checks(checks: list[HealthCheck]) -> dict[str, Any]:
    """Run all checks; return the body written by HealthResponseWriter."""
    started = time.perf_counter()
    entries: list[dict[str, Any]] = []
    overall = HealthStatus.HEALTHY
    for check in checks:
        try:
            result = await check.check()
        except Exception as ex:
            result = HealthCheckResult(HealthStatus.UNHEALTHY, str(ex), ex)
        if _RANK[result.status] < _RANK[overall]:
            overall = result.status
        entries.append(
            {
                "name": check.name,
                "status": result.status.value,
                "description": result.description,
                "error": str(result.error) if result.error is not None else None,
            }
        )
    return {
        "status": overall.value,
        "totalDurationMs": (time.perf_counter() - started) * 1000,
        "checks": entries,
    }
