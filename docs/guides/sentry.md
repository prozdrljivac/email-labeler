# Set up Sentry alerting

**Applies to:** both the C# and Python services · **Last verified:** not yet run end to end (written 2026-12-15)

One Sentry project covers three failure modes: errors, a dead server (uptime monitor) and a stalled watch renewal (cron monitor). Sentry is optional: without `SENTRY_DSN` the app runs with Sentry disabled. The free Developer plan includes the one uptime monitor and one cron monitor this needs.

## Before you start

- A [Sentry](https://sentry.io) account.
- The production domain, serving `https://<DOMAIN>/health` (see [Production server](production-server.md)).

## Steps

1. **Create the project.** In Sentry, create a project (platform: ASP.NET Core for the C# service, FastAPI for Python; the DSN works for either). Copy its DSN from **Settings → Client Keys (DSN)**.
2. **Give the app the DSN.** Add `SENTRY_DSN` to the GitHub `PROD` environment secrets for production (see [.github/workflows/README.md](../../.github/workflows/README.md)), or to `.env` locally.
3. **Errors** need no further setup. The SDK reports unhandled exceptions and `Error`-level logs.
4. **Watch renewal cron monitor** needs no setup either. Each renewal cycle the app sends a check-in under the slug `gmail-watch-renewal` and creates or updates the monitor with a schedule of `WatchRenewal__IntervalDays` (default 6 days) and a margin of `WatchRenewal__HealthGraceHours` (default 12 hours). It appears in **Crons** after the app's first renewal.
5. **Uptime monitor** is created by hand. In **Uptime**, add a monitor for `https://<DOMAIN>/health`. Sentry checks it every minute and alerts after 3 consecutive failures.
6. **Alerts.** Check that an alert rule routes new issues, uptime failures and missed or failed check-ins to you (email or another integration).

## Verify

- **Crons** lists `gmail-watch-renewal` with a recent `OK` check-in.
- **Uptime** shows the monitor as up.
- Optionally, set an invalid `GMAIL_REFRESH_TOKEN` on a local run with the DSN set. The renewal fails, an `error` check-in and an issue appear, and the cron monitor turns red.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Nothing in Sentry at all | `SENTRY_DSN` is empty or not passed to the container. Check `.env` on the server. |
| Cron monitor missing | The app has not completed a renewal cycle since the DSN was set. Check the app logs for renewal errors. |
| Uptime alerts but the app is fine | `/health` returns `503` when a dependency check is `Unhealthy` (e.g. Gmail credentials). Read the JSON body for the failing check. |
