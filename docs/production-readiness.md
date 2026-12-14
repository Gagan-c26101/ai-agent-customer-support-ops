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
- Authenticated tenant identity is derived from the API key, not a global tenant environment variable.
- LangGraph thread IDs are namespaced by tenant.
- Tenant-scoped idempotency records fingerprint request bodies, replay completed responses, reject mismatched-body key reuse and use expiring processing leases.
- Request IDs are propagated and structured logs include correlation context.
- Request validation rejects unknown fields and malformed customer IDs.
- CORS origins are explicitly configured.
- Docker Compose provides a local PostgreSQL-backed development environment.
- Container runs as a non-root user and applies migrations on startup.
- MCP server exposes two read-only synthetic lookup tools over stdio, binds tenant identity to process configuration, checks active tenant status and writes tool-call audit events.
- LangGraph investigation calls those tools through a FastMCP client. The client launches a dedicated tenant-bound stdio subprocess per request, applies a 20-second timeout, and closes the subprocess after use.
- PostgreSQL-backed MCP integration tests verify the stdio protocol, tool results, customer/transaction matching and audit events.
- CI workflow starts PostgreSQL 16, applies Alembic migrations, runs Ruff and executes unit/integration tests. The latest recorded CI run for the foundation completed successfully.

## Required before external production traffic

### Identity and access
- Add an administrative key-management workflow for rotation, revocation and expiry without direct database access.
- Add role-based permissions for support agents, reviewers and administrators.
- Replace shared synthetic fixtures with tenant-filtered repositories and add database-enforced tenant isolation (e.g. PostgreSQL row-level security).
- Add integration tests proving that disabled tenants and cross-tenant resource access are rejected.
- Add rate limits, abuse controls and authentication telemetry.
- Evaluate process pooling/managed MCP workers for scale; current per-request subprocess isolation prioritizes tenant separation over startup latency.

### Data and workflow durability
- Add lease heartbeats or another concurrency mechanism for workflows that may exceed the five-minute lease; add retention/cleanup for old idempotency records.
- Add optimistic concurrency for human-review decisions.
- Add retention policies, encryption, backups and restore drills.
- Encrypt sensitive checkpoint data and restrict checkpoint deserialization to safe types.
- Add database migration tests against empty and previously deployed schemas.
- Validate recovery when LangGraph checkpoints and application database commits diverge; current idempotency does not provide true exactly-once execution.

### Agent safety
- Treat customer text, retrieved documents and tool output as untrusted data.
- Use strict typed tool inputs and least-privilege tool permissions.
- Keep payment/refund execution outside the agent; require a separately authenticated approval service.
- Add prompt-injection tests, PII redaction, output validation and policy checks.
- Never expose secrets, internal prompts or other tenants' records to the model.

### Reliability and operations
- Add bounded retries with exponential backoff and jitter for transient provider failures.
- Add provider timeouts, circuit breakers, concurrency limits and cost/token budgets.
- Add traces, metrics, error reporting and model/tool audit events.
- Add load tests, failure-injection tests, dependency scanning, container scanning, secret scanning and SBOM generation.
- Deploy with TLS, managed secrets, private database networking, backups and alerts.

## Release gates
1. Unit and integration tests pass against real PostgreSQL, including concurrent idempotency requests, retries, lease recovery and tenant isolation.
2. Migrations apply cleanly to an empty database and a previous release.
3. Authorization tests prove tenant isolation and role enforcement.
4. Agent evaluations pass on a versioned adversarial and business-case dataset.
5. Load and failure-injection tests meet documented SLOs.
6. Staging passes end-to-end smoke tests and restore verification.

Until all gates are met, describe the repository as a production-oriented foundation, not a fully production-certified service.
