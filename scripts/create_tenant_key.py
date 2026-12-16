"""Bootstrap a tenant API key. The plaintext key is printed exactly once.

Usage:
  python -m scripts.create_tenant_key --tenant acme --name "Acme Support"
"""
import argparse
import asyncio
import hashlib
import secrets
import string

from app.db.models import Tenant, TenantAPIKey
from app.db.session import SessionFactory


def generate_key() -> tuple[str, str, str]:
    alphabet = string.ascii_letters + string.digits
    prefix = "".join(secrets.choice(alphabet) for _ in range(12))
    secret = secrets.token_urlsafe(36)
    return f"ak_{prefix}.{secret}", prefix, hashlib.sha256(secret.encode("utf-8")).hexdigest()


async def create_tenant_key(tenant_id: str, display_name: str) -> str:
    plaintext, prefix, digest = generate_key()
    async with SessionFactory() as session:
        tenant = await session.get(Tenant, tenant_id)
        if tenant is None:
            session.add(Tenant(id=tenant_id, display_name=display_name))
        elif not tenant.is_active:
            raise ValueError("Tenant is disabled")
        session.add(TenantAPIKey(
            tenant_id=tenant_id,
            key_prefix=prefix,
            key_hash=digest,
            scopes=[
                "support:investigate", "support:review", "support:customer:reply",
                "support:memory:read", "support:memory:write", "support:memory:delete", "support:memory:export",
                "support:memory:consent", "support:memory:purge", "admin:keys:manage",
            ],
        ))
        await session.commit()
    return plaintext


async def main() -> None:
    parser = argparse.ArgumentParser(description="Create a tenant-scoped AgentOps API key")
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--name", required=True)
    args = parser.parse_args()
    print(await create_tenant_key(args.tenant, args.name))


if __name__ == "__main__":
    asyncio.run(main())
