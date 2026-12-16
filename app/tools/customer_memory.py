
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models import AuditEvent, CustomerMemory, CustomerMemoryConsent, Tenant
from app.db.session import SessionFactory, set_tenant_context
from app.tools.memory_crypto import decrypt_memory_value, encrypt_memory_value


class ConsentWithdrawnError(Exception):
    pass


def _audit(session, tenant_id, customer_id, actor_type, event_type, metadata=None):
    session.add(AuditEvent(tenant_id=tenant_id, actor_type=actor_type, event_type=event_type,
                           resource_id=customer_id, event_metadata=metadata or {}))


async def _ensure_active_consent(session, tenant_id, customer_id, consented_by, consent_note):
    await session.execute(
        pg_insert(CustomerMemoryConsent).values(
            tenant_id=tenant_id, customer_id=customer_id, consented_by=consented_by,
            consent_note=consent_note, withdrawn_at=None,
        ).on_conflict_do_nothing(constraint="uq_customer_memory_consent_tenant_customer")
    )
    consent = await session.scalar(select(CustomerMemoryConsent).where(
        CustomerMemoryConsent.tenant_id == tenant_id,
        CustomerMemoryConsent.customer_id == customer_id,
    ).with_for_update())
    if consent is None or consent.withdrawn_at is not None:
        raise ConsentWithdrawnError
    return consent


async def get_customer_memory_context(tenant_id, customer_id, actor_type="agent"):
    now = datetime.now(timezone.utc)
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        consent = await session.scalar(select(CustomerMemoryConsent).where(
            CustomerMemoryConsent.tenant_id == tenant_id,
            CustomerMemoryConsent.customer_id == customer_id,
        ))
        if consent is not None and consent.withdrawn_at is not None:
            return []
        rows = (await session.scalars(select(CustomerMemory).where(
            CustomerMemory.tenant_id == tenant_id,
            CustomerMemory.customer_id == customer_id,
            CustomerMemory.expires_at > now,
        ).order_by(CustomerMemory.updated_at.desc()).limit(20))).all()
        items = []
        for row in rows:
            value = row.value if row.value is not None else await decrypt_memory_value(row)
            items.append({"memory_key": row.memory_key, "category": row.category,
                          "value": value, "expires_at": row.expires_at.isoformat()})
        if rows:
            _audit(session, tenant_id, customer_id, actor_type, "customer.memory.read", {"count": len(rows)})
            await session.commit()
        return items


async def export_customer_memory(tenant_id, customer_id, actor_type):
    items = await get_customer_memory_context(tenant_id, customer_id, actor_type)
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        _audit(session, tenant_id, customer_id, actor_type, "customer.memory.exported", {"count": len(items)})
        await session.commit()
    return items


async def save_customer_memory(*, tenant_id, customer_id, memory_key, category, value,
                               consented_by: UUID, consent_note, expires_in_days):
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=expires_in_days)
    encrypted = await encrypt_memory_value(value, tenant_id, customer_id, memory_key)
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        await _ensure_active_consent(session, tenant_id, customer_id, consented_by, consent_note)
        await session.execute(pg_insert(CustomerMemory).values(
            tenant_id=tenant_id, customer_id=customer_id, memory_key=memory_key,
            category=category, value=None, encrypted_value=encrypted["encrypted_value"],
            encrypted_data_key=encrypted["encrypted_data_key"], encryption_nonce=encrypted["encryption_nonce"],
            encryption_key_id=encrypted["encryption_key_id"], consented_by=consented_by,
            consent_note=consent_note, expires_at=expires_at,
        ).on_conflict_do_update(
            constraint="uq_customer_memory_tenant_customer_key",
            set_={"category": category, "value": None, "encrypted_value": encrypted["encrypted_value"],
                  "encrypted_data_key": encrypted["encrypted_data_key"], "encryption_nonce": encrypted["encryption_nonce"],
                  "encryption_key_id": encrypted["encryption_key_id"], "consented_by": consented_by,
                  "consent_note": consent_note, "expires_at": expires_at, "updated_at": now},
        ))
        _audit(session, tenant_id, customer_id, f"api_key:{consented_by}", "customer.memory.saved",
               {"memory_key": memory_key, "category": category, "encryption_key_id": encrypted["encryption_key_id"]})
        await session.commit()
    return {"memory_key": memory_key, "category": category, "value": value, "expires_at": expires_at}


