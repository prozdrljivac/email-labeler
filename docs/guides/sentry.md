# Set up Sentry

**Applies to:** the Email Labeler service · **Last verified:** not yet run end to end (written 2026-12-22)

Sentry tells you when mail is no longer being organized. It gets errors, a daily check-in from the watch renewal, and checks `/health` from outside. The service sends it no addresses, subjects or other mail content.

## Before you start

- A [Sentry](https://sentry.io/) account.
- The public HTTPS address of the service.

## Steps

### 1. Create the project

1. Create a project with the platform **Python**.
2. Copy its DSN from **Project Settings → Client Keys (DSN)** and set it as `SENTRY_DSN`.
3. Keep the default alert for high priority issues. Issues from the cron and uptime monitors have high priority too.

### 2. Check the cron monitor

There is nothing to create. The first watch renewal creates the monitor `gmail-watch-renewal`: one check-in a day, 6 hours late at most. It opens an issue when a renewal fails or does not happen.

### 3. Create the uptime monitor

1. Create an **Uptime** monitor for `https://<host>/health` with the method `GET` and an interval of 5 minutes.
2. Set the longest timeout offered, because the service waits up to 10 seconds for Gmail.
3. Keep the default of 3 failures in a row, so that a restart does not alert you.

`/health` answers `503` when Gmail, the watch or processing is unhealthy, which counts as a failure.

## Verify

1. Restart the service. The monitor `gmail-watch-renewal` shows a successful check-in.
2. The uptime monitor shows a successful check.
3. Break the rules file on purpose, for example with `Rules: []`, and send yourself an email. An issue "Keeping the last good rules" appears. Restore the file.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `SENTRY_DSN: not a Sentry DSN` at startup | Copy the DSN again, including `https://`. |
| No check-in appears | Check that `SENTRY_DSN` is set and that the service can reach Sentry. A failed renewal also checks in, as an error. |
| The uptime monitor fails, but the service works | Open `https://<host>/health`. The check with the status `unhealthy` names the reason. |
