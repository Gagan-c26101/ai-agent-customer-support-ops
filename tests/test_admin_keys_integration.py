import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.api.admin_keys import list_api_keys, revoke_api_key, rotate_api_key
from app.core.security import AuthContext
from app.db.models import AuditEvent, SupportCase, Tenant, TenantAPIKey, IdempotencyRecord
from app.db.session import SessionFactory, set_tenant_context


pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="PostgreSQL admin-key integration tests require DATABASE_URL",
)


async def _create_tenant(tenant_id: str) -> None:
    async with SessionFactory() as session:
        session.add(Tenant(id=tenant_id, display_name="Admin Key Isolation"))
        await session.commit()


async def _cleanup_tenant(tenant_id: str) -> None:
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        await session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.tenant_id == tenant_id))
        await session.execute(delete(AuditEvent).where(AuditEvent.tenant_id == tenant_id))
        await session.execute(delete(SupportCase).where(SupportCase.tenant_id == tenant_id))
        await session.execute(delete(TenantAPIKey).where(TenantAPIKey.tenant_id == tenant_id))
        await session.commit()
    async with SessionFactory() as session:
        await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await session.commit()


@pytest.mark.asyncio
async def test_admin_key_listing_and_revocation_are_tenant_scoped():
    owner_tenant = f"admin-key-owner-{uuid4()}"
    foreign_tenant = f"admin-key-foreign-{uuid4()}"
    owner_key_id = uuid4()
    foreign_key_id = uuid4()
    await _create_tenant(owner_tenant)
    await _create_tenant(foreign_tenant)

    owner_auth = AuthContext(
        tenant_id=owner_tenant,
        key_id=uuid4(),
        scopes=frozenset({"admin:keys:manage"}),
    )

    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, owner_tenant)
            session.add(TenantAPIKey(
                id=owner_key_id,
                tenant_id=owner_tenant,
                key_prefix=f"ow{uuid4().hex[:10]}",
                key_hash="d" * 64,
                scopes=["support:investigate"],
            ))
            await session.commit()

        async with SessionFactory() as session:
            await set_tenant_context(session, foreign_tenant)
            session.add(TenantAPIKey(
                id=foreign_key_id,
                tenant_id=foreign_tenant,
                key_prefix=f"fr{uuid4().hex[:10]}",
                key_hash="e" * 64,
                scopes=["support:investigate"],
            ))
            await session.commit()

        listed = await list_api_keys(owner_auth)
        assert [item.id for item in listed] == [owner_key_id]
        with pytest.raises(HTTPException) as error:
            await revoke_api_key(foreign_key_id, owner_auth)
        assert error.value.status_code == 404
        with pytest.raises(HTTPException) as rotate_error:
            await rotate_api_key(foreign_key_id, owner_auth)
        assert rotate_error.value.status_code == 404

        async with SessionFactory() as session:
            await set_tenant_context(session, foreign_tenant)
            foreign_key = await session.scalar(
                select(TenantAPIKey).where(TenantAPIKey.id == foreign_key_id)
            )
            assert foreign_key is not None
            assert foreign_key.is_active is True
            assert foreign_key.revoked_at is None
    finally:
        await _cleanup_tenant(owner_tenant)
        await _cleanup_tenant(foreign_tenant)

@pytest.mark.asyncio
async def test_admin_key_cannot_revoke_or_rotate_itself():
    tenant_id = f"admin-key-self-{uuid4()}"
    key_id = uuid4()
    await _create_tenant(tenant_id)
    auth = AuthContext(
        tenant_id=tenant_id,
        key_id=key_id,
        scopes=frozenset({"admin:keys:manage"}),
    )
    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            session.add(TenantAPIKey(
                id=key_id,
                tenant_id=tenant_id,
                key_prefix=f"self{uuid4().hex[:8]}",
                key_hash="f" * 64,
                scopes=["admin:keys:manage"],
            ))
            await session.commit()

        with pytest.raises(HTTPException) as revoke_error:
            await revoke_api_key(key_id, auth)
        assert revoke_error.value.status_code == 409

        with pytest.raises(HTTPException) as rotate_error:
            await rotate_api_key(key_id, auth)
        assert rotate_error.value.status_code == 409

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            key = await session.scalar(select(TenantAPIKey).where(TenantAPIKey.id == key_id))
            assert key is not None
            assert key.is_active is True
            assert key.revoked_at is None
            events = (await session.scalars(
                select(AuditEvent).where(AuditEvent.tenant_id == tenant_id)
            )).all()
            assert not [event for event in events if event.event_type in {"api_key.revoked", "api_key.rotated"}]
    finally:
        await _cleanup_tenant(tenant_id)

@pytest.mark.asyncio
async def test_admin_key_create_rotate_and_revoke_are_audited():
    from app.api.admin_keys import APIKeyCreate, create_api_key

    tenant_id = f"admin-key-audit-{uuid4()}"
    actor_key_id = uuid4()
    await _create_tenant(tenant_id)
    auth = AuthContext(
        tenant_id=tenant_id,
        key_id=actor_key_id,
        scopes=frozenset({"admin:keys:manage", "support:investigate"}),
    )
    try:
        created = await create_api_key(
            APIKeyCreate(scopes=["support:investigate"], expires_in_days=30),
            auth,
        )
        rotated = await rotate_api_key(created.id, auth)
        revoked = await revoke_api_key(rotated.id, auth)
        repeated_revoke = await revoke_api_key(rotated.id, auth)

        assert created.api_key.startswith("ak_")
        assert rotated.api_key.startswith("ak_")
        assert revoked.is_active is False
        assert revoked.revoked_at is not None
        assert repeated_revoke.revoked_at == revoked.revoked_at

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            original_record = await session.scalar(
                select(TenantAPIKey).where(TenantAPIKey.id == created.id)
            )
            replacement_record = await session.scalar(
                select(TenantAPIKey).where(TenantAPIKey.id == rotated.id)
            )
            assert original_record is not None
            assert original_record.is_active is False
            assert original_record.revoked_at is not None
            assert replacement_record is not None
            assert replacement_record.is_active is False
            assert replacement_record.revoked_at is not None
            assert replacement_record.scopes == ["support:investigate"]
            assert replacement_record.expires_at == original_record.expires_at
            events = (await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.tenant_id == tenant_id)
                .order_by(AuditEvent.created_at, AuditEvent.event_type)
            )).all()
            by_type = {event.event_type: event for event in events}
            assert set(by_type) == {"api_key.created", "api_key.rotated", "api_key.revoked"}
            assert sum(event.event_type == "api_key.revoked" for event in events) == 1
            for event in events:
                assert event.actor_type == f"api_key:{actor_key_id}"
            assert by_type["api_key.created"].resource_id == str(created.id)
            assert by_type["api_key.created"].event_metadata["scopes"] == ["support:investigate"]
            assert by_type["api_key.rotated"].resource_id == str(created.id)
            assert by_type["api_key.rotated"].event_metadata["replacement_key_id"] == str(rotated.id)
            assert by_type["api_key.revoked"].resource_id == str(rotated.id)
            assert "key_hash" not in str([event.event_metadata for event in events])
            assert created.api_key not in str([event.event_metadata for event in events])
            assert rotated.api_key not in str([event.event_metadata for event in events])
    finally:
        await _cleanup_tenant(tenant_id)
