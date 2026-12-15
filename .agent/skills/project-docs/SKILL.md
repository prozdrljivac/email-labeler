---
name: project-docs
description: Decides where Email Labeler documentation lives and how to write it. Use before creating, moving or editing any document that is not tightly coupled to the code — ADRs / architecture decisions, setup or how-to guides (Gmail OAuth, Pub/Sub, GCP, ngrok, TLS), runbooks, design notes, research, meeting notes. These go to the Linear project, not the repo.
---

# Project documentation: repo vs. Linear

Email Labeler keeps only **code-coupled** documentation in the repository. Everything else lives as documents in the Linear project **email-labler** (`P-HUG-4`, team **Huginn & Muninn / HUG**):
https://linear.app/huginn-and-muninn/project/email-labler-590507632b34

## Decide where a doc goes

Ask: *must this text change in the same commit as the code it describes?*

**Yes → repository.** Keep it next to the code:
- `README.md`: what the service is, commands, env vars, config format, how to run and test
- `GLOSSARY.md`: domain language used in code and reviews
- `docs/current-behavior.md`: parity inventory, which tests depend on
- `docs/migration-plan.md`: phases and cutover gates
- Code comments, docstrings, `CLAUDE.md`, the `Taskfile.yml` descriptions

**No → Linear project document.** For example:
- Architecture Decision Records (ADRs)
- Setup and how-to guides (Gmail OAuth consent screen, minting refresh tokens, Pub/Sub topics and subscriptions, GCP IAM, DNS/TLS, ngrok)
- Runbooks and incident notes
- Design proposals, research, spikes, comparisons, meeting notes

If unsure, prefer Linear and link it from the repo.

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
| Guide | `Guide: <task>`, e.g. `Guide: Mint a Gmail refresh token` |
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

### Guide template

```markdown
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

## Existing Linear docs

- ADR-0001: Process mailbox history durably in one active replica
- ADR-0002: Build the Python service on FastAPI, uv, and a thin Gmail REST adapter

When you add a doc, use `list_documents` to see the current set rather than relying on this list.
