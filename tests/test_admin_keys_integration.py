import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.api.admin_keys import list_api_keys, revoke_api_key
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
            await __import__("app.api.admin_keys", fromlist=["rotate_api_key"]).rotate_api_key(
                foreign_key_id, owner_auth
            )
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
