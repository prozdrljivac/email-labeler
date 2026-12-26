# Email Labeler

A single-user, self-hosted service that labels and archives incoming Gmail according to rules in a YAML file.

Gmail announces mailbox changes through Google Cloud Pub/Sub, Pub/Sub calls this service, and the service applies the matching rules through the Gmail API.

> The service is being rebuilt. The approved design is the "Spec: Email Labeler v1 (rebuild)" document in the [Linear project](https://linear.app/huginn-and-muninn/project/emaillabeler-590507632b34).

## Development

You need [uv](https://docs.astral.sh/uv/) and [Task](https://taskfile.dev/).

```bash
task sync
task hooks:install
task quality
```

The image tests need Docker and run separately: `task test:smoke` starts the image alone, and `task test:e2e` runs it against a fake Google in a second container. `task test:contract` compares the Google calls with the API descriptions Google publishes.

Run `task --list` to see every task. `task run` starts the service with the variables from `.env`; copy `.env.example` to create it.

## How it works

`POST /webhook` receives the Pub/Sub pushes. Each one only wakes the service, which then processes all mail since the last position stored in SQLite.

| Answer | When | Pub/Sub |
| --- | --- | --- |
| `204` | Mail was processed, or the push can never be useful | done |
| `401` | The push is not signed by the configured service account for `PUBSUB_AUDIENCE` | tries again |
| `503` | Gmail, its credentials or the database failed; the position stays where it was | tries again |

Gmail keeps its change history for about a week. When the stored position is too old, the service goes through the inbox mail of the last `RESCAN_DAYS` days instead. On the first run it goes through the last day and everything since the first watch.

A message that Gmail refuses to change is logged and skipped, so it cannot block the rest.

The Gmail watch is renewed at startup and every day, or every 15 minutes while that fails.

| Route | Purpose |
| --- | --- |
| `GET /health/live` | The process runs |
| `GET /health/ready` | The database can be used; `503` if not |
| `GET /health` | Checks Gmail, the watch and recent processing; `503` if one is unhealthy. For monitoring, not for restarts |

## Deployment

Every push to `main` publishes the tested image `ghcr.io/prozdrljivac/email-labeler:sha-<commit>` for `linux/amd64`. The "Publish image" job prints its digest.

- It listens on port 8000 and runs as user and group `10001`. The root file system can be read-only.
- Mount the rules at `/config/config.yaml` and a writable volume at `/data`. Mount the directory, not the single file, so that edits arrive.
- Run one replica at a time.
- Only `/webhook` and `/health` need to be reachable from outside.

## Configuration

| Variable | Required | Meaning |
| --- | --- | --- |
| `GMAIL_CLIENT_ID` | yes | OAuth client ID |
| `GMAIL_CLIENT_SECRET` | yes | OAuth client secret |
| `GMAIL_REFRESH_TOKEN` | yes | Refresh token with the `gmail.modify` scope |
| `GMAIL_USER_EMAIL` | yes | The mailbox to organize |
| `PUBSUB_TOPIC_NAME` | yes | `projects/<project>/topics/<topic>` |
| `PUBSUB_SERVICE_ACCOUNT_EMAIL` | yes | Service account that signs the Pub/Sub push requests |
| `PUBSUB_AUDIENCE` | yes | Audience configured on the push subscription |
| `SENTRY_DSN` | no | Turns on Sentry reporting |
| `RULES_PATH` | no | Rules file, default `/config/config.yaml` |
| `DATABASE_PATH` | no | SQLite file, default `/data/email-labeler.db` |
| `RESCAN_DAYS` | no | Days of inbox mail to rescan after a long outage, default `7` |

The service stops at startup and names the variable when a required one is missing or a value is invalid. A blank value counts as missing.

### Rules

```yaml
rules:
  - match:
      from: "@newsletter.com"
    actions:
      - type: label
        label: Newsletters
      - type: archive
  - match:
      address: "@bank.com"
    actions:
      - type: label
        label: Bank
```

- `from` matches any part of the sender, ignoring case, for example `Weekly <hi@newsletter.com>`. This includes the display name, which anyone can choose.
- `address` matches only the real address, ignoring case: `info@bank.com` for one address, `@bank.com` for a whole domain. A subdomain needs its own rule. Use it for labels you trust.
- A rule needs `from`, `address` or both. With both, both must match.
- `address` never matches a sender without exactly one readable address, for example `info@bank.com <info@bank.com>` without quotes around the name. It does not detect a forged address; that is left to Gmail.
- Every matching rule applies, in file order. An action that several rules ask for runs once.
- `label` creates the label when it does not exist. `archive` removes the email from the inbox.
- Edits apply to the next notification without a restart.
- Every value is text, so quotes are only needed around special characters.
- Keys are lowercase, and unknown or repeated keys are errors. An invalid file stops startup; an invalid edit is logged and the last good rules stay active.

## Setup guides

1. [Gmail OAuth](docs/guides/gmail-oauth.md)
2. [Pub/Sub](docs/guides/pubsub.md)
3. [Sentry](docs/guides/sentry.md)
