"""Tenant-bound, read-only MCP server for support operations.

Run one stdio process per tenant. The tenant identity is supplied by the
operator environment, never by an untrusted tool argument.
"""
import logging
import os
import sys

from fastmcp import FastMCP
from sqlalchemy import select

from app.db.models import AuditEvent, Tenant
from app.db.session import SessionFactory
from app.tools.support_tools import CUSTOMERS, TRANSACTIONS

logging.basicConfig(stream=sys.stderr, level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("agentops.mcp")

mcp = FastMCP("AgentOps Support Read-Only Tools")


def configured_tenant_id() -> str:
    tenant_id = os.getenv("MCP_TENANT_ID", "").strip()
    if not tenant_id:
        raise RuntimeError("MCP_TENANT_ID must be set; run a dedicated MCP process per tenant")
    return tenant_id


async def assert_active_tenant(tenant_id: str) -> None:
    async with SessionFactory() as session:
        tenant = await session.scalar(select(Tenant).where(Tenant.id == tenant_id))
        if tenant is None or not tenant.is_active:
            raise PermissionError("The configured MCP tenant is missing or disabled")


async def audit_tool_call(tenant_id: str, tool_name: str, resource_id: str) -> None:
    async with SessionFactory() as session:
        session.add(AuditEvent(
            tenant_id=tenant_id,
            actor_type="mcp_server",
            event_type="mcp.tool.invoked",
            resource_id=resource_id[:64],
            event_metadata={"tool": tool_name, "access": "read_only"},
        ))
        await session.commit()


@mcp.tool()
async def lookup_customer_profile(customer_id: str) -> dict:
    """Read a synthetic customer profile. No customer data can be modified."""
    tenant_id = configured_tenant_id()
    await assert_active_tenant(tenant_id)
    customer = CUSTOMERS.get(customer_id)
    await audit_tool_call(tenant_id, "lookup_customer_profile", customer_id)
    if customer is None:
        return {"found": False, "customer_id": customer_id}
    return {"found": True, **customer}


@mcp.tool()
async def lookup_payment_transaction(transaction_id: str, customer_id: str) -> dict:
    """Read a synthetic transaction only when its customer ID also matches."""
    tenant_id = configured_tenant_id()
    await assert_active_tenant(tenant_id)
    transaction = TRANSACTIONS.get(transaction_id)
    await audit_tool_call(tenant_id, "lookup_payment_transaction", transaction_id)
    if transaction is None or transaction.get("customer_id") != customer_id:
        return {"found": False, "transaction_id": transaction_id}
    return {"found": True, **transaction}


def main() -> None:
    # stdio is intentionally used: do not expose an unauthenticated HTTP MCP endpoint.
    configured_tenant_id()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
