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
    export_customer_memory,
    grant_customer_memory_consent,
    purge_customer_memory,
    withdraw_customer_memory_consent,
    cleanup_expired_customer_memory,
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


@pytest.mark.asyncio
async def test_memory_consent_withdrawal_export_regrant_and_purge():
    tenant_id = f"memory-privacy-{uuid4()}"
    actor = uuid4()
    async with SessionFactory() as session:
        session.add(Tenant(id=tenant_id, display_name="Privacy Tenant"))
        await session.commit()
    try:
        await save_customer_memory(
            tenant_id=tenant_id, customer_id="cus_privacy", memory_key="preferred_language",
            category="communication_preference", value="English", consented_by=actor,
            consent_note="Explicit opt-in", expires_in_days=30,
        )
        exported = await export_customer_memory(tenant_id, "cus_privacy", "test")
        assert len(exported) == 1 and exported[0]["value"] == "English"

        deleted = await withdraw_customer_memory_consent(
            tenant_id=tenant_id, customer_id="cus_privacy", actor_type="test",
        )
        assert deleted == 1
        assert await get_customer_memory_context(tenant_id, "cus_privacy") == []
        from app.tools.customer_memory import ConsentWithdrawnError
        with pytest.raises(ConsentWithdrawnError):
            await save_customer_memory(
                tenant_id=tenant_id, customer_id="cus_privacy", memory_key="preferred_language",
                category="communication_preference", value="Hindi", consented_by=actor,
                consent_note="Must be blocked", expires_in_days=30,
            )

        await grant_customer_memory_consent(
            tenant_id=tenant_id, customer_id="cus_privacy", consented_by=actor,
            consent_note="Customer opted in again", actor_type="test",
        )
        await save_customer_memory(
            tenant_id=tenant_id, customer_id="cus_privacy", memory_key="preferred_language",
            category="communication_preference", value="Hindi", consented_by=actor,
            consent_note="Explicit renewed opt-in", expires_in_days=30,
        )
        assert await purge_customer_memory(tenant_id=tenant_id, customer_id="cus_privacy", actor_type="test") == 1
        assert await get_customer_memory_context(tenant_id, "cus_privacy") == []
    finally:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            await session.execute(delete(CustomerMemory).where(CustomerMemory.tenant_id == tenant_id))
            await session.execute(delete(CustomerMemoryConsent).where(CustomerMemoryConsent.tenant_id == tenant_id))
            await session.execute(delete(AuditEvent).where(AuditEvent.tenant_id == tenant_id))
            await session.commit()
        async with SessionFactory() as session:
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await session.commit()


