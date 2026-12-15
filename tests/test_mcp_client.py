import os
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.db.models import AuditEvent, Tenant
from app.db.session import SessionFactory, set_tenant_context
from app.tools.mcp_client import lookup_support_records


pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="MCP subprocess integration tests require PostgreSQL",
)


@pytest.mark.asyncio
async def test_langgraph_mcp_adapter_calls_tenant_bound_server_and_audits():
    tenant_id = f"mcp-test-{uuid4()}"
    async with SessionFactory() as session:
        session.add(Tenant(id=tenant_id, display_name="MCP Integration Test"))
        await session.commit()

    try:
        customer, transaction = await lookup_support_records(
            tenant_id=tenant_id,
            customer_id="cus_1001",
            transaction_id="txn_1001",
        )
        assert customer["customer_id"] == "cus_1001"
        assert transaction["transaction_id"] == "txn_1001"
        assert transaction["status"] == "success"

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            events = (
                await session.scalars(
                    select(AuditEvent).where(
                        AuditEvent.tenant_id == tenant_id,
                        AuditEvent.event_type == "mcp.tool.invoked",
                    )
                )
            ).all()
            assert len(events) == 2
            assert {event.event_metadata["tool"] for event in events} == {
                "lookup_customer_profile",
                "lookup_payment_transaction",
            }
    finally:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            await session.execute(
                delete(AuditEvent).where(AuditEvent.tenant_id == tenant_id)
            )
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await session.commit()


@pytest.mark.asyncio
async def test_mcp_adapter_does_not_return_another_customers_transaction():
    tenant_id = f"mcp-test-{uuid4()}"
    async with SessionFactory() as session:
        session.add(Tenant(id=tenant_id, display_name="MCP Isolation Test"))
        await session.commit()

    try:
        customer, transaction = await lookup_support_records(
            tenant_id=tenant_id,
            customer_id="cus_1002",
            transaction_id="txn_1001",
        )
        assert customer["customer_id"] == "cus_1002"
        assert transaction["error"] == "Transaction not found for this customer"
    finally:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            await session.execute(
                delete(AuditEvent).where(AuditEvent.tenant_id == tenant_id)
            )
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await session.commit()
