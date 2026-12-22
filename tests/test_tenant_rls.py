import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError

from app.db.models import AuditEvent, CustomerMemory, CustomerMemoryConsent, IdempotencyRecord, SupportCase, Tenant
from app.db.session import SessionFactory, set_tenant_context


pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="PostgreSQL RLS integration tests require DATABASE_URL",
)


@pytest.mark.asyncio
async def test_rls_isolates_all_tenant_owned_tables_and_rejects_cross_tenant_writes():
    tenant_a = f"rls-a-{uuid4()}"
    tenant_b = f"rls-b-{uuid4()}"
    case_ids = {tenant_a: uuid4(), tenant_b: uuid4()}
    memory_actor = uuid4()
    now = datetime.now(timezone.utc)

    async with SessionFactory() as session:
        role = (await session.execute(text(
            "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ))).scalar_one()
        if role:
            pytest.skip("RLS behavior must be tested using a non-superuser, non-BYPASSRLS role")
        session.add_all([
            Tenant(id=tenant_a, display_name="RLS Tenant A"),
            Tenant(id=tenant_b, display_name="RLS Tenant B"),
        ])
        await session.commit()

    try:
        for tenant_id in (tenant_a, tenant_b):
            async with SessionFactory() as session:
                await set_tenant_context(session, tenant_id)
                case_id = case_ids[tenant_id]
                session.add_all([
                    SupportCase(
                        id=case_id, tenant_id=tenant_id, customer_id="cus_rls",
                        channel="live_chat", status="received", request_text="RLS test",
                    ),
                    AuditEvent(
                        tenant_id=tenant_id, actor_type="test", event_type="rls.test",
                        resource_id=str(case_id), event_metadata={},
                    ),
                    IdempotencyRecord(
                        tenant_id=tenant_id, idempotency_key=f"rls-key-{tenant_id}",
                        request_hash="a" * 64, case_id=case_id, status="in_progress",
                        lease_expires_at=now + timedelta(minutes=5),
                    ),
                    CustomerMemory(
                        tenant_id=tenant_id, customer_id="cus_rls",
                        memory_key="preferred_language", category="communication_preference",
                        value="English", consented_by=memory_actor,
                        consent_note="Test consent", expires_at=now + timedelta(days=1),
                    ),
                    CustomerMemoryConsent(
                        tenant_id=tenant_id, customer_id="cus_rls",
                        consented_by=memory_actor, consent_note="Explicit test opt-in",
                    ),
                ])
                await session.commit()

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_a)
            assert len((await session.scalars(select(SupportCase))).all()) == 1
            assert len((await session.scalars(select(AuditEvent))).all()) == 1
            assert len((await session.scalars(select(IdempotencyRecord))).all()) == 1
            assert len((await session.scalars(select(CustomerMemory))).all()) == 1
            consents = (await session.scalars(select(CustomerMemoryConsent))).all()
            assert len(consents) == 1
            assert consents[0].tenant_id == tenant_a

        # A transaction with no tenant identity must see no tenant-owned rows.
        async with SessionFactory() as session:
            assert (await session.scalars(select(SupportCase))).all() == []
            assert (await session.scalars(select(AuditEvent))).all() == []
            assert (await session.scalars(select(IdempotencyRecord))).all() == []
            assert (await session.scalars(select(CustomerMemory))).all() == []
            assert (await session.scalars(select(CustomerMemoryConsent))).all() == []

        # RLS WITH CHECK prevents cross-tenant inserts on every protected table.
        cross_tenant_rows = [
            SupportCase(
                id=uuid4(), tenant_id=tenant_b, customer_id="cus_rls",
                channel="live_chat", status="received", request_text="must be rejected",
            ),
            AuditEvent(
                tenant_id=tenant_b, actor_type="test", event_type="rls.attack",
                resource_id="cross-tenant", event_metadata={},
            ),
            IdempotencyRecord(
                tenant_id=tenant_b, idempotency_key=f"attack-{uuid4()}",
                request_hash="b" * 64, case_id=uuid4(), status="in_progress",
                lease_expires_at=now + timedelta(minutes=5),
            ),
            CustomerMemory(
                tenant_id=tenant_b, customer_id="cus_rls",
                memory_key="attacker_note", category="support_context",
                value="must be rejected", consented_by=memory_actor,
                consent_note="Test", expires_at=now + timedelta(days=1),
            ),
            CustomerMemoryConsent(
                tenant_id=tenant_b, customer_id="cus_rls",
                consented_by=memory_actor, consent_note="Cross-tenant insert must fail",
            ),
        ]
        for row in cross_tenant_rows:
            async with SessionFactory() as session:
                await set_tenant_context(session, tenant_a)
                session.add(row)
                with pytest.raises(DBAPIError):
                    await session.commit()
                await session.rollback()

    finally:
        for tenant_id in (tenant_a, tenant_b):
            async with SessionFactory() as session:
                await set_tenant_context(session, tenant_id)
                await session.execute(delete(CustomerMemory).where(CustomerMemory.tenant_id == tenant_id))
                await session.execute(delete(CustomerMemoryConsent).where(CustomerMemoryConsent.tenant_id == tenant_id))
                await session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.tenant_id == tenant_id))
                await session.execute(delete(AuditEvent).where(AuditEvent.tenant_id == tenant_id))
                await session.execute(delete(SupportCase).where(SupportCase.tenant_id == tenant_id))
                await session.commit()
        async with SessionFactory() as session:
            await session.execute(delete(Tenant).where(Tenant.id.in_([tenant_a, tenant_b])))
            await session.commit()
