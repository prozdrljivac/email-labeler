---
name: project-docs
description: Decides where Email Labeler documentation lives and how to write it. Use before creating, moving or editing any document: ADRs / architecture decisions, setup or how-to guides (Gmail OAuth, Pub/Sub, GCP, Sentry, ngrok, TLS, deploy), runbooks, design notes, research, meeting notes. Guides for setting up a service the app uses go in the repo under docs/guides/; ADRs, runbooks and other docs not tied to the code go to the Linear project.
---

# Project documentation: repo vs. Linear

Email Labeler keeps **code-coupled** documentation and **setup guides for the services the app uses** in the repository. Everything else lives as documents in the Linear project **email-labler** (`P-HUG-4`, team **Huginn & Muninn / HUG**):
https://linear.app/huginn-and-muninn/project/email-labler-590507632b34

## Decide where a doc goes

Ask two questions:
1. *Must this text change in the same commit as the code it describes?*
2. *Is it a guide to setting up a service or piece of infrastructure the app depends on?*

**Yes to either → repository.** Keep it next to the code:
- `README.md`: what the service is, commands, env vars, config format, how to run and test
- `GLOSSARY.md`: domain language used in code and reviews
- `docs/current-behavior.md`: parity inventory, which tests depend on
- `docs/guides/`: setup and how-to guides for services the app uses (see below)
- `.github/workflows/README.md`: CI/CD secrets and deploy flow
- Code comments, docstrings, `CLAUDE.md`, the `Taskfile.yml` descriptions

**No to both → Linear project document.** For example:
- Architecture Decision Records (ADRs)
- Runbooks and incident notes
- Plans, phases and rollout or cutover gates (e.g. the Python migration plan)
- Design proposals, research, spikes, comparisons, meeting notes

If unsure about a non-guide doc, prefer Linear and link it from the repo.

## Setup guides in the repo

A setup guide tells someone how to set up, configure or re-create a service the app relies on: the Google Cloud project, Gmail OAuth client and consent screen, minting `GMAIL_REFRESH_TOKEN`, Pub/Sub topic, IAM and push subscription, Sentry monitors, ngrok, the droplet, DNS/TLS certificates, deploy keys and GitHub secrets.

1. **Search first.** Check `docs/guides/`, `README.md`, `.github/workflows/README.md` and `task setup:gmail` in `Taskfile.yml`. Extend an existing guide instead of writing a second one.
2. **One guide per service or task** at `docs/guides/<kebab-case-topic>.md`, e.g. `docs/guides/gmail-oauth.md`, `docs/guides/pubsub.md`. Use the guide template below, with a `# <Task>` heading.
3. **Link it** from the README's setup sections (and from `task setup:gmail` output when it is about Gmail or Pub/Sub). Keep the README to a short summary plus the link; don't duplicate the steps.
4. **Change it with the code.** When a change alters an env var, IAM role, endpoint path or other setup step, update the guide in the same commit.
5. Never put secrets, real tokens, project IDs or personal email addresses in a guide; use placeholders like `<YOUR-PROJECT-ID>`.

## How to write a Linear doc

Use the Linear MCP tools (`list_documents`, `save_document`).

1. **Search first.** `list_documents` with `projectId: "P-HUG-4"` and a `query`. Update an existing doc (`save_document` with `id`, prefer `patch`) instead of creating a duplicate.
2. **Create** with `save_document`, `project: "P-HUG-4"`, and a title that follows the conventions below.
3. **Link it.** Mention related issues by identifier (e.g. `HUG-120`) in the doc. When the repo needs to point at it, link the Linear URL. Do not copy the content into the repo.
4. **Do not write the document into the repository**, not even as a draft or fallback. If the Linear tools are unavailable or unauthenticated, stop and tell the user.

### Title conventions

| Kind | Title |
| --- | --- |
| ADR | `ADR-NNNN: <decision as a sentence>`. Take the next number after the highest existing `ADR-` doc in the project. |
| Runbook | `Runbook: <situation>`, e.g. `Runbook: Gmail credentials rejected` |
| Other | A plain descriptive title |

### ADR template

```markdown
**Status:** Proposed | Accepted | Superseded by ADR-NNNN

<The decision, stated in one or two paragraphs.>

## Considered options

<The alternatives and why they lost.>

## Consequences

<What becomes easier or harder; follow-up issues by identifier.>
```

Never renumber or delete an accepted ADR. To reverse one, write a new ADR and set the old one's status to `Superseded by ADR-NNNN`.

## Guide template (repo, `docs/guides/`)

```markdown
# <Task, e.g. Set up Gmail OAuth>

**Applies to:** <environment or version>  ·  **Last verified:** <date>

## Before you start
<Prerequisites and access needed.>

## Steps
1. ...

## Verify
<How to tell it worked.>

## Troubleshooting
<Common failures and fixes.>
```

## Existing docs

Setup guides in `docs/guides/` (listed in the README's "Setup guides" table; keep it in step):
- `gmail-oauth.md`: GCP project, consent screen, OAuth client, refresh token
- `pubsub.md`: topic, Gmail publisher grant, push service account and subscription
- `local-development.md`: local run plus ngrok
- `production-server.md`: droplet, deploy user and key, first TLS certificate, GitHub secrets, renewal
- `sentry.md`: DSN, uptime and cron monitors

`.github/workflows/README.md` keeps the list of deploy secrets; guides link to it rather than repeat it. `task setup:gmail` only points at the guides.

Linear documents:
- Python migration plan and cutover gates

- ADR-0001: Process mailbox history durably in one active replica
- ADR-0002: Build the Python service on FastAPI, uv, and a thin Gmail REST adapter

When you add a doc, use `list_documents` to see the current set rather than relying on this list.
