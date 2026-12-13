import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyHeader
from sqlalchemy import select

from app.db.models import Tenant, TenantAPIKey
from app.db.session import SessionFactory

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class AuthContext:
    tenant_id: str
    key_id: UUID
    scopes: frozenset[str]


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing API key",
        headers={"WWW-Authenticate": "ApiKey"},
    )


async def require_tenant_context(provided_key: str | None = Depends(api_key_header)) -> AuthContext:
    """Authenticate an active tenant-scoped key; only a one-way digest is stored."""
    if not provided_key or not provided_key.startswith("ak_") or "." not in provided_key:
        raise _unauthorized()

    prefix, secret = provided_key[3:].split(".", 1)
    if not prefix or not secret or len(prefix) > 16:
        raise _unauthorized()

    async with SessionFactory() as session:
        result = await session.execute(
            select(TenantAPIKey)
            .join(Tenant, Tenant.id == TenantAPIKey.tenant_id)
            .where(
                TenantAPIKey.key_prefix == prefix,
                TenantAPIKey.is_active.is_(True),
                TenantAPIKey.revoked_at.is_(None),
                Tenant.is_active.is_(True),
            )
        )
        key_record = result.scalar_one_or_none()
        if key_record is None:
            raise _unauthorized()

        supplied_digest = hashlib.sha256(secret.encode("utf-8")).hexdigest()
        if not secrets.compare_digest(supplied_digest, key_record.key_hash):
            raise _unauthorized()

        now = datetime.now(timezone.utc)
        if key_record.expires_at is not None and key_record.expires_at <= now:
            raise _unauthorized()

        return AuthContext(
            tenant_id=key_record.tenant_id,
            key_id=key_record.id,
            scopes=frozenset(key_record.scopes or []),
        )


def require_scope(required_scope: str):
    async def dependency(auth: AuthContext = Depends(require_tenant_context)) -> AuthContext:
        if required_scope not in auth.scopes and "*" not in auth.scopes:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient API key scope")
        return auth

    return dependency
