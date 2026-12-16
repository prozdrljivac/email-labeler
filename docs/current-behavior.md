# Current C# Behavior

> The C# service has been removed from the repository; the Python service in `src/` is now the only implementation. This inventory stays as the behavior baseline the Python code and tests were built against. References below to C# files and tests point at history (`git log -- src/EmailLabeler`).

This document is the parity inventory for the Python migration. It describes observable behavior in the current code and tests; it does not treat README claims or historical implementation plans as proof.

## Product boundary

The service organizes one configured Gmail mailbox. Rules come from YAML, credentials and Google Cloud identifiers come from environment variables, and the supported Actions are applying a Gmail label and archiving an email.

## Processing flow

1. Gmail publishes a mailbox-change notification through Cloud Pub/Sub.
2. Pub/Sub sends an authenticated `POST /labler` request.
3. The service validates the bearer token and expected service-account email.
4. It decodes the base64 notification and reads its Gmail history ID.
5. It asks Gmail for messages added after its prior in-memory history cursor.
6. It fetches each discovered email, evaluates all Rules, and attempts all requested Actions.
7. It acknowledges the notification according to the outcomes described below.

A Mailbox Notification identifies a history position, not one email. One notification can therefore discover zero, one, or many message IDs.

## Configuration

### Environment

Startup requires non-empty values for:

- `GMAIL_CLIENT_ID`
- `GMAIL_CLIENT_SECRET`
- `GMAIL_REFRESH_TOKEN`
- `GMAIL_USER_EMAIL`
- `PUBSUB_TOPIC_NAME`
- `PUBSUB_SERVICE_ACCOUNT_EMAIL`

`SENTRY_DSN` is optional. Watch-renewal interval and grace settings have defaults.

The README environment table currently omits `PUBSUB_TOPIC_NAME`; this is a documentation defect.

### Rules

`config.yaml` must contain at least one Rule. Every Rule must contain at least one Action. A label Action must have a non-empty label name.

The application enables file reload and resolves a fresh Rules snapshot during each Webhook request. Editing `config.yaml` is picked up by the next request without a restart (`RulesConfigDiWiringTests.AddRulesConfig_WithReloadingYamlFile_NewSnapshotSeesEditedRules`). Reloaded content is not re-validated by the startup validator.

## Rule evaluation

- Only the sender (`from`) Condition is implemented.
- Matching is a case-insensitive substring comparison against the complete `From` header.
- A missing sender Condition never matches.
- Rules are evaluated in configuration order.
- Every matching Rule contributes all of its Actions in configuration order.
- Equivalent Actions requested by multiple Rules are not deduplicated.
- The email model contains a subject, but subject matching is not implemented.

The README advertises subject matching. This is intended product behavior, not current runtime behavior.

## Actions

### Label

The service lists Gmail labels case-insensitively, creates the requested label when absent, caches its ID in memory, and applies it to the message. The cache is lost at restart.

### Archive

The service removes Gmail's `INBOX` label from the message.

### Failure isolation

An Action exception is logged and later Actions continue. The processor does not report Action failure to the Webhook handler, so the request can still return success.

If a message disappears before it is fetched, processing logs that outcome and performs no Actions.

## Webhook contract

- Route: `POST /labler`
- Missing, malformed, or rejected bearer credentials: `401`
- Invalid base64 or invalid decoded JSON: `400`
- Valid notification with no discovered email: `200`
- Gmail authentication failure while obtaining history or fetching an email: `503`
- Most individual message-processing failures: logged and skipped, followed by `200`
- Successful processing: `200`

The token validator verifies Google's signature and compares the token email claim with the configured service-account email. Audience validation is not explicit in application code and needs a dedicated security review.

## Gmail history state

The Gmail watch response seeds an in-memory history cursor if one is not already present. History calls start from that cursor, traverse all pages, collect distinct added-message IDs, and advance the cursor to the notification's history ID.

Current limitations:

- the cursor is lost at process restart;
- the cursor advances before discovered emails complete processing;
- concurrent Webhooks can overlap processing;
- stale Gmail history produces a warning, advances to the notification position, and returns no messages;
- failures after cursor advancement can lose work rather than trigger safe replay.

## Watch renewal

