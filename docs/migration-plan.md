# Python Migration Plan

Email Labeler will move from C#/.NET to Python without combining the language migration with unverified product changes. The C# service remains the production implementation until the Python service satisfies the cutover gates below.

## Principles

- Preserve externally observable behavior before improving it.
- Treat tests and observed runtime behavior as the parity baseline.
- Record disagreements among runtime behavior, tests, and documentation.
- Preserve contracts, not the internal shape of the .NET implementation.
- Keep incomplete Python work incapable of replacing production accidentally.
- Prefer isolated, reversible cutover steps.

## Phases

1. **Characterize**: document current behavior, contradictions, failure modes, and external contracts.
2. **Build the core**: implement typed configuration, Rules, Conditions, Actions, and processing orchestration.
3. **Integrate**: implement the authenticated Webhook, Gmail adapter, watch renewal, and health endpoints.
4. **Prove parity**: run shared contract scenarios against the C# and Python services where practical.
5. **Improve reliability**: add durable History Position storage, serialized processing, retry classification, and idempotency tests.
6. **Package**: publish immutable `linux/amd64` images to GHCR with automated quality and security checks.
7. **Validate**: deploy through `asgard-infra` using isolated Gmail and Pub/Sub resources.
8. **Cut over**: verify real labeling, archiving, health reporting, watch renewal, rollback, and production operation.
9. **Retire**: remove C# and legacy deployment assets only after the rollback window closes.
10. **Evolve**: introduce subject Conditions and explicit Match Operators through a versioned configuration change.

## Status

| Phase | State |
| --- | --- |
| 1. Characterize | Done. Live reload and the health contracts are now covered by tests; remaining items are listed in `current-behavior.md`. |
| 2. Build the core | Done (`python/src/email_labeler`). |
| 3. Integrate | Done: Webhook, Gmail adapter, watch renewal, health, logging, Sentry. |
| 4. Prove parity | Done for in-process suites and unauthenticated black-box scenarios; see "Python port: accepted differences". |
| 6. Package | Workflow `.github/workflows/python.yml` builds `linux/amd64`, runs the contract suite on the image, and publishes `sha-<commit>` tags to GHCR on `main`. |
| 5, 7–10 | Not started. |

## Cutover gates

The Python service may replace C# only when:

- the parity inventory contains no unexplained differences;
- unit, integration, contract, and container tests pass;
- invalid configuration prevents startup with actionable errors;
- authentication and email-data privacy controls are verified;
- the image runs on the production architecture;
- non-production deployment has exercised normal processing and expected failures;
- durable history processing survives restart and duplicate delivery tests;
- liveness, readiness, diagnostics, logs, and Sentry signals behave as documented;
- rollback to the prior C# image has been rehearsed;
- application and infrastructure documentation agree on the runtime contract.

## Product boundary

The migration targets one self-hosted Gmail mailbox, one active application replica, YAML-managed Rules, and label/archive Actions. A web UI, multiple users, multiple email providers, and horizontal scaling are outside this migration.
