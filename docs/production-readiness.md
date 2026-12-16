# Production Readiness Plan

This project is being developed as a deployable application, not a chatbot sample. A capability is not production-ready until its implementation, automated tests, operational behavior, and deployment configuration are verified.

## Implemented foundation (not yet production-certified)
- LangGraph graph supports an injected durable PostgreSQL checkpointer.
- API lifespan initializes the async PostgreSQL checkpointer.
- Support cases are persisted to PostgreSQL after workflow completion.
- An audit event is appended for each investigated support case.
- Alembic migrations create support-case, audit-event, tenant, tenant-API-key and idempotency tables.
- Tenant-scoped API keys are authenticated using one-way SHA-256 digests; plaintext secrets are generated once and never persisted.
- API keys carry scopes and support expiry/revocation fields; disabled tenants and disabled/revoked/expired keys are rejected.
- Tenant-scoped administrative endpoints create, list, rotate and revoke API keys; they only grant scopes held by the caller, reject self-rotation/self-revocation, return plaintext secrets once, and audit lifecycle changes. Bootstrap keys receive the key-management scope so an operator can provision restricted keys.
- Authenticated tenant identity is derived from the API key, not a global tenant environment variable.
- LangGraph thread IDs are namespaced by tenant.
- Tenant-scoped idempotency records fingerprint request bodies, replay completed responses, reject mismatched-body key reuse and use expiring processing leases.
- Request IDs are propagated and structured logs include correlation context.
- Request validation rejects unknown fields and malformed customer IDs.
- CORS origins are explicitly configured.
- Docker Compose provides a local PostgreSQL-backed development environment.
- Container runs as a non-root user and applies migrations on startup.
- MCP server exposes two read-only synthetic lookup tools over stdio, binds tenant identity to process configuration, checks active tenant status and writes tool-call audit events.
- LangGraph investigation calls MCP through a FastMCP client. The client launches a dedicated tenant-bound stdio subprocess per request, applies a 20-second timeout, and closes the subprocess after use.
- PostgreSQL-backed MCP integration tests verify the stdio protocol, tool results, customer/transaction matching and audit events.
- Optional Gemini structured assessment is integrated through LangChain using a strict Pydantic schema (issue type, priority, confidence and summary).
- Gemini calls use a bounded timeout and configurable maximum of three attempts; provider initialization, timeout, provider and validation failures fall back to deterministic classification.
- Gemini is disabled by default and requires an explicit provider setting and API key.
- Model input treats customer text as untrusted data. Before external Gemini calls, common direct identifiers and credentials (email, phone, long numeric IDs/card-like sequences, bearer tokens and API-secret patterns) are redacted; content is JSON-encoded rather than relying on XML delimiter boundaries. Common prompt-injection markers are detected before provider initialization; matching requests are blocked from external Gemini calls and use deterministic classification. The signal is also included in the untrusted JSON framing for non-matching messages. Model output summaries are also PII-redacted.
- The model has no MCP tools; an application-owned allowlist selects read-only lookups, while sensitive refund and critical-priority escalation remain enforced by application code.
- A versioned deterministic evaluation corpus checks issue classification and escalation routing, with explicit accuracy, precision and recall metrics; it is a baseline harness, not a substitute for human-reviewed real-world evaluations.
- Provider selection and assessment metadata are included in the API response and case audit event.
- Unit tests cover deterministic classification, structured assessment, prompt-injection framing, provider timeout, retry exhaustion and disabled-provider behavior.
- Sensitive cases pause at a durable LangGraph `interrupt()` checkpoint and resume using `Command(resume=...)` after a reviewer decision.
- A tenant-scoped `support:review` permission protects the review endpoint; case ownership is checked against the authenticated tenant and a row lock prevents concurrent reviewer decisions.
- Reviewer decisions (`approve`, `decline`, `request_information`), notes, reviewer key identity and timestamps are persisted and audited. The original idempotent response is refreshed after review.
- A tenant-scoped, paginated reviewer queue lists cases awaiting human review or customer replies; supported page size is capped at 100.
- Cases can be assigned/unassigned to an active reviewer API key within the same tenant; assigned cases can only be decided by the assigned reviewer. Assignment changes are audited.
- Customer replies require a dedicated `support:customer:reply` scope and `Idempotency-Key`; replies are appended to the case and resume its tenant-namespaced LangGraph thread. Repeated identical requests replay the stored response, while key/body conflicts are rejected.
- Approval only authorizes the support response workflow; no payment, refund or wallet mutation is available.
- PostgreSQL RLS is enabled and forced on `support_cases`, `audit_events`, `idempotency_records` and `customer_memories`; policies compare `tenant_id` with transaction-local `app.tenant_id`.
- The API/MCP ORM connection uses a dedicated `NOSUPERUSER NOBYPASSRLS` runtime role; Alembic uses a separate privileged `MIGRATION_DATABASE_URL`.
- `tenants` and `tenant_api_keys` remain authentication/control-plane tables outside these RLS policies because API-key lookup happens before tenant identity is established; access is restricted to trusted backend code.
- Customer memory is stored separately from conversation/checkpoint history; writes require explicit consent and allowlisted non-sensitive categories.
- New LangGraph checkpoint and pending-write payloads use AES-256-GCM serialization when a keyring is configured; production startup fails without it, and key IDs support staged rotation. Legacy unencrypted checkpoint payloads are not retroactively encrypted; see `docs/checkpoint-encryption.md`.
- New memory values use AES-256-GCM envelope encryption; production data keys are generated and wrapped by AWS KMS with tenant/customer/key-bound encryption context. Local development requires an explicit local key; test mode uses a test-only key.
- Consent state is persisted per tenant/customer. Withdrawal blocks retrieval and writes, deletes existing memory in the same transaction, and is audited; reactivation requires a separate explicit consent endpoint.
- Customer-wide export and purge endpoints are tenant-scoped, separately authorized and audited. A bounded cleanup command physically removes expired rows and records per-customer audit events.
- Memory reads/writes/deletes are tenant- and customer-scoped in application queries, have dedicated API scopes, audit events and 1–90 day expiry filtering (30 days by default).
- The agent retrieves only unexpired memory matching the authenticated tenant and customer; it never auto-saves raw conversations or model-generated memory.

