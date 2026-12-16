import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, select, update

from app.api.schemas import CustomerMemoryWrite
from app.db.models import AuditEvent, CustomerMemory, CustomerMemoryConsent, Tenant
from app.db.session import SessionFactory, set_tenant_context
from app.tools.customer_memory import (
    delete_customer_memory,
    get_customer_memory_context,
    save_customer_memory,
)


pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="Customer memory integration tests require PostgreSQL",
)


def test_memory_write_requires_explicit_consent_and_rejects_secrets():
    with pytest.raises(ValidationError):
        CustomerMemoryWrite(
            memory_key="preferred_language",
            category="communication_preference",
            value="English",
            consent_confirmed=False,
        )
    with pytest.raises(ValidationError):
        CustomerMemoryWrite(
            memory_key="preferred_language",
            category="communication_preference",
            value="Customer OTP is 123456",
            consent_confirmed=True,
        )


def test_memory_retention_is_bounded():
    with pytest.raises(ValidationError):
        CustomerMemoryWrite(
            memory_key="preferred_language",
            category="communication_preference",
            value="English",
            consent_confirmed=True,
            expires_in_days=365,
        )


@pytest.mark.asyncio
async def test_memory_isolated_by_tenant_customer_and_expiry():
    tenant_a = f"memory-a-{uuid4()}"
    tenant_b = f"memory-b-{uuid4()}"
    actor = uuid4()
    async with SessionFactory() as session:
        session.add_all([
            Tenant(id=tenant_a, display_name="Memory Tenant A"),
            Tenant(id=tenant_b, display_name="Memory Tenant B"),
        ])
        await session.commit()

    try:
        saved = await save_customer_memory(
            tenant_id=tenant_a,
            customer_id="cus_1001",
            memory_key="preferred_language",
            category="communication_preference",
            value="English",
            consented_by=actor,
            consent_note="Customer explicitly opted in.",
            expires_in_days=30,
        )
        assert saved["memory_key"] == "preferred_language"

        tenant_a_items = await get_customer_memory_context(tenant_a, "cus_1001")
        tenant_b_items = await get_customer_memory_context(tenant_b, "cus_1001")
        other_customer_items = await get_customer_memory_context(tenant_a, "cus_1002")
        assert len(tenant_a_items) == 1
        assert tenant_a_items[0]["value"] == "English"
        assert tenant_b_items == []
        assert other_customer_items == []

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_a)
            await session.execute(
                update(CustomerMemory)
                .where(
                    CustomerMemory.tenant_id == tenant_a,
                    CustomerMemory.customer_id == "cus_1001",
                )
                .values(expires_at=datetime.now(timezone.utc) - timedelta(days=1))
            )
            await session.commit()

        expired_items = await get_customer_memory_context(tenant_a, "cus_1001")
        assert expired_items == []

        # A write replaces the existing key and renews its bounded expiry.
        await save_customer_memory(
            tenant_id=tenant_a,
            customer_id="cus_1001",
            memory_key="preferred_language",
            category="communication_preference",
            value="Hindi",
            consented_by=actor,
            consent_note="Customer reconfirmed preference.",
            expires_in_days=7,
        )
        refreshed = await get_customer_memory_context(tenant_a, "cus_1001")
        assert len(refreshed) == 1
        assert refreshed[0]["value"] == "Hindi"

        deleted = await delete_customer_memory(
            tenant_id=tenant_a,
            customer_id="cus_1001",
            memory_key="preferred_language",
            actor_type=f"api_key:{actor}",
        )
        assert deleted is True
        assert await get_customer_memory_context(tenant_a, "cus_1001") == []
        assert await delete_customer_memory(
            tenant_id=tenant_b,
            customer_id="cus_1001",
            memory_key="preferred_language",
            actor_type="test",
        ) is False

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_a)
            events = (
                await session.scalars(
                    select(AuditEvent).where(
                        AuditEvent.tenant_id == tenant_a,
                        AuditEvent.resource_id == "cus_1001",
                        AuditEvent.event_type.like("customer.memory.%"),
                    )
                )
            ).all()
            assert any(event.event_type == "customer.memory.saved" for event in events)
            assert any(event.event_type == "customer.memory.read" for event in events)
            assert any(event.event_type == "customer.memory.deleted" for event in events)
    finally:
        for tenant_id in (tenant_a, tenant_b):
            async with SessionFactory() as session:
                await set_tenant_context(session, tenant_id)
                await session.execute(delete(CustomerMemory).where(CustomerMemory.tenant_id == tenant_id))
                await session.execute(delete(CustomerMemoryConsent).where(CustomerMemoryConsent.tenant_id == tenant_id))
                await session.execute(delete(AuditEvent).where(AuditEvent.tenant_id == tenant_id))
                await session.commit()
        async with SessionFactory() as session:
            await session.execute(delete(Tenant).where(Tenant.id.in_([tenant_a, tenant_b])))
            await session.commit()
