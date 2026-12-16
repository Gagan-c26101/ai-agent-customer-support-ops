# AgentOps AI — LangGraph Customer Support Operations

AgentOps AI is a production-oriented customer-support operations platform built around **LangGraph**. It investigates support requests through controlled business tools, routes sensitive cases to human review, and maintains durable workflow state.

> **Status:** production foundation in active development. This release is not approved for real customer data or external production traffic. See [Production Readiness](docs/production-readiness.md).

## Architecture

- **Agent orchestration:** LangGraph state graph with conditional routing.
- **Structured reasoning:** optional Gemini assessment using a strict Pydantic schema for issue type, priority, confidence and summary.
- **Resilience:** provider calls have a configurable timeout, at most three attempts, and a deterministic fallback. Gemini is disabled by default.
- **Tool control:** the application selects from an explicit read-only MCP allowlist. The model has no tool handles and cannot choose tenant identity or invoke payment mutations.
- **Durable workflow state:** PostgreSQL-backed LangGraph checkpointer; sensitive cases pause with `interrupt()` and resume with an authenticated reviewer `Command`.
- **Backend:** FastAPI, Pydantic, Python 3.11+.
- **Data layer:** PostgreSQL persistence for support cases, reviewer decisions, tenant identities, API keys, consented customer memory, audit events and tenant-scoped idempotency records.
- **Security:** tenant-scoped API keys; SHA-256 digests at rest; scope-based authorization; key revocation and expiry fields; explicit consent and bounded retention for customer memory; forced PostgreSQL RLS on operational tenant data; dedicated non-superuser runtime DB role; strict request validation; explicit CORS allowlist. Tenant/key registry tables remain restricted control-plane data.
- **MCP integration:** dedicated FastMCP stdio subprocess per request, bound to authenticated tenant identity; tool calls are audited and read-only.
- **Operations:** structured logs, request correlation IDs, health/readiness probes, Docker Compose and GitHub Actions CI.
- **Current data:** synthetic customer and transaction fixtures only.

## Workflow

```mermaid
flowchart TD
  A[Support request] --> B[Authenticate tenant API key]
  B --> C[Structured assessment: Gemini or deterministic]
  C --> D[Application-owned tool allowlist]
  D --> E[Read-only MCP lookups]
  E --> F[Diagnose]
  F --> G{Sensitive or critical?}
  G -- Yes --> H[Pause at human review checkpoint]
  G -- No --> I[Draft response]
  H --> K[Reviewer authenticates and decides]
  K --> I
  I --> J[Persist case, response and audit event]
```

## Configure Gemini (optional)

The default configuration uses deterministic classification and requires no model API key. To enable Gemini, create a Gemini API key in Google AI Studio, then set these values in your local `.env`:

```dotenv
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_api_key
GEMINI_MODEL=gemini-2.5-flash
LLM_TIMEOUT_SECONDS=12
LLM_MAX_ATTEMPTS=2
```

Never commit `.env` or a real API key. Docker Compose passes these values into the API container. The API response includes `model_provider`, `priority`, `confidence` and `case_summary`.

Gemini receives the support message when enabled. Do not send real customer data until privacy, retention, regional processing, contractual and security requirements have been reviewed. Free-tier availability and quotas can change; it is suitable for development evaluation, not a production availability guarantee.

The model only returns a validated assessment. It cannot call MCP tools, decide tenant identity, issue refunds, alter wallets, or override mandatory human-review rules. Customer text is explicitly treated as untrusted input. If the provider is disabled, times out, returns invalid data, or exhausts its bounded attempts, the deterministic classifier is used.

## Run locally

Requires Docker and Docker Compose.

```bash
cp .env.example .env
docker compose up --build
```

On a fresh local database volume, Compose creates a restricted `agentops_app` role for API/MCP application-table access. The database owner is still used for Alembic migrations and LangGraph checkpoint initialization; checkpoint-role isolation remains a production hardening task. If you already have an older `postgres_data` volume, recreate it once with `docker compose down -v` before starting this RLS-enabled setup (this deletes local database data). Create a local tenant and API key. The plaintext key is printed once; keep it private.

```bash
docker compose exec api python -m scripts.create_tenant_key --tenant local-dev --name "Local Development"
```

Use the printed key in the API request:

