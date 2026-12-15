import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.db.models import IdempotencyRecord, Tenant
from app.db.session import SessionFactory, set_tenant_context
from app.main import reserve_idempotency


pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="PostgreSQL integration tests require DATABASE_URL",
)


@pytest.mark.asyncio
async def test_idempotency_replays_completed_response_and_rejects_body_change():
    tenant_id = f"test-{uuid4()}"
    key = f"test-key-{uuid4()}"
    request_hash = "a" * 64

    async with SessionFactory() as session:
        session.add(Tenant(id=tenant_id, display_name="Integration Test"))
        await session.commit()

    try:
        case_id, cached = await reserve_idempotency(tenant_id, key, request_hash)
        assert cached is None

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            record = await session.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.tenant_id == tenant_id,
                    IdempotencyRecord.idempotency_key == key,
                )
            )
            assert record is not None
            record.status = "completed"
            record.response_json = {"status": "resolved", "thread_id": f"{tenant_id}:{case_id}"}
            await session.commit()

        replay_case_id, replay = await reserve_idempotency(tenant_id, key, request_hash)
        assert replay_case_id == case_id
        assert replay == {"status": "resolved", "thread_id": f"{tenant_id}:{case_id}"}

        with pytest.raises(HTTPException) as error:
            await reserve_idempotency(tenant_id, key, "b" * 64)
        assert error.value.status_code == 409
    finally:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            await session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.tenant_id == tenant_id))
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await session.commit()


@pytest.mark.asyncio
async def test_idempotency_rejects_concurrent_in_progress_request():
    tenant_id = f"test-{uuid4()}"
    key = f"test-key-{uuid4()}"
    async with SessionFactory() as session:
        session.add(Tenant(id=tenant_id, display_name="Integration Test"))
        await session.commit()

    try:
        await reserve_idempotency(tenant_id, key, "c" * 64)
        with pytest.raises(HTTPException) as error:
            await reserve_idempotency(tenant_id, key, "c" * 64)
        assert error.value.status_code == 409
    finally:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            await session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.tenant_id == tenant_id))
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await session.commit()
