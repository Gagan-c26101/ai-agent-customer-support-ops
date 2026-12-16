"""Encrypt legacy plaintext customer-memory rows using the configured KMS key."""
import asyncio
from collections import Counter

from sqlalchemy import select

from app.db.models import AuditEvent, CustomerMemory, Tenant
from app.db.session import SessionFactory, set_tenant_context
from app.core.config import settings
from app.tools.memory_crypto import encrypt_memory_value


async def main() -> None:
    if not settings.memory_kms_key_id:
        raise RuntimeError("MEMORY_KMS_KEY_ID must be configured before legacy plaintext migration")
    total = 0
    async with SessionFactory() as session:
        tenant_ids = (await session.scalars(select(Tenant.id))).all()
    for tenant_id in tenant_ids:
        while True:
            async with SessionFactory() as session:
                await set_tenant_context(session, tenant_id)
                rows = (await session.scalars(
                    select(CustomerMemory).where(
                        CustomerMemory.tenant_id == tenant_id,
                        CustomerMemory.value.is_not(None),
                    ).order_by(CustomerMemory.created_at).limit(100).with_for_update(skip_locked=True)
                )).all()
                if not rows:
                    break
                counts = Counter()
                for row in rows:
                    encrypted = await encrypt_memory_value(row.value, tenant_id, row.customer_id, row.memory_key)
                    row.encrypted_value = encrypted["encrypted_value"]
                    row.encrypted_data_key = encrypted["encrypted_data_key"]
                    row.encryption_nonce = encrypted["encryption_nonce"]
                    row.encryption_key_id = encrypted["encryption_key_id"]
                    row.value = None
                    counts[row.customer_id] += 1
                for customer_id, count in counts.items():
                    session.add(AuditEvent(
                        tenant_id=tenant_id, actor_type="system:memory-encryption",
                        event_type="customer.memory.legacy_encrypted", resource_id=customer_id,
                        event_metadata={"encrypted_count": count},
                    ))
                await session.commit()
                total += len(rows)
    print(f"Encrypted {total} legacy customer-memory rows.")


if __name__ == "__main__":
    asyncio.run(main())
