# Email Labeler

A self-hosted Gmail webhook service that automatically labels and archives incoming emails based on configurable rules. It receives Gmail push notifications via Google Cloud Pub/Sub and applies actions (label, archive) defined in `config.yaml`.

## Prerequisites

- Python 3.13 and [uv](https://docs.astral.sh/uv/) (`brew install uv`)
- [Docker](https://docs.docker.com/get-docker/) and Docker Compose
- [Task](https://taskfile.dev/) (`brew install go-task`)
- [ngrok](https://ngrok.com/) (local dev only — `brew install ngrok/ngrok/ngrok`)

Run `task sync` to install dependencies and `task hooks:install` to enable the pre-push
hook, which runs `task quality`.

## Quick Start

1. Clone the repository
2. Set up Gmail API access and Pub/Sub: [docs/guides/gmail-oauth.md](docs/guides/gmail-oauth.md), then [docs/guides/pubsub.md](docs/guides/pubsub.md)
3. Copy `.env.example` to `.env` and fill in the values those guides produce (see Environment Variables below)
4. Copy `config.example.yaml` to `config.yaml` and edit your labeling rules
5. Run the app and expose it with ngrok: [docs/guides/local-development.md](docs/guides/local-development.md)

### Setup guides

| Guide | Covers |
| --- | --- |
| [Gmail OAuth](docs/guides/gmail-oauth.md) | GCP project, consent screen (must be **In production**), OAuth client, minting and re-minting `GMAIL_REFRESH_TOKEN` |
| [Pub/Sub](docs/guides/pubsub.md) | Topic, Gmail publish permission, push service account, push subscription |
| [Local development](docs/guides/local-development.md) | Running locally and receiving real notifications through ngrok |
| [Production server](docs/guides/production-server.md) | Droplet, deploy user and key, first TLS certificate, GitHub secrets |
| [Sentry](docs/guides/sentry.md) | DSN, uptime monitor, watch-renewal cron monitor |

If the app logs `Gmail credentials rejected`, re-mint `GMAIL_REFRESH_TOKEN` as described in the Gmail OAuth guide.

## Environment Variables

| Variable                    | Description                             | Required       |
| --------------------------- | --------------------------------------- | -------------- |
| `GMAIL_CLIENT_ID`           | OAuth 2.0 client ID                     | Yes            |
| `GMAIL_CLIENT_SECRET`       | OAuth 2.0 client secret                 | Yes            |
| `GMAIL_REFRESH_TOKEN`       | OAuth 2.0 refresh token                 | Yes            |
| `GMAIL_USER_EMAIL`          | Gmail address to monitor                | Yes            |
| `PUBSUB_TOPIC_NAME`         | Pub/Sub topic Gmail publishes to (`projects/<project>/topics/<topic>`) | Yes |
| `PUBSUB_SERVICE_ACCOUNT_EMAIL` | Pub/Sub OIDC service account email   | Yes (prod)     |
| `SENTRY_DSN`                | Sentry project DSN (errors + monitoring) | No (optional)  |
| `EMAIL_LABELER_CONFIG`      | Path to the rules file (default `config.yaml`; `/app/config.yaml` in the image) | No |
| `WatchRenewal__IntervalDays` | Days between Gmail watch renewals (default 6) | No |
| `WatchRenewal__HealthGraceHours` | Grace before `/health` reports a stale renewal (default 12) | No |

## Available Commands

| Command                 | Description                                                 |
| ----------------------- | ----------------------------------------------------------- |
| `task sync`             | Install dependencies                                        |
| `task run`              | Run the app on port 5000 using `.env` and `config.yaml`     |
| `task ngrok`            | Expose port 5000 through ngrok                              |
| `task lint` / `format`  | Check or apply ruff lint and formatting                     |
| `task typecheck`        | Run mypy in strict mode                                     |
| `task test:unit`        | Run unit tests                                              |
| `task test:integration` | Run WireMock-backed integration tests (requires Docker)     |
| `task test:contract`    | Run the black-box contract suite against `CONTRACT_TARGET_URL` |
| `task test:coverage`    | Run unit tests with coverage (65% threshold)                |
| `task quality`          | Lint, type-check, and unit tests with coverage (pre-push)   |
| `task docker:build`     | Build the `linux/amd64` image                               |
| `task docker:up` / `docker:down` | Start or stop app + nginx + certbot (production layout) |
| `task hooks:install`    | Enable the repo's git hooks                                 |
| `task setup:gmail`      | List the setup guides                                       |

## Architecture

```
Gmail ──push──> Cloud Pub/Sub ──POST /labler──> nginx ──proxy──> Email Labeler app
                                                 :80/:443          :5000 (internal)

┌──────────────────────────────────────────────────────────────┐
│  Email Labeler (src/email_labeler)                           │
│                                                              │
│  webhook/routes      ← receives Pub/Sub webhooks, checks auth│
│       │                                                      │
│       ▼                                                      │
│  engine/processor    ← evaluates rules, runs actions         │
│       │                                                      │
│       ├── engine/rule_engine  ← matches emails against rules │
│       └── actions/*           ← label, archive               │
│                                                              │
│  ports               ← provider-agnostic interfaces          │
│       │                                                      │
│       ▼                                                      │
│  adapters/gmail      ← Gmail REST adapter (httpx)            │
│                                                              │
│  services/watch_renewal ← renews Gmail watch (6 days)        │
│  health/             ← /health and /health/live              │
└──────────────────────────────────────────────────────────────┘
```

## config.yaml Format

Rules are defined in `config.yaml`. Each rule has a `match` block and a list of `actions`:

```yaml
rules:
  # Label all emails from a domain
  - match:
      from: "@newsletter.com"
    actions:
      - type: label
        label: "Newsletters"

  # Label and archive emails matching a subject pattern
  - match:
      subject: "weekly digest"
    actions:
      - type: label
        label: "Digests"
      - type: archive
```

**Match fields:**

- `from` — matches against the sender's `From` header (case-insensitive substring match)
- `subject` — accepted in the file but **not matched yet** (HUG-125); a rule with only
  `subject` matches nothing

**Action types:**

- `label` — creates the label if needed and applies it to the email
- `archive` — removes the email from the inbox

## Engineering Documentation

- [Behavior baseline and accepted differences](docs/current-behavior.md)
- [Python migration and cutover plan](https://linear.app/huginn-and-muninn/document/python-migration-plan-and-cutover-gates-885f018b369c) (Linear)
- [Domain glossary](GLOSSARY.md)
- [Service setup guides](docs/guides/) (see [Setup guides](#setup-guides))
- [Architecture decisions and runbooks](https://linear.app/huginn-and-muninn/project/email-labler-590507632b34) (Linear project documents)

See the `project-docs` skill in `.agent/skills/` for what goes where (`.claude/skills` is a symlink to it).

## Production Deployment

Production deploys are handled by the GitHub Actions workflow in
`.github/workflows/deploy.yml`.

- Pushes to `main` deploy automatically after the CI workflow (`ci.yml`: lint, types,
  unit coverage, integration tests, image build and contract suite) passes. CI also
  publishes `ghcr.io/<owner>/email-labeler:sha-<commit>`.
- Manual deploys can be started from the workflow's `workflow_dispatch` trigger.
- Required GitHub Secrets are listed in `.github/workflows/README.md`.
- The workflow syncs the repo to `/opt/email-labler`, writes `.env` and
  `config.yaml` from secrets, runs `docker compose up -d --build`, and checks
  `https://${DOMAIN}/health`.

The droplet itself is set up by hand (Docker, deploy user, first TLS
certificate) until the Ansible/Terraform phases replace it; see
[docs/guides/production-server.md](docs/guides/production-server.md).

## Observability

Health and monitoring are layered so each failure mode has a distinct signal:

- **`GET /health`** — deep readiness check. Runs real dependency checks and returns
  `200` (healthy/degraded) or `503` (unhealthy) with a JSON per-check breakdown:
  - `gmail` — verifies Gmail API reachability and credential validity via
    `users.getProfile`.
  - `watch-renewal` — `Degraded` until the first renewal, then `Unhealthy` once the
    last successful renewal is older than `WatchRenewal__IntervalDays` +
    `WatchRenewal__HealthGraceHours` (defaults: 6 days + 12 hours).
- **`GET /health/live`** — liveness check. Runs no dependency checks, so it stays `200`
  whenever the process is serving HTTP. Used by the Docker `HEALTHCHECK` (and mirrored in
  `docker-compose.yml`) so a Gmail outage does not mark the container itself unhealthy.

### Alerting via Sentry (single service)

All external alerting is consolidated into one [Sentry](https://sentry.io) project (free
Developer plan: 1 uptime monitor + 1 cron monitor included). Setup steps are in
[docs/guides/sentry.md](docs/guides/sentry.md). Set the `SENTRY_DSN` secret to
enable it; when unset, Sentry is disabled (no-op), so local and CI runs need no account.

Sentry covers three failure modes:

- **Errors** — the SDK captures `Error`-level logs and unhandled exceptions as events with
  stack traces, surfacing failures in `EmailProcessor` / `WatchRenewalService` that were
  previously only written to stdout. No extra code beyond initialization.
- **Uptime** — create a Sentry **Uptime Monitor** (in the dashboard) pointing at
  `https://${DOMAIN}/health`. Sentry checks it from its own infrastructure every minute and
  alerts after 3 consecutive failures — catching a whole-server/container/nginx outage that
  no in-app check could report.
- **Watch renewal** — the renewal loop sends a Sentry **cron check-in** each cycle (`ok` on
  success, `error` on failure) under the monitor slug `gmail-watch-renewal`, upserting a
  schedule that matches the renewal cadence. If a check-in is missed, Sentry alerts — catching
  a silently stalled renewal loop that uptime checks would miss while the web app stays up.

> Note: detecting a full server outage fundamentally requires an observer *outside* the box,
> which is why uptime monitoring is external (Sentry-hosted) rather than in-app.
