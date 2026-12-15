from datetime import timedelta

import pytest

from email_labeler.config import WatchRenewalSettings
from email_labeler.health.checks import (
    GmailConnectivityHealthCheck,
    HealthStatus,
    WatchRenewalHealthCheck,
    run_checks,
)
from email_labeler.services.heartbeat import MONITOR_SLUG, SentryCheckInNotifier
from email_labeler.services.watch_renewal import WatchRenewalService, WatchRenewalState
from tests.conftest import FakeHeartbeat, FixedClock
from tests.fakes import FakeRepository


class StopLoopError(Exception):
    pass


def _sleeper(limit: int) -> tuple[list[float], object]:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= limit:
            raise StopLoopError

    return sleeps, sleep


async def test_renews_immediately_and_then_every_interval() -> None:
    repo, state, heartbeat, clock = (
        FakeRepository(),
        WatchRenewalState(),
        FakeHeartbeat(),
        FixedClock(),
    )
    sleeps, sleep = _sleeper(3)
    service = WatchRenewalService(repo, state, heartbeat, 518400.0, clock, sleep)  # type: ignore[arg-type]
    with pytest.raises(StopLoopError):
        await service.run()
    assert [c[0] for c in repo.calls] == ["renew_watch"] * 3
    assert sleeps == [518400.0] * 3
    assert state.last_successful_renewal == clock.now
    assert heartbeat.signals == ["ok"] * 3


async def test_survives_failure_and_continues_renewing() -> None:
    repo, state, heartbeat = (
        FakeRepository(fail_on={"renew_watch": RuntimeError("x")}),
        WatchRenewalState(),
        FakeHeartbeat(),
    )
    _, sleep = _sleeper(2)
    service = WatchRenewalService(repo, state, heartbeat, 1.0, FixedClock(), sleep)  # type: ignore[arg-type]
    with pytest.raises(StopLoopError):
        await service.run()
    assert len(repo.calls) == 2
    assert state.last_successful_renewal is None
    assert heartbeat.signals == ["error", "error"]


async def test_sentry_notifier_without_dsn_does_not_raise() -> None:
    notifier = SentryCheckInNotifier(WatchRenewalSettings(6.0, 12.0))
    await notifier.signal_success()
    await notifier.signal_failure()
    assert notifier.interval_days == 6
    assert notifier.checkin_margin_minutes == 720


async def test_sentry_notifier_sends_monitor_config(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, object]] = []
    monkeypatch.setattr(
        "email_labeler.services.heartbeat.capture_checkin", lambda **kw: captured.append(kw)
    )
    await SentryCheckInNotifier(WatchRenewalSettings(0.2, 1.0)).signal_success()
    assert captured == [
        {
            "monitor_slug": MONITOR_SLUG,
            "status": "ok",
            "monitor_config": {
                "schedule": {"type": "interval", "value": 1, "unit": "day"},
                "checkin_margin": 60,
            },
        }
    ]


async def test_gmail_check_healthy() -> None:
    result = await GmailConnectivityHealthCheck(FakeRepository()).check()
    assert result.status is HealthStatus.HEALTHY


async def test_gmail_check_unhealthy_when_connectivity_throws() -> None:
    repo = FakeRepository(fail_on={"check_connectivity": RuntimeError("down")})
    result = await GmailConnectivityHealthCheck(repo).check()
    assert result.status is HealthStatus.UNHEALTHY
    assert str(result.error) == "down"


def _watch_check(age: timedelta | None) -> WatchRenewalHealthCheck:
    clock, state = FixedClock(), WatchRenewalState()
    if age is not None:
        state.mark_renewed(clock.now - age)
    return WatchRenewalHealthCheck(state, WatchRenewalSettings(6.0, 12.0), clock)


async def test_no_renewal_yet_is_degraded() -> None:
    assert (await _watch_check(None).check()).status is HealthStatus.DEGRADED


async def test_recent_renewal_is_healthy() -> None:
    result = await _watch_check(timedelta(hours=1)).check()
    assert result.status is HealthStatus.HEALTHY
    assert result.description == "Watch renewed 1.0h ago."


async def test_stale_renewal_is_unhealthy() -> None:
    result = await _watch_check(timedelta(days=7)).check()
    assert result.status is HealthStatus.UNHEALTHY
    assert result.description == "Watch last renewed 168.0h ago, exceeding the 156.0h threshold."


async def test_run_checks_reports_worst_status() -> None:
    body = await run_checks([GmailConnectivityHealthCheck(FakeRepository()), _watch_check(None)])
    assert body["status"] == "Degraded"
    assert [c["name"] for c in body["checks"]] == ["gmail", "watch-renewal"]
    assert body["checks"][0]["error"] is None
