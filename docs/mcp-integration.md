# MCP Support Tools

AgentOps exposes tenant-bound support lookup tools over the Model Context Protocol (MCP).

## Runtime integration

The authenticated API passes its tenant ID into LangGraph state. The investigation node launches a dedicated FastMCP stdio subprocess for that request. The subprocess receives the tenant ID from trusted server-side configuration; tenant identity is never a model-controlled tool argument.

The client invokes these MCP tools:
- `lookup_customer_profile(customer_id)`
- `lookup_payment_transaction(transaction_id, customer_id)`

The client enforces a 20-second operation timeout and closes the subprocess after the request. MCP tool results are converted into the graph's normalized customer and transaction records. Tool failures fail the investigation; the API returns its normal retryable workflow error.

## Security model

- Uses FastMCP's stdio transport; no unauthenticated network MCP endpoint is exposed.
- One tenant-bound subprocess per investigation request. The tenant ID comes only from the authenticated API key context.
- Every tool call verifies that the configured tenant exists and is active.
- Each invocation writes an audit event to PostgreSQL.
- Transaction lookups require both transaction ID and customer ID.
- Tools are read-only and use synthetic fixtures. No refunds, payments, account changes, or wallet mutations are exposed.
- The fixture data is currently shared demo data. Tenant-bound process identity and audit attribution do **not** constitute production row-level tenant data isolation.
- Do not deploy real customer data until tenant-filtered data repositories and database-enforced isolation are implemented and reviewed.

## Local run

Start PostgreSQL and apply migrations, then create a tenant using the bootstrap script. Set:

    export DATABASE_URL=postgresql+asyncpg://agentops:agentops@localhost:5432/agentops
    export MCP_TENANT_ID=local-dev

Run the server directly for MCP Inspector/manual testing:

    python -m app.mcp_server

The API integration starts the same server as a subprocess automatically; the standalone MCP process is not required when using the API.

## Testing

The CI suite exercises the FastMCP client/server stdio session against PostgreSQL, verifies audit events, and checks that a transaction belonging to another customer is not returned.
