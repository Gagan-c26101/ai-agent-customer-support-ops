# AgentOps AI — LangGraph Customer Support Operations

AgentOps AI is a production-oriented customer-support operations platform built around **LangGraph**. It investigates support requests through controlled business tools, routes sensitive cases to human review, and maintains durable workflow state.

> **Status:** production foundation in active development. This release is not approved for real customer data or external production traffic. See [Production Readiness](docs/production-readiness.md).

## Architecture

- **Agent orchestration:** LangGraph state graph with conditional routing.
- **Durable workflow state:** PostgreSQL-backed LangGraph checkpointer in the API runtime.
- **Backend:** FastAPI, Pydantic, Python 3.11+.
- **Data layer:** PostgreSQL persistence for support cases and audit events, with SQLAlchemy async sessions and Alembic migrations.
- **Security:** service API-key protection, strict request validation, explicit CORS allowlist.
- **Operations:** structured logs, request correlation IDs, health/readiness probes, Docker Compose and a GitHub Actions CI workflow.
- **Tools:** typed transaction/customer lookup tools using synthetic fixtures only.

## Workflow

```mermaid
flowchart TD
  A[Support request] --> B[Classify issue]
  B --> C[Investigate with tools]
  C --> D[Diagnose]
  D --> E{Sensitive or uncertain?}
  E -- Yes --> F[Human review]
  E -- No --> G[Draft response]
  F --> G
  G --> H[Return response and status]
```

## Run locally

Requires Docker and Docker Compose.

```bash
cp .env.example .env
docker compose up --build
```

API docs: http://localhost:8000/docs

Health endpoints:
- GET /health/live
- GET /health/ready

The support endpoint requires the X-API-Key header. The local development key is configured in the environment template; replace it before sharing or deploying.

Example:

```bash
curl -X POST http://localhost:8000/api/v1/support/investigate \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: local-dev-key-change-me' \
  -d '{
    "customer_id": "cus_1001",
    "message": "My payment was debited but my order is pending. txn_1001",
    "channel": "live_chat"
  }'
```

Synthetic transaction fixtures: txn_1001, txn_1002, txn_1003. No real payment system is connected and no refund or wallet mutation is possible.

## Run tests

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -q
ruff check app tests
```

## Repository layout

```
app/
  agents/       # LangGraph state, nodes and graph
  api/          # FastAPI request and response schemas
  core/         # Settings, security and structured logging
  db/           # Async database engine and SQLAlchemy models
  tools/        # Restricted support lookup tools
docs/           # Architecture and release-readiness criteria
tests/          # Workflow and API tests
```

## Production roadmap

1. Tenant-scoped identity, RBAC, API-key rotation and authorization tests.
2. Support-case persistence, Alembic migrations and immutable audit trail.
3. MCP server for least-privilege support tools.
4. LLM-backed reasoning with provider timeouts, budgets, retries and fallback.
5. Human approval/resume API with concurrency controls.
6. Long-term memory with tenant boundaries and retention controls.
7. Adversarial evaluation, prompt-injection defenses and PII controls.
8. Observability, load/failure testing, container security and staging deployment.
9. Next.js operations dashboard.

## Safety

This is not a payment processor. It must not be connected to real customer/payment data until the release gates in docs/production-readiness.md have been completed and independently reviewed.
