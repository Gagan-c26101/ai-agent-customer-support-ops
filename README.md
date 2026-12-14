# AgentOps AI — LangGraph Customer Support Operations

AgentOps AI is a production-oriented customer-support operations platform built around **LangGraph**. It investigates support requests through controlled business tools, routes sensitive cases to human review, and maintains durable workflow state.

> **Status:** production foundation in active development. This release is not approved for real customer data or external production traffic. See [Production Readiness](docs/production-readiness.md).

## Architecture

- **Agent orchestration:** LangGraph state graph with conditional routing.
- **Durable workflow state:** PostgreSQL-backed LangGraph checkpointer in the API runtime.
- **Backend:** FastAPI, Pydantic, Python 3.11+.
- **Data layer:** PostgreSQL persistence for support cases, tenant identities, API keys, audit events and tenant-scoped idempotency records, with SQLAlchemy async sessions and Alembic migrations.
- **Security:** tenant-scoped API keys; SHA-256 digests at rest; scope-based authorization; key revocation and expiry fields; strict request validation; explicit CORS allowlist.
- **MCP integration:** LangGraph investigation calls a dedicated FastMCP stdio subprocess per request, bound to authenticated tenant identity; tool calls are audited and read-only.
- **Operations:** structured logs, request correlation IDs, health/readiness probes, Docker Compose and GitHub Actions CI with a PostgreSQL service.
- **Tools:** typed transaction/customer lookup tools using synthetic fixtures only.

## Workflow

```mermaid
flowchart TD
  A[Support request] --> B[Authenticate tenant API key]
  B --> C[Classify issue]
  C --> D[Investigate with tools]
  D --> E[Diagnose]
  E --> F{Sensitive or uncertain?}
  F -- Yes --> G[Human review]
  F -- No --> H[Draft response]
  G --> H
  H --> I[Persist case and audit event]
  I --> J[Return response and status]
```

## Run locally

Requires Docker and Docker Compose.

```bash
cp .env.example .env
docker compose up --build
```

Create a local tenant and API key. The plaintext key is printed once; keep it private.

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

The support endpoint requires a tenant-scoped key with the support:investigate scope and an Idempotency-Key header. Reuse the same key for retries of the same request; a different body with the same key returns HTTP 409. A completed request replays its original response. A concurrent request is rejected while the first is processing. Expired processing leases can be reclaimed after a worker crash. API-key secrets are never stored in plaintext. Keys can be disabled or revoked in the database; an administrative key-management API is still a planned milestone.

## Run the MCP server

The MCP server uses stdio and is deliberately not exposed as an unauthenticated HTTP endpoint. It is configured for one tenant process at a time. First create the local-dev tenant using the command above, then run:

```bash
docker compose --profile mcp run --rm -T mcp
```

For a local Python process, set DATABASE_URL and MCP_TENANT_ID=local-dev, then run python -m app.mcp_server. See [MCP integration and client configuration](docs/mcp-integration.md).

Available MCP tools:
- lookup_customer_profile(customer_id)
- lookup_payment_transaction(transaction_id, customer_id)

Every MCP invocation verifies that the configured tenant is active and records an audit event. The tools only read synthetic fixtures. The LangGraph investigation node now calls the MCP tools through a FastMCP client. The stdio server is launched with authenticated tenant context for each investigation and closed after the request.

Synthetic transaction fixtures: txn_1001, txn_1002, txn_1003. No real payment system is connected and no refund or wallet mutation is possible.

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
  agents/       # LangGraph state, nodes and graph
  api/          # FastAPI request and response schemas
  core/         # Settings, security and structured logging
  db/           # Async database engine and SQLAlchemy models
  tools/        # Restricted support lookup tools
  mcp_server.py # Tenant-bound stdio MCP server
migrations/     # Alembic schema history
scripts/        # Operator bootstrap commands
docs/           # Architecture and release-readiness criteria
tests/          # Workflow and API tests
```

## Production roadmap

1. Tenant-scoped identity and authorization tests (initial API-key foundation committed).
2. Idempotent request processing and transactionally consistent workflow persistence.
3. MCP server/client integration: LangGraph uses a tenant-bound FastMCP stdio client; PostgreSQL-backed protocol integration tests verify lookup and audit behavior.
4. LLM-backed reasoning with provider timeouts, budgets, retries and fallback.
5. Human approval/resume API with concurrency controls.
6. Long-term memory with tenant boundaries and retention controls.
7. Adversarial evaluation, prompt-injection defenses and PII controls.
8. Observability, load/failure testing, container security and staging deployment.
9. Next.js operations dashboard.

## Safety

This is not a payment processor. It must not be connected to real customer/payment data until the release gates in docs/production-readiness.md have been completed and independently reviewed.
