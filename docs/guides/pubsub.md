# Set up Google Cloud Pub/Sub

**Applies to:** the Email Labeler service · **Last verified:** not yet run end to end (written 2026-12-22)

Gmail publishes mailbox changes to a Pub/Sub topic, and Pub/Sub pushes them to `https://<host>/webhook`. This guide produces three variables: `PUBSUB_TOPIC_NAME`, `PUBSUB_SERVICE_ACCOUNT_EMAIL` and `PUBSUB_AUDIENCE`.

## Before you start

- The Google Cloud project from [Gmail OAuth](gmail-oauth.md), with the Cloud Pub/Sub API enabled. The topic must be in the project that owns the OAuth client.
- The [gcloud CLI](https://docs.cloud.google.com/sdk/docs/install), signed in as an owner of the project.
- The public HTTPS address of the service.

## Steps

### 1. Set the names

```bash
export PROJECT_ID=<your-project-id>
export HOST=<host>
export AUDIENCE="https://$HOST/webhook"
export PUSH_ACCOUNT="email-labeler-push@$PROJECT_ID.iam.gserviceaccount.com"
gcloud config set project "$PROJECT_ID"
```

### 2. Create the topic and let Gmail publish to it

```bash
gcloud pubsub topics create gmail
gcloud pubsub topics add-iam-policy-binding gmail \
  --member="serviceAccount:gmail-api-push@system.gserviceaccount.com" \
  --role="roles/pubsub.publisher"
```

### 3. Create the account that signs the pushes

It needs no roles and no key. Pub/Sub's own service agent creates the tokens for it.

```bash
gcloud iam service-accounts create email-labeler-push --display-name="Email Labeler push"
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format="value(projectNumber)")
gcloud iam service-accounts add-iam-policy-binding "$PUSH_ACCOUNT" \
  --member="serviceAccount:service-$PROJECT_NUMBER@gcp-sa-pubsub.iam.gserviceaccount.com" \
  --role="roles/iam.serviceAccountTokenCreator"
```

### 4. Create the push subscription

```bash
gcloud pubsub subscriptions create email-labeler \
  --topic=gmail \
  --push-endpoint="https://$HOST/webhook" \
  --push-auth-service-account="$PUSH_ACCOUNT" \
  --push-auth-token-audience="$AUDIENCE" \
  --ack-deadline=60 \
  --min-retry-delay=10s \
  --max-retry-delay=600s \
  --expiration-period=never
```

To change an existing subscription, use `gcloud pubsub subscriptions update email-labeler` with the same options except `--topic`.

### 5. Set the variables

```dotenv
PUBSUB_TOPIC_NAME=projects/<your-project-id>/topics/gmail
PUBSUB_SERVICE_ACCOUNT_EMAIL=email-labeler-push@<your-project-id>.iam.gserviceaccount.com
PUBSUB_AUDIENCE=https://<host>/webhook
```

## Verify

1. Start the service. The log contains `Watch renewed until …`, and the `watch` check of `GET /health` is healthy.
2. Send an email that matches a rule. The log contains `Message …: label (rule …)`, and the label appears in Gmail.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `Watch renewal failed` with `HTTP 403` | Gmail may not publish to the topic: repeat step 2. An organization policy for domain-restricted sharing can also block that account. |
| `Watch renewal failed` with `HTTP 400` | Check `PUBSUB_TOPIC_NAME`. The topic must be in the project that owns the OAuth client. |
| `Push refused: wrong service account` | `PUBSUB_SERVICE_ACCOUNT_EMAIL` differs from the account in the subscription. |
| `Push refused: InvalidValue` | `PUBSUB_AUDIENCE` differs from the audience in the subscription, character by character, or the clock is wrong. |
| The watch is healthy, but no pushes arrive | Check that `https://<host>/webhook` answers `401` from outside, and the role of the service agent in step 3. |