```bash
curl -X POST http://localhost:8000/api/v1/support/investigate \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: ak_<prefix>.<secret>' \
  -H 'Idempotency-Key: local-support-case-0001' \
  -d '{
    "customer_id": "cus_1001",
    "message": "My payment was debited but my order is pending. txn_1001",
    "channel": "live_chat"
  }'
```

API docs: http://localhost:8000/docs

Health endpoints:
- GET /health/live
- GET /health/ready

The support endpoint requires a tenant-scoped key with the `support:investigate` scope and an `Idempotency-Key` header. Reuse the same key for retries of the same request; a different body with the same key returns HTTP 409. A completed request replays its original response. A concurrent request is rejected while the first is processing. Expired processing leases can be reclaimed after a worker crash. API-key secrets are never stored in plaintext. Keys can be created, listed, rotated and revoked through the tenant-scoped administrative API. The plaintext secret is returned only at creation/rotation and cannot be retrieved later. Bootstrap-created keys include the `admin:keys:manage` scope; create restricted operational keys for application integrations and keep the administrator key offline.


### Administrative API-key lifecycle

All endpoints below require a tenant API key with the `admin:keys:manage` scope. The authenticated tenant is derived from that key; callers cannot select another tenant.

- `POST /api/v1/admin/api-keys` — create a key with explicit scopes and an expiry of 1–365 days (90 by default).
- `GET /api/v1/admin/api-keys` — list key metadata for the current tenant. Secret hashes are never returned.
- `POST /api/v1/admin/api-keys/{key_id}/rotate` — atomically revoke an active key and create a replacement with the same scopes and expiry.
- `POST /api/v1/admin/api-keys/{key_id}/revoke` — revoke a key immediately.

A key administrator can only grant scopes already present on its own key. Self-revocation and self-rotation are rejected to reduce accidental administrator lockout. Create a second administrator key before rotating or revoking an existing administrator key. Creation and lifecycle changes write audit events. Store the returned plaintext secret securely; it is shown once.

### Human review and resume

Sensitive cases (refund/duplicate-charge requests, critical-priority cases, and successful payments whose orders remain pending) pause at a durable LangGraph checkpoint. The investigation response returns a `case_id`, `status: awaiting_human_review`, and `needs_human_review: true`. It does not generate a final customer reply before review.

A reviewer must authenticate with a tenant key that has the `support:review` scope. Bootstrap-created local keys include both `support:investigate` and `support:review`; production deployments should issue separate reviewer keys and restrict them to authorized staff.

Resume a paused case:

```bash
curl -X POST http://localhost:8000/api/v1/support/cases/<CASE_UUID>/review \\
  -H 'Content-Type: application/json' \\
  -H 'X-API-Key: <REVIEWER_API_KEY>' \\
  -d '{"decision":"approve","note":"Evidence checked; approve the support response."}'
```

Allowed decisions are `approve`, `decline`, and `request_information`. The reviewer identity, decision, timestamp and note are persisted with an audit event. The original idempotent response cache is refreshed after review. A second review attempt receives HTTP 409. Approval authorizes only the support-response workflow; it never triggers a refund, payment, or wallet mutation. `request_information` marks the case `awaiting_customer`.

Reviewer operations:
- `GET /api/v1/support/reviews?status_filter=awaiting_human_review&limit=50&offset=0` lists the authenticated tenant's pending review cases. Use `status_filter=awaiting_customer` for cases waiting on customers, or `all` for both queues. Maximum page size is 100.
- `PUT /api/v1/support/cases/<CASE_UUID>/assignment` accepts `{"reviewer_key_id":"<UUID>"}` to assign a pending case, or `{"reviewer_key_id":null}` to unassign it. The target must be an active reviewer key in the same tenant. Once assigned, only that reviewer key can submit the review decision.
- `POST /api/v1/support/cases/<CASE_UUID>/customer-reply` accepts `{"message":"..."}` and requires `support:customer:reply` plus an `Idempotency-Key` header. It appends the reply to the case, resumes the same tenant-namespaced LangGraph thread, updates the case, and audits the event. Reusing the same key and body replays the saved response; reusing it with a different body returns HTTP 409.

Bootstrap keys include the customer-reply scope. For production, issue it only to the authenticated customer channel/service, not ordinary reviewers. Assignment changes are audited. The queue does not yet implement workload balancing or automatic assignment.

## Customer memory privacy and lifecycle