A background service renews the Gmail watch immediately after startup and then at the configured interval, defaulting to six days. Success records an in-memory timestamp and sends a successful Sentry check-in. Failure is logged, sends a failed check-in, and does not stop later renewal attempts.

## Health and observability

- `GET /health/live` performs no dependency checks and returns `200` with `text/plain` body `Healthy` while the process serves HTTP.
- `GET /health` checks Gmail connectivity and watch-renewal freshness.
- No successful watch renewal yet is reported as degraded.
- A renewal older than interval plus grace is unhealthy.
- Unhealthy checks produce `503`; healthy or degraded status produces `200`.
- The detailed response is `application/json`: `{"status", "totalDurationMs", "checks": [{"name", "status", "description", "error"}]}`. Status values are `Healthy`, `Degraded`, `Unhealthy`; `error` is `null` when no exception occurred. Check names are `gmail` and `watch-renewal` (covered by `HealthEndpointTests`).
- Console logs are structured JSON.
- Sentry is disabled when no DSN is configured.

Current logs can include message IDs and full sender addresses. This conflicts with the agreed data-minimization policy and is a known defect.

## Parity classification

### Must preserve at the parity checkpoint

- Required startup configuration and actionable validation failures
- Sender substring matching and ordered all-match Rule evaluation
- Label creation/application and archiving
- Temporary `/labler` compatibility route
- Authenticated Pub/Sub ingestion
- Gmail history pagination and distinct message discovery
- Watch renewal and freshness reporting
- Existing liveness and diagnostic health behavior
- Structured logs and optional Sentry integration
- Observable success and failure responses unless explicitly classified below

### Known defects or intended post-parity improvements

- Subject matching promised but not implemented
- Ambiguous sender substring matching
- Rules with no Conditions not rejected during validation
- Duplicate equivalent Actions
- In-memory cursor and premature cursor advancement
- Unsafe concurrent history processing
- Inconsistent retry behavior after message or Action failure
- Potential poison-message retries for permanently malformed input
- PII in logs and monitoring events
- Misspelled `/labler` path
- Missing explicit readiness endpoint
- Missing README entry for `PUBSUB_TOPIC_NAME`

### Intentionally replaced during migration

- Repository-owned production deployment becomes immutable image publication plus an `asgard-infra` runtime contract.
- The Python implementation may use different internal modules and composition mechanisms.
- `/webhook` becomes canonical after a compatibility period.
- Durable SQLite state and serialized processing replace the in-memory cursor after parity.

## Python port: accepted differences

Recorded during the port; each is intentional or does not affect a known consumer.

- **Auth before body parsing.** C# binds the Pub/Sub envelope before the bearer-token filter, so an unauthenticated malformed body gets `400`. Python checks the token first and returns `401`.
- **Malformed envelopes.** A body without `message.data` returns `400` in Python; C# can fail with `500` when `message` is missing.
- **Config key case.** `config.yaml` keys must be lowercase (`rules`, `match`, `from`, `actions`, `type`, `label`). C# bound them case-insensitively and ignored unknown keys (such as `subject`); Python refuses to start on a wrongly cased or unknown key.
- **Log shape.** Python logs use the same JSON keys (`Timestamp`, `EventId`, `LogLevel`, `Category`, `Message`, `Exception`), but they have no `State` object, `EventId` is always `0`, and exceptions are Python tracebacks. Uvicorn access logs replace ASP.NET hosting logs.
- **Health `error` text.** The `error` field holds the Python exception message, which is worded differently from `GoogleApiException`.
- **Broken rules on reload.** If an edited `config.yaml` no longer parses, Python keeps serving the previous Rules snapshot.

Parity evidence:

- Unit and WireMock integration suites mirror the C# suites scenario for scenario (`python/tests`).
- The black-box contract suite (`python/tests/contract`) passes against both the C# and Python containers. It covers liveness, the `/health` contract, and `401` responses. Authenticated processing cannot be exercised black-box because both builds verify real Google-signed tokens.

## Open characterization work

- Test duplicate and out-of-order Mailbox Notifications.
- Determine the token audience required by the deployed Pub/Sub subscription.
- Exercise cancellation and shutdown during Action execution and watch renewal.
- Confirm Pub/Sub retry and dead-letter configuration in the real GCP environment.
