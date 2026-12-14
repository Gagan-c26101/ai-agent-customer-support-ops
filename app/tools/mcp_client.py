"""Tenant-isolated FastMCP client used by LangGraph investigation nodes.

Each invocation launches a dedicated stdio server subprocess with a fixed tenant
identity. Tenant identity is supplied from authenticated API context and is never
included in model-controlled MCP tool arguments.
"""
import asyncio
import sys
from pathlib import Path
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from app.core.config import settings


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MCP_CALL_TIMEOUT_SECONDS = 20


def _tool_data(result: Any) -> dict:
    """Extract FastMCP's structured tool payload and reject unexpected results."""
    data = getattr(result, "data", None)
    if data is None:
        data = getattr(result, "structured_content", None)
    if not isinstance(data, dict):
        raise RuntimeError("MCP tool returned an invalid structured response")
    return data


async def lookup_support_records(
    tenant_id: str,
    customer_id: str,
    transaction_id: str | None,
    include_transaction: bool = True,
) -> tuple[dict, dict]:
    """Fetch customer data and an optionally authorized transaction lookup."""
    if not tenant_id or not customer_id:
        raise ValueError("Authenticated tenant and customer identifiers are required")

    transport = StdioTransport(
        command=sys.executable,
        args=["-m", "app.mcp_server"],
        cwd=str(PROJECT_ROOT),
        env={
            "APP_ENV": settings.app_env,
            "DATABASE_URL": settings.database_url,
            "LOG_LEVEL": settings.log_level,
            "MCP_TENANT_ID": tenant_id,
            "PYTHONPATH": str(PROJECT_ROOT),
        },
        keep_alive=False,
    )
    client = Client(transport)

    async with asyncio.timeout(MCP_CALL_TIMEOUT_SECONDS):
        async with client:
            customer_result = _tool_data(
                await client.call_tool(
                    "lookup_customer_profile",
                    {"customer_id": customer_id},
                )
            )
            if not customer_result.get("found"):
                customer = {"error": "Customer not found", "customer_id": customer_id}
            else:
                customer = {
                    key: value for key, value in customer_result.items()
                    if key != "found"
                }

            if transaction_id and include_transaction:
                transaction_result = _tool_data(
                    await client.call_tool(
                        "lookup_payment_transaction",
                        {
                            "transaction_id": transaction_id,
                            "customer_id": customer_id,
                        },
                    )
                )
                if not transaction_result.get("found"):
                    transaction = {
                        "error": "Transaction not found for this customer",
                        "transaction_id": transaction_id,
                    }
                else:
                    transaction = {
                        key: value for key, value in transaction_result.items()
                        if key != "found"
                    }
            elif transaction_id:
                transaction = {"skipped": True, "reason": "Lookup not required for this issue type"}
            else:
                transaction = {"skipped": True, "reason": "No transaction ID was supplied"}

    return customer, transaction
