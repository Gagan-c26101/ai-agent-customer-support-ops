from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models import AuditEvent, CustomerMemory
from app.db.session import SessionFactory, set_tenant_context


async def get_customer_memory_context(
    tenant_id: str,
    customer_id: str,
    actor_type: str = "agent",
) -> list[dict]:
    """Return only active, non-expired memory belonging to this exact tenant/customer."""
    now = datetime.now(timezone.utc)
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        rows = (
            await session.scalars(
                select(CustomerMemory)
                .where(
                    CustomerMemory.tenant_id == tenant_id,
                    CustomerMemory.customer_id == customer_id,
                    CustomerMemory.expires_at > now,
                )
                .order_by(CustomerMemory.updated_at.desc())
                .limit(20)
            )
        ).all()
        if rows:
            session.add(AuditEvent(
                tenant_id=tenant_id,
                actor_type=actor_type,
                event_type="customer.memory.read",
                resource_id=customer_id,
                event_metadata={"count": len(rows)},
            ))
            await session.commit()
        return [
            {
                "memory_key": row.memory_key,
                "category": row.category,
                "value": row.value,
                "expires_at": row.expires_at.isoformat(),
            }
            for row in rows
        ]


async def save_customer_memory(
    *,
    tenant_id: str,
    customer_id: str,
    memory_key: str,
    category: str,
    value: str,
    consented_by: UUID,
    consent_note: str,
    expires_in_days: int,
) -> dict:
    """Upsert one explicitly consented, short-lived memory under tenant/customer scope."""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=expires_in_days)
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        statement = (
            pg_insert(CustomerMemory)
            .values(
                tenant_id=tenant_id,
                customer_id=customer_id,
                memory_key=memory_key,
                category=category,
                value=value,
                consented_by=consented_by,
                consent_note=consent_note,
                expires_at=expires_at,
            )
            .on_conflict_do_update(
                constraint="uq_customer_memory_tenant_customer_key",
                set_={
                    "category": category,
                    "value": value,
                    "consented_by": consented_by,
                    "consent_note": consent_note,
                    "expires_at": expires_at,
                    "updated_at": now,
                },
            )
            .returning(CustomerMemory.memory_key)
        )
        await session.execute(statement)
        session.add(AuditEvent(
            tenant_id=tenant_id,
            actor_type=f"api_key:{consented_by}",
            event_type="customer.memory.saved",
            resource_id=customer_id,
            event_metadata={"memory_key": memory_key, "category": category, "expires_at": expires_at.isoformat()},
        ))
        await session.commit()
    return {
        "memory_key": memory_key,
        "category": category,
        "value": value,
        "expires_at": expires_at,
    }


async def delete_customer_memory(
    *,
    tenant_id: str,
    customer_id: str,
    memory_key: str,
    actor_type: str,
) -> bool:
    """Delete by tenant, customer and key; never accept a tenant ID from request data."""
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        row = await session.scalar(
            select(CustomerMemory).where(
                CustomerMemory.tenant_id == tenant_id,
                CustomerMemory.customer_id == customer_id,
                CustomerMemory.memory_key == memory_key,
            ).with_for_update()
        )
        if row is None:
            return False
        await session.delete(row)
        session.add(AuditEvent(
            tenant_id=tenant_id,
            actor_type=actor_type,
            event_type="customer.memory.deleted",
            resource_id=customer_id,
            event_metadata={"memory_key": memory_key},
        ))
        await session.commit()
        return True