async def grant_customer_memory_consent(*, tenant_id, customer_id, consented_by, consent_note, actor_type):
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        await session.execute(pg_insert(CustomerMemoryConsent).values(
            tenant_id=tenant_id, customer_id=customer_id, consented_by=consented_by,
            consent_note=consent_note, withdrawn_at=None,
        ).on_conflict_do_update(
            constraint="uq_customer_memory_consent_tenant_customer",
            set_={"consented_by": consented_by, "consent_note": consent_note,
                  "withdrawn_at": None, "updated_at": datetime.now(timezone.utc)},
        ))
        _audit(session, tenant_id, customer_id, actor_type, "customer.memory.consent_granted")
        await session.commit()


async def withdraw_customer_memory_consent(*, tenant_id, customer_id, actor_type):
    now = datetime.now(timezone.utc)
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        await session.execute(pg_insert(CustomerMemoryConsent).values(
            tenant_id=tenant_id, customer_id=customer_id, consent_note="", withdrawn_at=now,
        ).on_conflict_do_update(
            constraint="uq_customer_memory_consent_tenant_customer",
            set_={"withdrawn_at": now, "updated_at": now},
        ))
        result = await session.execute(delete(CustomerMemory).where(
            CustomerMemory.tenant_id == tenant_id, CustomerMemory.customer_id == customer_id,
        ).returning(CustomerMemory.id))
        count = len(result.scalars().all())
        _audit(session, tenant_id, customer_id, actor_type, "customer.memory.consent_withdrawn", {"deleted_count": count})
        await session.commit()
        return count


async def purge_customer_memory(*, tenant_id, customer_id, actor_type):
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        result = await session.execute(delete(CustomerMemory).where(
            CustomerMemory.tenant_id == tenant_id, CustomerMemory.customer_id == customer_id,
        ).returning(CustomerMemory.id))
        count = len(result.scalars().all())
        _audit(session, tenant_id, customer_id, actor_type, "customer.memory.purged", {"deleted_count": count})
        await session.commit()
        return count


async def delete_customer_memory(*, tenant_id, customer_id, memory_key, actor_type):
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        row = await session.scalar(select(CustomerMemory).where(
            CustomerMemory.tenant_id == tenant_id, CustomerMemory.customer_id == customer_id,
            CustomerMemory.memory_key == memory_key,
        ).with_for_update())
        if row is None:
            return False
        await session.delete(row)
        _audit(session, tenant_id, customer_id, actor_type, "customer.memory.deleted", {"memory_key": memory_key})
        await session.commit()
        return True


async def cleanup_expired_customer_memory(batch_size=500):
    total = 0
    async with SessionFactory() as session:
        tenant_ids = (await session.scalars(select(Tenant.id))).all()
    for tenant_id in tenant_ids:
        while True:
            async with SessionFactory() as session:
                await set_tenant_context(session, tenant_id)
                candidates = (await session.execute(
                    select(CustomerMemory.id, CustomerMemory.customer_id)
                    .where(CustomerMemory.tenant_id == tenant_id,
                           CustomerMemory.expires_at <= datetime.now(timezone.utc))
                    .order_by(CustomerMemory.expires_at)
                    .limit(batch_size)
                    .with_for_update(skip_locked=True)
                )).all()
                if not candidates:
                    break
                ids = [row.id for row in candidates]
                customers = [row.customer_id for row in candidates]
                await session.execute(delete(CustomerMemory).where(
                    CustomerMemory.tenant_id == tenant_id, CustomerMemory.id.in_(ids),
                ))
                counts = {}
                for customer in customers:
                    counts[customer] = counts.get(customer, 0) + 1
                for customer, count in counts.items():
                    _audit(session, tenant_id, customer, "system:memory-expiry",
                           "customer.memory.expired", {"deleted_count": count})
                await session.commit()
                total += len(customers)
                if len(customers) < batch_size:
                    break
    return total
