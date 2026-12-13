# AgentOps AI — LangGraph Customer Support Operations

An educational, portfolio-grade AI agent platform that investigates customer support requests, looks up payment transactions through tools, routes sensitive cases for human approval, and drafts channel-aware responses.

> **Current milestone:** runnable LangGraph backend foundation. The project uses deterministic demo behavior when no model API key is configured, so you can run and test it without paid API access.

## What this demonstrates

- **LangGraph orchestration:** typed shared state, nodes, conditional routing, checkpointed conversations.
- **Tool/function calling:** transaction and customer lookup tools.
- **Multi-step workflow:** classify → investigate → diagnose → route → draft / human review.
- **Human-in-the-loop:** refund and sensitive cases are held for review; the agent does not execute real refunds.
- **Memory:** thread-level state checkpointing with an in-memory checkpointer for local development.
- **Guardrails:** bounded input, safe mock data, no real payment mutations.
- **Evaluation:** deterministic tests for routing and investigation outcomes.
- **API:** FastAPI endpoint to run a support case.

## Architecture

```mermaid
flowchart TD
  A[Support request] --> B[Classify issue]
  B --> C[Investigate]
  C --> D[Diagnose]
  D --> E{Needs human approval?}
  E -- Yes --> F[Human review]
  E -- No --> G[Draft response]
  F --> G
  G --> H[Return result]
```

## Quick start

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs.

### Example request

```json
{
  "customer_id": "cus_1001",
  "message": "My payment was debited but my order still says pending. Transaction txn_1001.",
  "channel": "live_chat"
}
```

The demo database is intentionally mocked. Try transaction IDs `txn_1001`, `txn_1002`, and `txn_1003`.

## Optional Gemini model

The current milestone uses a predictable local classifier so the workflow is fast, reproducible, and runnable without API keys. Gemini configuration is reserved for the upcoming model-assisted reasoning milestone; the key is not yet consumed by the current graph.

## Project structure

```
app/
  api/                 # FastAPI routes and request/response schemas
  agents/              # LangGraph state, nodes and graph
  tools/               # Mock business tools exposed as LangChain tools
  core/                # Settings
tests/                 # Workflow tests
```

## Safety and scope

This repository is a portfolio demo, not a production payment processor. It uses synthetic records only. It never contacts a bank, changes a wallet, issues a refund, or performs a real payment action. Human review is required for sensitive actions.

## Roadmap

- [x] LangGraph state machine and conditional routing
- [x] Transaction/customer lookup tools
- [x] Human-review branch and channel-aware draft
- [x] FastAPI endpoint and deterministic tests
- [ ] Persistent PostgreSQL checkpointer and long-term customer memory
- [ ] MCP server exposing support tools
- [ ] Frontend operations dashboard (Next.js)
- [ ] Evaluation dataset, tracing and guardrail metrics
- [ ] Docker Compose and CI pipeline

## License

MIT