Customer memory values are encrypted before database persistence. Production uses AWS KMS envelope encryption (AES-256 data keys, AES-256-GCM payload encryption, and tenant/customer/memory-key encryption context). Configure AWS_REGION and MEMORY_KMS_KEY_ID, and grant the runtime IAM role only kms:GenerateDataKey and kms:Decrypt on that key. Local development requires an explicit MEMORY_LOCAL_ENCRYPTION_KEY; never use local mode in production. Test mode uses a test-only key.

- GET /api/v1/customers/{customer_id}/memory/export — export active memory; requires support:memory:export.
- POST /api/v1/customers/{customer_id}/memory/consent — explicitly grant or re-grant consent; requires support:memory:consent.
- POST /api/v1/customers/{customer_id}/memory/consent/withdraw — withdraw consent and atomically delete current memory; reads and writes remain blocked until fresh consent.
- DELETE /api/v1/customers/{customer_id}/memory — permanently purge all memory items; requires support:memory:purge.
- Run python -m scripts.cleanup_expired_memory every 15 minutes in the deployment scheduler to physically remove expired rows.

New writes never persist plaintext values. Migration 0009 preserves pre-existing plaintext rows for a controlled migration window; do not onboard real customer data until all legacy rows have been re-encrypted. Follow docs/customer-memory-encryption.md before production. The local key is not a substitute for KMS.

## Agent safety and evaluation

Customer text is always treated as untrusted data. Before optional Gemini assessment, the service redacts common email, phone, long numeric identifier/card-like sequences, bearer tokens and API-secret patterns. The sanitized text is JSON-encoded for classification; common prompt-injection phrases are detected as a signal but cannot grant tool access or change application policy. The model receives no tools. Its returned summary is PII-redacted again. Deterministic rules own transaction extraction, read-only MCP tool selection and human-review routing.

Run the deterministic baseline evaluation suite with `pytest tests/test_agent_evaluation.py -q`. It reports classification accuracy and escalation precision/recall against a versioned small fixture corpus. This is a regression baseline, not a statistically representative production evaluation. Regex-based PII handling is defense-in-depth and must be supplemented with reviewed data governance and stronger detection before real customer data is sent to an external provider.

## MCP tools

The MCP server uses stdio and is deliberately not exposed as an unauthenticated HTTP endpoint. It is configured for one tenant process at a time. Available tools:
- `lookup_customer_profile(customer_id)`
- `lookup_payment_transaction(transaction_id, customer_id)`

Every invocation verifies that the configured tenant is active and records an audit event. The tools only read synthetic fixtures. The LangGraph investigation node calls MCP through a FastMCP client; the stdio server receives authenticated tenant context and is closed after the request.

The application always fetches the customer profile. It requests a transaction lookup only for payment/refund categories with a transaction ID. This plan is application-owned and does not rely on model-generated tool arguments.

Synthetic transaction fixtures: `txn_1001`, `txn_1002`, `txn_1003`. No real payment system is connected and no refund or wallet mutation is possible.

## Run tests

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -q
ruff check app tests migrations scripts
```

## Repository layout

```
app/
  agents/       # LangGraph state, assessment, nodes and graph
  api/          # FastAPI request and response schemas
  core/         # Settings, security and structured logging
  db/           # Async database engine and SQLAlchemy models
  tools/        # Restricted support lookup tools and MCP client
  mcp_server.py # Tenant-bound stdio MCP server
migrations/     # Alembic schema history
scripts/        # Operator bootstrap commands
docs/           # Architecture and release-readiness criteria
tests/          # Workflow, provider and API tests
```

## Production roadmap

1. Tenant-scoped identity, PostgreSQL RLS and authorization tests.
2. Idempotent request processing and transactionally consistent workflow persistence.
3. Tenant-bound MCP server/client integration and audited read-only tools.
4. **LLM assessment:** optional Gemini structured output, bounded retries/timeouts, deterministic fallback and application-owned tool allowlist.
5. **Human review:** durable LangGraph pause/resume, tenant-scoped reviewer authorization, decision persistence and audit trail.
6. **Customer memory:** consent-gated, tenant/customer-scoped memory with read/write/delete scopes, audit events and expiry filtering.
7. Versioned adversarial and business-case evaluations, PII redaction and policy tests.
8. Observability, load/failure testing, container/dependency security and staging deployment.
9. Next.js operations dashboard.

## Safety

This is not a payment processor. It must not be connected to real customer/payment data until the release gates in docs/production-readiness.md have been completed and independently reviewed.
