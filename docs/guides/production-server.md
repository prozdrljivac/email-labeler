# Set up the production server

**Applies to:** the current droplet deployment (`.github/workflows/deploy.yml`, C# service) · **Last verified:** not yet run end to end (written 2026-12-15)

Production is one Ubuntu droplet running `docker compose` from `/opt/email-labler`: the app, nginx terminating TLS, and a certbot container. GitHub Actions syncs the repo there over SSH and restarts the stack on every push to `main`. This guide covers the one-time server setup the workflow assumes. It goes away when deployment moves to `asgard-infra` (HUG-122).

## Before you start

- A DigitalOcean droplet (or any Ubuntu host) with a public IP, and root SSH access to it.
- A domain whose DNS you control.
- Admin access to the GitHub repository, to add environment secrets.
- Gmail and Pub/Sub set up: [Gmail OAuth](gmail-oauth.md), [Pub/Sub](pubsub.md).

## Steps

### 1. Point the domain at the server

Create an `A` record for `<DOMAIN>` pointing at the droplet's IP. Wait until `dig +short <DOMAIN>` returns it; Let's Encrypt needs it in step 5.

### 2. Install Docker and open the firewall

On the droplet, install Docker Engine with the Compose plugin by following [Docker's Ubuntu instructions](https://docs.docker.com/engine/install/ubuntu/). Then allow SSH, HTTP and HTTPS:

```bash
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw enable
```

### 3. Create the deploy user

```bash
adduser --disabled-password --gecos "" deploy
usermod -aG docker deploy
mkdir -p /opt/email-labler && chown deploy:deploy /opt/email-labler
```

Membership of the `docker` group is effectively root on the host; keep this user's key only in GitHub secrets.

### 4. Create the deploy SSH key

On your own machine, generate a key (see also [.github/workflows/README.md](../../.github/workflows/README.md#ssh-key-format)):

```bash
ssh-keygen -t ed25519 -C "github-actions email-labler" -f email-labeler-deploy -N ""
```

`deploy` has no password, so install the public key through root:

```bash
ssh root@<DROPLET-IP> 'install -d -m 700 -o deploy -g deploy /home/deploy/.ssh && cat >> /home/deploy/.ssh/authorized_keys && chown deploy:deploy /home/deploy/.ssh/authorized_keys && chmod 600 /home/deploy/.ssh/authorized_keys' < email-labeler-deploy.pub
```

### 5. Issue the first TLS certificate

nginx will not start without a certificate, so issue the first one before the first deploy, with certbot answering the challenge itself on port 80:

```bash
docker run --rm -p 80:80 \
  -v email-labler_certbot-etc:/etc/letsencrypt \
  certbot/certbot certonly --standalone \
  -d <DOMAIN> --email <LETSENCRYPT-EMAIL> --agree-tos --no-eff-email
```

The volume name `email-labler_certbot-etc` matches what Compose uses for the `email-labler` project, so nginx finds the certificate. Compose warns that the volume "already exists but was not created by Docker Compose"; that is harmless.

### 6. Add the GitHub secrets

In **Settings → Environments → PROD**, add every secret listed in [.github/workflows/README.md](../../.github/workflows/README.md#required-secrets). `DROPLET_USER` is `deploy`, `DROPLET_SSH_KEY` is the private key from step 4, and `CONFIG_YAML` is the full contents of your production `config.yaml`.

### 7. Deploy

Run the **Deploy** workflow from the Actions tab (or push to `main`). It syncs the repo, writes `.env` and `config.yaml`, runs `docker compose up -d --build` and polls `https://<DOMAIN>/health`.

### 8. Switch certificate renewal to webroot

The certificate from step 5 is set to renew with the standalone method, which cannot work while nginx holds port 80. Once the stack is up, re-issue it once through nginx so renewals use the webroot:

```bash
cd /opt/email-labler
COMPOSE_PROJECT_NAME=email-labler docker compose run --rm --entrypoint certbot certbot \
  certonly --webroot -w /var/www/certbot -d <DOMAIN> \
  --email <LETSENCRYPT-EMAIL> --agree-tos --no-eff-email --force-renewal
COMPOSE_PROJECT_NAME=email-labler docker compose exec nginx nginx -s reload
```

From then on the `certbot` container runs `certbot renew` every 12 hours. nginx does not reload by itself after a renewal yet (see "TLS Certificate Renewal" in `TODO.md`), so reload it as above after the certificate renews, or at least every 60 days. `task cert:issue` has the same entrypoint problem and should not be used until that TODO is done.

### 9. Point Pub/Sub at production

Set the push endpoint to `https://<DOMAIN>/labler` ([Pub/Sub, step 4](pubsub.md#4-create-the-push-subscription)), and set up [Sentry](sentry.md) monitoring.

## Verify

- The Deploy workflow's health check step passes.
- `curl https://<DOMAIN>/health` shows `gmail` and `watch-renewal` as `Healthy`.
- `echo | openssl s_client -connect <DOMAIN>:443 -servername <DOMAIN> 2>/dev/null | openssl x509 -noout -issuer -enddate` shows a Let's Encrypt certificate and its expiry.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Step 5 fails with a connection or DNS error | DNS has not propagated, or port 80 is blocked or already in use on the droplet. |
| nginx keeps restarting: `cannot load certificate` | The certificate is missing from the `email-labler_certbot-etc` volume. Repeat step 5 with the stack stopped (`docker compose down`). |
| Deploy fails at SSH with `Host key verification failed` or `Permission denied` | Check `DROPLET_HOST`, `DROPLET_USER` and that the public key is in `~deploy/.ssh/authorized_keys`. |
| Deploy fails at `docker compose`: permission denied on the Docker socket | `deploy` is not in the `docker` group; repeat step 3 and reconnect. |
| Browser shows an expired certificate | Renewal succeeded but nginx was not reloaded; run the reload command in step 8. |
