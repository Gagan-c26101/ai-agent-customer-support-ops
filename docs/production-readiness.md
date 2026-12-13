# Production Readiness Plan

This project is being developed as a deployable application, not a chatbot sample. A capability is not production-ready until its implementation, automated tests, operational behavior, and deployment configuration are verified.

## Current foundation
- LangGraph graph supports an injected durable checkpointer.
- API lifespan initializes the PostgreSQL LangGraph checkpointer.
- PostgreSQL connectivity is exposed through a readiness probe.
- Support endpoint requires an API key.
- Request IDs are propagated and structured logs include correlation context.
- Request validation rejects unknown fields and malformed customer IDs.
- CORS origins are explicitly configured.
- Docker Compose provides a local PostgreSQL-backed development environment.
- CI runs lint and unit tests.

## Required before external production traffic

### Identity and access
- Replace the initial single service API key with tenant-scoped API keys or OIDC/JWT identity.
- Store only API-key hashes; support rotation, revocation, scopes, and audit trails.
- Add role-based permissions for support agents, reviewers, and administrators.
- Enforce tenant ownership in every query, graph thread, tool call, and audit record.

### Data and workflow durability
- Persist support cases and immutable audit events in PostgreSQL.
- Add Alembic migrations, retention policies, encryption, backups, and restore drills.
- Use durable LangGraph checkpoints with tenant-scoped thread identifiers.
- Implement idempotency keys for request retries and deduplicate webhook/event delivery.
- Add optimistic concurrency for human-review decisions.

### Agent safety
- Treat customer text, retrieved documents, and tool output as untrusted data.
- Use strict typed tool inputs and least-privilege tool permissions.
- Keep payment/refund execution outside the agent; require a separately authenticated approval service.
- Add prompt-injection tests, PII redaction, output validation, and policy checks.
- Never expose secrets, internal prompts, or other tenants' records to the model.

### Reliability and operations
- Add bounded retries with exponential backoff and jitter for transient provider failures.
- Add provider timeouts, circuit breakers, concurrency limits, and cost/token budgets.
- Add traces, metrics, error reporting, and model/tool audit events.
- Add load tests, dependency scanning, container scanning, secret scanning, and SBOM generation.
- Deploy with TLS, managed secrets, private database networking, backups, and alerts.

## Release gates
1. Unit and integration tests pass against real PostgreSQL.
2. Migrations apply cleanly to an empty database and a previous release.
3. Authorization tests prove tenant isolation and role enforcement.
4. Agent evals pass on a versioned adversarial and business-case dataset.
5. Load and failure-injection tests meet documented SLOs.
6. Staging passes end-to-end smoke tests and restore verification.

Until all gates are met, describe the repository as a production-oriented foundation, not a fully production-certified service.
