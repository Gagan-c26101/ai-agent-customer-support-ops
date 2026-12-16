"""Rewrap existing customer-memory data keys with the currently configured AWS KMS key."""
import asyncio
import boto3

from app.core.config import settings
from app.db.models import AuditEvent, CustomerMemory, Tenant
from app.db.session import SessionFactory, set_tenant_context
from sqlalchemy import select


async def main() -> None:
    if not settings.memory_kms_key_id:
        raise RuntimeError("MEMORY_KMS_KEY_ID must be configured")
    client = boto3.client("kms", region_name=settings.aws_region)
    destination_arn = client.describe_key(KeyId=settings.memory_kms_key_id)["KeyMetadata"]["Arn"]
    total = 0
    async with SessionFactory() as session:
        tenant_ids = (await session.scalars(select(Tenant.id))).all()
    for tenant_id in tenant_ids:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            rows = (await session.scalars(select(CustomerMemory).where(
                CustomerMemory.tenant_id == tenant_id,
                CustomerMemory.encrypted_data_key.is_not(None),
            ).with_for_update())).all()
            changed = 0
            for row in rows:
                if row.encryption_key_id == destination_arn:
                    continue
                context = {"tenant_id": tenant_id, "customer_id": row.customer_id, "memory_key": row.memory_key}
                result = client.re_encrypt(
                    CiphertextBlob=__import__("base64").urlsafe_b64decode(row.encrypted_data_key),
                    SourceKeyId=row.encryption_key_id,
                    DestinationKeyId=settings.memory_kms_key_id,
                    SourceEncryptionContext=context,
                    DestinationEncryptionContext=context,
                )
                row.encrypted_data_key = __import__("base64").urlsafe_b64encode(result["CiphertextBlob"]).decode("ascii")
                row.encryption_key_id = result.get("SourceKeyId", destination_arn)
                changed += 1
            if changed:
                session.add(AuditEvent(
                    tenant_id=tenant_id, actor_type="system:memory-key-rotation",
                    event_type="customer.memory.keys_rotated", resource_id="tenant",
                    event_metadata={"rotated_count": changed},
                ))
                await session.commit()
                total += changed
    print(f"Rewrapped {total} customer-memory data keys.")
    

if __name__ == "__main__":
    asyncio.run(main())
