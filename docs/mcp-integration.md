# MCP Support Tools

AgentOps exposes a small MCP server for support-system lookups.

## Security model

- Uses the standalone FastMCP Python package and the MCP stdio transport.
- Run one MCP process per tenant. Set MCP_TENANT_ID to an existing tenant ID.
- The tenant ID is process configuration, not a tool argument supplied by the model.
- Every tool call verifies that the configured tenant exists and is active.
- Each invocation writes an audit event to PostgreSQL.
- Transaction lookups require both transaction ID and customer ID to reduce accidental cross-customer disclosure.
- Tools are read-only and use synthetic fixtures. No refunds, payments, account changes, or wallet mutations are exposed.
- Do not expose this stdio process through an unauthenticated network bridge. For remote MCP, add authenticated Streamable HTTP transport and per-request credential validation before deployment.

## Install and run

Install project dependencies, ensure PostgreSQL is running and migrations have been applied, then create a tenant using the existing bootstrap script.

    export DATABASE_URL=postgresql+asyncpg://agentops:agentops@localhost:5432/agentops
    export MCP_TENANT_ID=local-dev
    python -m app.mcp_server

The process speaks MCP over stdio. Connect it from an MCP host using the command and working directory configured for this repository.

Example client configuration:

    {
      "mcpServers": {
        "agentops-support": {
          "command": "python",
          "args": ["-m", "app.mcp_server"],
          "cwd": "/absolute/path/to/ai-agent-customer-support-ops",
          "env": {
            "DATABASE_URL": "postgresql+asyncpg://agentops:agentops@localhost:5432/agentops",
            "MCP_TENANT_ID": "local-dev"
          }
        }
      }
    }

## Tools

| Tool | Inputs | Behavior |
|---|---|---|
| lookup_customer_profile | customer_id | Returns a synthetic customer profile |
| lookup_payment_transaction | transaction_id, customer_id | Returns a transaction only if both IDs match |

The current LangGraph workflow still uses its existing in-process lookup functions. Wiring the graph to an MCP client is the next integration step; this milestone creates and documents the separately runnable MCP server first.