@pytest.mark.asyncio
async def test_expiry_cleanup_physically_deletes_rows():
    tenant_id = f"memory-expiry-{uuid4()}"
    actor = uuid4()
    async with SessionFactory() as session:
        session.add(Tenant(id=tenant_id, display_name="Expiry Tenant"))
        await session.commit()
    try:
        await save_customer_memory(
            tenant_id=tenant_id, customer_id="cus_expiry", memory_key="preferred_language",
            category="communication_preference", value="English", consented_by=actor,
            consent_note="Explicit opt-in", expires_in_days=1,
        )
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            await session.execute(update(CustomerMemory).where(
                CustomerMemory.tenant_id == tenant_id,
                CustomerMemory.customer_id == "cus_expiry",
            ).values(expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
            await session.commit()
        assert await cleanup_expired_customer_memory(batch_size=10) >= 1
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            remaining = await session.scalar(select(CustomerMemory.id).where(
                CustomerMemory.tenant_id == tenant_id,
                CustomerMemory.customer_id == "cus_expiry",
            ))
            assert remaining is None
    finally:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            await session.execute(delete(CustomerMemory).where(CustomerMemory.tenant_id == tenant_id))
            await session.execute(delete(CustomerMemoryConsent).where(CustomerMemoryConsent.tenant_id == tenant_id))
            await session.execute(delete(AuditEvent).where(AuditEvent.tenant_id == tenant_id))
            await session.commit()
        async with SessionFactory() as session:
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await session.commit()



@pytest.mark.asyncio
async def test_customer_memory_api_operations_cannot_cross_tenant_boundaries():
    from fastapi import HTTPException

    from app.api.schemas import CustomerMemoryConsentRequest
    from app.core.security import AuthContext
    from app.main import (
        export_customer_memory_route,
        grant_customer_memory_consent_route,
        purge_customer_memory_route,
        read_customer_memory,
        remove_customer_memory,
        withdraw_customer_memory_consent_route,
        write_customer_memory,
    )

    tenant_a = f"memory-api-a-{uuid4()}"
    tenant_b = f"memory-api-b-{uuid4()}"
    customer_id = "cus_shared_customer"
    actor_a = uuid4()
    actor_b = uuid4()
    auth_a = AuthContext(
        tenant_id=tenant_a,
        key_id=actor_a,
        scopes=frozenset({
            "support:memory:read", "support:memory:write", "support:memory:delete",
            "support:memory:export", "support:memory:consent", "support:memory:purge",
        }),
    )
    auth_b = AuthContext(
        tenant_id=tenant_b,
        key_id=actor_b,
        scopes=frozenset({
            "support:memory:read", "support:memory:write", "support:memory:delete",
            "support:memory:export", "support:memory:consent", "support:memory:purge",
        }),
    )

    async with SessionFactory() as session:
        session.add_all([
            Tenant(id=tenant_a, display_name="Memory API Tenant A"),
            Tenant(id=tenant_b, display_name="Memory API Tenant B"),
        ])
        await session.commit()

    try:
        for auth in (auth_a, auth_b):
            await grant_customer_memory_consent_route(
                CustomerMemoryConsentRequest(
                    consent_confirmed=True,
                    consent_note="Customer explicitly opted in.",
                ),
                customer_id,
                auth,
            )

        async def write_for(auth, value):
            return await write_customer_memory(
                CustomerMemoryWrite(
                    memory_key="preferred_language",
                    category="communication_preference",
                    value=value,
                    consent_confirmed=True,
                    consent_note="Customer confirmed this preference.",
                    expires_in_days=30,
                ),
                customer_id,
                auth,
            )

        await write_for(auth_a, "English")
        await write_for(auth_b, "Kannada")

        # Reads and exports are scoped to the caller's tenant, even when the
        # customer ID and memory key are identical in another tenant.
        assert (await read_customer_memory(customer_id, auth_a))[0].value == "English"
        exported_a = await export_customer_memory_route(customer_id, auth_a)
        assert [item.value for item in exported_a.items] == ["English"]

        # Updating and deleting tenant A's item must leave tenant B's row intact.
        await write_for(auth_a, "Hindi")
        assert (await read_customer_memory(customer_id, auth_a))[0].value == "Hindi"
        assert (await read_customer_memory(customer_id, auth_b))[0].value == "Kannada"

        assert await remove_customer_memory(customer_id, "preferred_language", auth_a) == {
            "deleted": True
        }
        assert await read_customer_memory(customer_id, auth_a) == []
        assert (await read_customer_memory(customer_id, auth_b))[0].value == "Kannada"

        # Consent withdrawal deletes only the caller tenant's memory and blocks
        # its writes; the other tenant's consent and memory remain usable.
        await write_for(auth_a, "English")
        withdrawn = await withdraw_customer_memory_consent_route(customer_id, auth_a)
        assert withdrawn["deleted_memories"] == 1
        assert await read_customer_memory(customer_id, auth_a) == []
        assert (await read_customer_memory(customer_id, auth_b))[0].value == "Kannada"

        with pytest.raises(HTTPException) as blocked_write:
            await write_for(auth_a, "Hindi")
        assert blocked_write.value.status_code == 409
        await write_for(auth_b, "Tamil")
        assert (await read_customer_memory(customer_id, auth_b))[0].value == "Tamil"

        # Re-consenting and purging tenant A must not alter tenant B's consent
        # or data.
        await grant_customer_memory_consent_route(
            CustomerMemoryConsentRequest(
                consent_confirmed=True,
                consent_note="Customer opted in again.",
            ),
            customer_id,
            auth_a,
        )
        await write_for(auth_a, "English")
        purged = await purge_customer_memory_route(customer_id, auth_a)
        assert purged["deleted_memories"] == 1
        assert await read_customer_memory(customer_id, auth_a) == []
        assert (await read_customer_memory(customer_id, auth_b))[0].value == "Tamil"

        # Tenant B can still write after all tenant A lifecycle operations.
        await write_for(auth_b, "Telugu")
        assert (await read_customer_memory(customer_id, auth_b))[0].value == "Telugu"

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_b)
            consent_b = await session.scalar(select(CustomerMemoryConsent).where(
                CustomerMemoryConsent.tenant_id == tenant_b,
                CustomerMemoryConsent.customer_id == customer_id,
            ))
            assert consent_b is not None
            assert consent_b.withdrawn_at is None
    finally:
        for tenant_id in (tenant_a, tenant_b):
            async with SessionFactory() as session:
                await set_tenant_context(session, tenant_id)
                await session.execute(delete(CustomerMemory).where(
                    CustomerMemory.tenant_id == tenant_id
                ))
                await session.execute(delete(CustomerMemoryConsent).where(
                    CustomerMemoryConsent.tenant_id == tenant_id
                ))
                await session.execute(delete(AuditEvent).where(
                    AuditEvent.tenant_id == tenant_id
                ))
                await session.commit()
        async with SessionFactory() as session:
            await session.execute(delete(Tenant).where(
                Tenant.id.in_([tenant_a, tenant_b])
            ))
            await session.commit()
