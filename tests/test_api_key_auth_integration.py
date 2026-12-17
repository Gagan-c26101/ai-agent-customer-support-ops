import hashlib
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete

from app.core.security import require_tenant_context
from app.db.models import Tenant, TenantAPIKey
from app.db.session import SessionFactory


pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="PostgreSQL API-key authentication integration tests require DATABASE_URL",
)


async def _create_key_fixture(
    *,
    is_active: bool = True,
    revoked: bool = False,
    expired: bool = False,
    tenant_active: bool = True,
) -> tuple[str, str, str]:
    tenant_id = f"auth-lifecycle-{uuid4()}"
    prefix = f"ak{uuid4().hex[:10]}"
    secret = f"secret-{uuid4().hex}"
    async with SessionFactory() as session:
        session.add(Tenant(
            id=tenant_id,
            display_name="API key authentication lifecycle",
            is_active=tenant_active,
        ))
        session.add(TenantAPIKey(
            tenant_id=tenant_id,
            key_prefix=prefix,
            key_hash=hashlib.sha256(secret.encode("utf-8")).hexdigest(),
            scopes=["support:investigate"],
            is_active=is_active,
            revoked_at=datetime.now(timezone.utc) if revoked else None,
            expires_at=(
                datetime.now(timezone.utc) - timedelta(minutes=1)
                if expired else None
            ),
        ))
        await session.commit()
    return tenant_id, prefix, secret


async def _delete_key_fixture(tenant_id: str) -> None:
    async with SessionFactory() as session:
        await session.execute(delete(TenantAPIKey).where(TenantAPIKey.tenant_id == tenant_id))
        await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await session.commit()


@pytest.mark.asyncio
async def test_active_api_key_authenticates_against_postgres():
    tenant_id, prefix, secret = await _create_key_fixture()
    try:
        auth = await require_tenant_context(f"ak_{prefix}.{secret}")
        assert auth.tenant_id == tenant_id
        assert auth.scopes == frozenset({"support:investigate"})
    finally:
        await _delete_key_fixture(tenant_id)


@pytest.mark.parametrize(
    "key_options",
    [
        pytest.param({"is_active": False}, id="inactive-key"),
        pytest.param({"revoked": True}, id="revoked-key"),
        pytest.param({"expired": True}, id="expired-key"),
        pytest.param({"tenant_active": False}, id="inactive-tenant"),
    ],
)
@pytest.mark.asyncio
async def test_inactive_revoked_expired_or_disabled_tenant_key_is_rejected(key_options):
    tenant_id, prefix, secret = await _create_key_fixture(**key_options)
    try:
        with pytest.raises(HTTPException) as error:
            await require_tenant_context(f"ak_{prefix}.{secret}")
        assert error.value.status_code == 401
        assert error.value.detail == "Invalid or missing API key"
    finally:
        await _delete_key_fixture(tenant_id)
