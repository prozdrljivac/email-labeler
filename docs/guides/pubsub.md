# Set up Gmail push notifications (Pub/Sub)

**Applies to:** both the C# and Python services · **Last verified:** not yet run end to end (written 2026-12-15)

Gmail publishes a Mailbox Notification to a Pub/Sub topic whenever the mailbox changes. A push subscription forwards each notification to `POST /labler` with a Google-signed OIDC token, which the app checks. This guide produces `PUBSUB_TOPIC_NAME` and `PUBSUB_SERVICE_ACCOUNT_EMAIL`.

The app calls `users.watch` itself at startup and then every `WatchRenewal__IntervalDays` (default 6), so there is no watch to set up by hand.

## Before you start

- The Google Cloud project from [Gmail OAuth setup](gmail-oauth.md), with the Pub/Sub API enabled.
- The [gcloud CLI](https://cloud.google.com/sdk/docs/install), signed in with `gcloud auth login`, and the project selected:

  ```bash
  gcloud config set project <YOUR-PROJECT-ID>
  ```

- The public HTTPS URL the app will be reachable at: your production domain, or an ngrok URL for [local development](local-development.md).

## Steps

### 1. Create the topic

```bash
gcloud pubsub topics create gmail-labeler
```

`PUBSUB_TOPIC_NAME` is the full name: `projects/<YOUR-PROJECT-ID>/topics/gmail-labeler`.

### 2. Let Gmail publish to it

```bash
gcloud pubsub topics add-iam-policy-binding gmail-labeler \
  --member=serviceAccount:gmail-api-push@system.gserviceaccount.com \
  --role=roles/pubsub.publisher
```

If your organization enforces domain-restricted sharing, this binding is refused. An org admin has to allow it for this project.

### 3. Create the push service account

The push subscription signs its requests as this account, and the app accepts only tokens whose `email` claim matches `PUBSUB_SERVICE_ACCOUNT_EMAIL`.

```bash
gcloud iam service-accounts create gmail-labeler-push \
  --display-name="Email Labeler Pub/Sub push"
```

`PUBSUB_SERVICE_ACCOUNT_EMAIL` is `gmail-labeler-push@<YOUR-PROJECT-ID>.iam.gserviceaccount.com`.

Projects created before 8 April 2021 also need to let the Pub/Sub service agent mint tokens for it:

```bash
gcloud iam service-accounts add-iam-policy-binding \
  gmail-labeler-push@<YOUR-PROJECT-ID>.iam.gserviceaccount.com \
  --member=serviceAccount:service-<PROJECT-NUMBER>@gcp-sa-pubsub.iam.gserviceaccount.com \
  --role=roles/iam.serviceAccountTokenCreator
```

### 4. Create the push subscription

```bash
gcloud pubsub subscriptions create gmail-labeler-sub \
  --topic=gmail-labeler \
  --push-endpoint=https://<YOUR-HOST>/labler \
  --push-auth-service-account=gmail-labeler-push@<YOUR-PROJECT-ID>.iam.gserviceaccount.com \
  --push-auth-token-audience=https://<YOUR-HOST>/labler
```

The path is `/labler` (sic), kept for parity. The app does not check the token audience yet (tracked in HUG-121); setting it to the endpoint URL now means nothing has to change when it does.

To move the endpoint later (for example to a new ngrok URL):

```bash
gcloud pubsub subscriptions modify-push-config gmail-labeler-sub \
  --push-endpoint=https://<NEW-HOST>/labler \
  --push-auth-service-account=gmail-labeler-push@<YOUR-PROJECT-ID>.iam.gserviceaccount.com \
  --push-auth-token-audience=https://<NEW-HOST>/labler
```

### 5. Set the env vars

```dotenv
PUBSUB_TOPIC_NAME=projects/<YOUR-PROJECT-ID>/topics/gmail-labeler
PUBSUB_SERVICE_ACCOUNT_EMAIL=gmail-labeler-push@<YOUR-PROJECT-ID>.iam.gserviceaccount.com
```

## Verify

1. Start the app. Within a few seconds `GET /health` should show `watch-renewal` as `Healthy` (it is `Degraded` until the first successful `users.watch`).
2. Send the mailbox an email that matches a rule in `config.yaml`. The app logs the notification and the label or archive action, and Pub/Sub shows the delivery as acknowledged in the subscription's metrics.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Watch renewal fails with `403` / "User not authorized to perform this action" | Step 2 is missing: Gmail cannot publish to the topic. |
| Watch renewal fails with "Invalid topicName" | `PUBSUB_TOPIC_NAME` must be the full `projects/.../topics/...` name, in the same project as the OAuth client. |
| Webhook returns `401` | The push subscription has no auth service account, or `PUBSUB_SERVICE_ACCOUNT_EMAIL` does not match it. |
| Notifications stop after a few days | The watch expired: check the `watch-renewal` health check and the Sentry `gmail-watch-renewal` cron monitor ([Sentry](sentry.md)). |
| Pub/Sub keeps retrying deliveries | The endpoint is unreachable or returns non-2xx. Check the URL in step 4 and that HTTPS works from outside. |
