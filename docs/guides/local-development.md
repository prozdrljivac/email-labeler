# Receive real Gmail notifications locally (ngrok)

**Applies to:** local development · **Last verified:** not yet run end to end (written 2026-12-15)

Pub/Sub can only push to a public HTTPS URL. ngrok gives your machine one, so the app running locally receives real notifications from your mailbox.

## Before you start

- Gmail access and Pub/Sub set up: [Gmail OAuth](gmail-oauth.md) and [Pub/Sub](pubsub.md). Use a test mailbox or a test subscription if production already uses yours: one Pub/Sub subscription pushes to one URL.
- `.env` filled in (copy `.env.example`) and `config.yaml` with your rules (copy `config.example.yaml`).
- ngrok installed (`brew install ngrok/ngrok/ngrok`) and signed in once with `ngrok config add-authtoken <YOUR-NGROK-TOKEN>`.

## Steps

1. Start the app on port 5000 (it reads `.env` and `config.yaml` from the repo root):

   ```bash
   task sync
   task run
   ```

2. In a second terminal, open the tunnel:

   ```bash
   task ngrok
   ```

   Copy the `https://<random>.ngrok-free.app` forwarding URL.

3. Point the push subscription at it (see [Pub/Sub, step 4](pubsub.md#4-create-the-push-subscription)):

   ```bash
   gcloud pubsub subscriptions modify-push-config gmail-labeler-sub \
     --push-endpoint=https://<random>.ngrok-free.app/labler \
     --push-auth-service-account=gmail-labeler-push@<YOUR-PROJECT-ID>.iam.gserviceaccount.com \
     --push-auth-token-audience=https://<random>.ngrok-free.app/labler
   ```

   The free ngrok URL changes every time ngrok restarts, so repeat this step each session.

> Don't use `task docker:up` for this: it starts the production layout, whose nginx redirects to HTTPS and needs a Let's Encrypt certificate for `DOMAIN`. Tunnel straight to the app port as above.

## Verify

- `curl https://<random>.ngrok-free.app/health/live` returns `Healthy`.
- Send the mailbox an email that matches a rule. The app logs the notification and the action, and the ngrok inspector at <http://127.0.0.1:4040> shows `POST /labler` returning `200`.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| No requests reach ngrok | The subscription still points at an old URL; repeat step 3. |
| `POST /labler` returns `401` | The push subscription has no auth service account, or it differs from `PUBSUB_SERVICE_ACCOUNT_EMAIL`. |
| App exits at startup listing missing variables | Fill in `.env`; every Gmail and Pub/Sub variable is required. |
| Production stops receiving notifications | You pointed the production subscription at ngrok. Point it back at `https://<DOMAIN>/labler`. |
