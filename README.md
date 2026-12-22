# Email Labeler

A single-user, self-hosted service that labels and archives incoming Gmail according to rules in a YAML file.

Gmail announces mailbox changes through Google Cloud Pub/Sub, Pub/Sub calls this service, and the service applies the matching rules through the Gmail API.

> The service is being rebuilt. The approved design is the "Spec: Email Labeler v1 (rebuild)" document in the [Linear project](https://linear.app/huginn-and-muninn/project/email-labler-590507632b34).

## Development

You need [uv](https://docs.astral.sh/uv/) and [Task](https://taskfile.dev/).

```bash
task sync
task hooks:install
task quality
```

Run `task --list` to see every task. `task run` starts the service with the variables from `.env`; copy `.env.example` to create it.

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

The service stops at startup and names the variable when a required one is missing or a value is invalid. An empty value counts as missing.

Setup guide: [Gmail OAuth](docs/guides/gmail-oauth.md).
