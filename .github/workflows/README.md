# Deployment Workflow

`deploy.yml` deploys production from `main` and can also be run manually with
`workflow_dispatch`.

## Required Secrets

| Secret | Purpose |
| --- | --- |
| `DROPLET_HOST` | Public host or IP address for the production droplet. |
| `DROPLET_USER` | SSH user with write access to `/opt/email-labler` and Docker permissions. |
| `DROPLET_SSH_KEY` | Private SSH key for the deploy user. |
| `DOMAIN` | Production domain used by the post-deploy health check. |
| `LETSENCRYPT_EMAIL` | Contact email for certificate automation. Kept in the inventory for Phase 3. |
| `GMAIL_CLIENT_ID` | Gmail OAuth client ID. |
| `GMAIL_CLIENT_SECRET` | Gmail OAuth client secret. |
| `GMAIL_REFRESH_TOKEN` | Gmail OAuth refresh token. |
| `GMAIL_USER_EMAIL` | Gmail mailbox address being watched. |
| `PUBSUB_SERVICE_ACCOUNT_EMAIL` | Pub/Sub push service account email expected in OIDC tokens. |
| `PUBSUB_TOPIC_NAME` | Gmail watch Pub/Sub topic name. |
| `CONFIG_YAML` | Full production `config.yaml` contents. |
| `SENTRY_DSN` | _Optional._ Sentry project DSN. When set, enables error tracking and the watch-renewal cron check-in; if unset, Sentry is disabled (no-op). |

## SSH Key Format

`DROPLET_SSH_KEY` must be an unencrypted private key for the deploy user. The
workflow accepts either raw multiline key text or a base64-encoded key.

To generate a dedicated deploy key:

```bash
ssh-keygen -t ed25519 -C "github-actions email-labler" -f email-labeler-deploy -N ""
```

Add `email-labeler-deploy.pub` to the droplet deploy user's
`~/.ssh/authorized_keys`.

For the GitHub environment secret, prefer a single-line base64 value:

```bash
base64 -i email-labeler-deploy | pbcopy
```

Paste that value into the `PROD` environment secret named `DROPLET_SSH_KEY`.

## Flow

1. Run `ci.yml` as a reusable workflow (it also runs on every pull request). Its jobs `lint`, `format`, `typecheck`, `unit-tests` and `integration` run in parallel:
   - ruff lint and format check, mypy strict, unit tests with the 65% coverage gate
   - WireMock integration tests
   - build the `linux/amd64` image, run the contract suite against it, check that it
     refuses to start without configuration, and publish
     `ghcr.io/<owner>/email-labeler:sha-<commit>`
2. Start the `deploy` job only after CI passes.
4. Configure SSH from `DROPLET_SSH_KEY`.
5. Sync the repo to `/opt/email-labler` with `rsync`.
6. Render `.env` and `config.yaml` from GitHub Secrets.
7. Run `docker compose up -d --build` on the droplet.
8. Poll `https://${DOMAIN}/health` for up to 60 seconds.

Deployments are serialized with the `deploy-prod` concurrency group, so two
production deploys never run at the same time.