## Required before external production traffic

### Identity and access
- Add a dedicated administrator role and approval policy for high-impact key-management operations; the current `admin:keys:manage` scope is the first access-control layer.
- Add role-based permissions for support agents, reviewers and administrators.
- Replace shared synthetic fixtures with real tenant-filtered repositories; RLS now adds a database-enforced boundary for the existing tenant-owned tables.
- Add integration tests proving that disabled tenants and cross-tenant resource access are rejected.
- Add rate limits, abuse controls and authentication telemetry.
- Evaluate process pooling/managed MCP workers for scale; current per-request subprocess isolation prioritizes tenant separation over startup latency.

### Data and workflow durability
- Add lease heartbeats or another concurrency mechanism for workflows that may exceed the five-minute lease; add retention/cleanup for old idempotency records.
- Add reviewer workload balancing, automatic assignment and assignment-based queue filtering; assignment is currently manual.
- Re-encrypt legacy plaintext memory rows using the KMS migration runbook before external traffic; migration 0009 preserves old rows temporarily to avoid silent data loss.
- Validate review endpoint concurrency and checkpoint/database crash recovery under failure injection; the checkpoint update and relational DB transaction are not a single atomic transaction.
- Add RLS policies and tenant-context tests whenever new tenant-owned tables are introduced. The custom tenant GUC is a defense-in-depth boundary, not protection against arbitrary SQL execution under the application role.
- Complete legacy checkpoint inventory and a tested offline re-serialization or retention-based retirement before storing real customer data; checkpoint metadata columns, database logs and backups need separate protection. Automate key rotation and complete backup/restore drills.
- Schedule the implemented scripts.cleanup_expired_memory command every 15 minutes in the deployment platform.
- Move LangGraph checkpoint storage from the current privileged `CHECKPOINT_DB_URI` to a dedicated least-privilege role, then apply checkpoint-specific access controls, encryption and safe deserialization.
- Add database migration tests against empty and previously deployed schemas.
- Validate recovery when LangGraph checkpoints and application database commits diverge; current idempotency does not provide true exactly-once execution.

### Agent safety and evaluation
- Expand the initial versioned evaluation dataset to include reviewed production-like cases, multilingual messages, tool-selection correctness, model-vs-human labels, and confidence/calibration analysis. The checked-in corpus is a small deterministic baseline only.
- Measure model accuracy, deterministic-fallback quality, false escalations and missed escalations against an agreed baseline.
- Expand PII redaction coverage with a maintained detection library and jurisdiction-specific rules; current deterministic regexes are defense-in-depth, not a guarantee that all sensitive data is detected.
- Review Gemini data handling, retention, regional processing, contractual terms and account configuration before enabling it for any real customer data.
- Treat customer text, retrieved documents and tool output as untrusted data. Expand and validate prompt-injection detection against multilingual, obfuscated and indirect attacks; the current marker list is a narrow hard-block layer, not a comprehensive detector.
- Keep payment/refund execution outside the agent; require a separately authenticated approval service.
- Never expose secrets, internal prompts or other tenants' records to the model.

### Reliability and operations
- Add circuit breakers, provider concurrency limits, token/cost budgets and exponential backoff with jitter.
- Add traces, metrics, error reporting and model/tool audit events.
- Add load tests, failure-injection tests, dependency scanning, container scanning, secret scanning and SBOM generation.
- Deploy with TLS, managed secrets, private database networking, backups and alerts.
- Validate provider behavior under quota exhaustion and model retirement; free-tier quota/availability is not an operational SLO.

## Release gates
1. Unit and integration tests pass against real PostgreSQL, including concurrent idempotency requests, retries, lease recovery and RLS isolation tests run as a non-superuser, non-BYPASSRLS role.
2. Migrations apply cleanly to an empty database and a previous release.
3. Authorization tests prove tenant isolation and role enforcement.
4. Agent evaluations pass on a versioned adversarial and business-case dataset.
5. Human-review resume, duplicate decisions, cross-tenant review attempts and checkpoint/database divergence pass integration and failure-injection tests.
6. Load and failure-injection tests meet documented SLOs.
7. Staging passes end-to-end smoke tests and restore verification.

Until all gates are met, describe the repository as a production-oriented foundation, not a fully production-certified service.
