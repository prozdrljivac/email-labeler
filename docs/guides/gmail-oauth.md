# Set up Gmail API access (OAuth)

**Applies to:** both the C# and Python services · **Last verified:** not yet run end to end (written 2026-12-15)

The app acts as one Gmail user. It needs an OAuth client and a long-lived refresh token for that user, which it exchanges for access tokens at runtime. This guide produces four env vars: `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN` and `GMAIL_USER_EMAIL`.

## Before you start

- A Google account for the mailbox you want labeled.
- Access to the [Google Cloud console](https://console.cloud.google.com/) with permission to create a project (or an existing project you own).
- `uv` installed, to run the token-minting snippet below.

## Steps

### 1. Create the project and enable the APIs

1. Create a Google Cloud project, or pick an existing one. Note its project ID; [Pub/Sub](pubsub.md) uses it too.
2. In **APIs & Services → Library**, enable **Gmail API** and **Cloud Pub/Sub API**.

### 2. Configure the OAuth consent screen

1. Open **APIs & Services → OAuth consent screen** (Google Auth Platform).
2. User type: **External** (or **Internal** if the mailbox is in your Google Workspace organization).
3. Fill in the app name and support email. Add the scope `https://www.googleapis.com/auth/gmail.modify`.
4. Set the publishing status to **In production**.

> Do not leave the app in **Testing**. Refresh tokens issued to apps in Testing expire after about 7 days, and the service then fails with `invalid_grant` and logs `Gmail credentials rejected`. An unverified app in production shows a "Google hasn't verified this app" warning when you authorize; that is expected for a personal app and you can continue past it.

### 3. Create the OAuth client

1. **APIs & Services → Credentials → Create credentials → OAuth client ID**.
2. Application type: **Desktop app**.
3. Download the JSON file (`client_secret_<...>.json`). Keep it out of the repo.
4. The client ID and secret in it are `GMAIL_CLIENT_ID` and `GMAIL_CLIENT_SECRET`.

### 4. Mint the refresh token

Run this on a machine with a browser, from the folder holding the downloaded JSON file:

```bash
uv run --no-project --with google-auth-oauthlib python -c "from google_auth_oauthlib.flow import InstalledAppFlow; f = InstalledAppFlow.from_client_secrets_file('client_secret.json', scopes=['https://www.googleapis.com/auth/gmail.modify']); c = f.run_local_server(port=0, access_type='offline', prompt='consent'); print(c.refresh_token)"
```

Rename the file to `client_secret.json` first, or change the name in the command. Sign in as the mailbox user and approve the `gmail.modify` scope. The printed value is `GMAIL_REFRESH_TOKEN`.

`gmail.modify` covers everything the app does: reading messages and history, creating labels, modifying labels on messages and calling `users.watch`.

### 5. Set the env vars

In `.env` (local) or the GitHub `PROD` environment secrets (production, see [.github/workflows/README.md](../../.github/workflows/README.md)):

```dotenv
GMAIL_CLIENT_ID=<client-id>.apps.googleusercontent.com
GMAIL_CLIENT_SECRET=<client-secret>
GMAIL_REFRESH_TOKEN=<refresh-token>
GMAIL_USER_EMAIL=<mailbox-address>
```

Then set up [Pub/Sub](pubsub.md); the app also needs `PUBSUB_TOPIC_NAME` and `PUBSUB_SERVICE_ACCOUNT_EMAIL` to start.

## Verify

Start the app and call `GET /health`. The `gmail` check should be `Healthy` with the description "Gmail API reachable and credentials valid."

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `invalid_grant` / `Gmail credentials rejected` in logs, webhook returns `503` | The refresh token expired or was revoked. Check the consent screen is **In production**, mint a new token (step 4), update `GMAIL_REFRESH_TOKEN` and restart. |
| The minting command prints `None` | Google only returns a refresh token on first consent. The command forces consent with `prompt='consent'`; if it still prints `None`, remove the app at <https://myaccount.google.com/permissions> and run it again. |
| `403 insufficientPermissions` from Gmail | The token was minted with a narrower scope. Mint a new one with `gmail.modify`. |
| `/health` gmail check `Unhealthy` with a 4xx | Check `GMAIL_USER_EMAIL` matches the account you signed in with. |
