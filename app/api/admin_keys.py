"""Tenant-scoped administrative API-key lifecycle endpoints.

The control-plane key registry is intentionally not covered by operational-table RLS;
every query here is explicitly constrained to the authenticated tenant.
"""
import hashlib
import secrets
import string
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from app.core.security import AuthContext, require_scope
from app.db.models import AuditEvent, TenantAPIKey
from app.db.session import SessionFactory, set_tenant_context

router = APIRouter(prefix="/api/v1/admin/api-keys", tags=["API key administration"])
MANAGE_SCOPE = "admin:keys:manage"
ALLOWED_SCOPES = frozenset({
    "support:investigate",
    "support:review",
    "support:memory:read",
    "support:memory:write",
    "support:memory:delete",
    "support:memory:export",
    "support:memory:consent",
    "support:memory:purge",
    "admin:keys:manage",
})


class APIKeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scopes: list[str] = Field(min_length=1, max_length=10)
    expires_in_days: int = Field(default=90, ge=1, le=365)

    @field_validator("scopes")
    @classmethod
    def validate_scopes(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Scopes must be unique")
        unknown = set(value) - ALLOWED_SCOPES
        if unknown:
            raise ValueError("One or more scopes are not supported")
        return value


class APIKeyMetadata(BaseModel):
    id: UUID
    key_prefix: str
    scopes: list[str]
    is_active: bool
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None


class APIKeyCreated(APIKeyMetadata):
    api_key: str


def _new_secret() -> tuple[str, str, str]:
    alphabet = string.ascii_letters + string.digits
    prefix = "".join(secrets.choice(alphabet) for _ in range(12))
    secret = secrets.token_urlsafe(36)
    return f"ak_{prefix}.{secret}", prefix, hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _authorize_grants(requested: list[str], auth: AuthContext) -> None:
    if not set(requested).issubset(auth.scopes):
        raise HTTPException(status_code=403, detail="You cannot grant scopes your own key does not possess")


def _metadata(record: TenantAPIKey) -> APIKeyMetadata:
    return APIKeyMetadata(
        id=record.id,
        key_prefix=record.key_prefix,
        scopes=list(record.scopes or []),
        is_active=record.is_active and record.revoked_at is None,
        created_at=record.created_at,
        expires_at=record.expires_at,
        revoked_at=record.revoked_at,
    )


def _audit(auth: AuthContext, event_type: str, resource_id: str, metadata: dict) -> AuditEvent:
    return AuditEvent(
        tenant_id=auth.tenant_id,
        actor_type=f"api_key:{auth.key_id}",
        event_type=event_type,
        resource_id=resource_id,
        event_metadata=metadata,
    )


@router.post("", response_model=APIKeyCreated, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    payload: APIKeyCreate,
    auth: AuthContext = Depends(require_scope(MANAGE_SCOPE)),
):
    _authorize_grants(payload.scopes, auth)
    plaintext, prefix, digest = _new_secret()
    now = datetime.now(timezone.utc)
    record = TenantAPIKey(
        tenant_id=auth.tenant_id,
        key_prefix=prefix,
        key_hash=digest,
        scopes=payload.scopes,
        is_active=True,
        expires_at=now + timedelta(days=payload.expires_in_days),
    )
    async with SessionFactory() as session:
        await set_tenant_context(session, auth.tenant_id)
        session.add(record)
        await session.flush()
        session.add(_audit(auth, "api_key.created", str(record.id), {
            "key_prefix": prefix,
            "scopes": payload.scopes,
            "expires_at": record.expires_at.isoformat(),
        }))
        await session.commit()
        await session.refresh(record)
    return APIKeyCreated(**_metadata(record).model_dump(), api_key=plaintext)


@router.get("", response_model=list[APIKeyMetadata])
async def list_api_keys(auth: AuthContext = Depends(require_scope(MANAGE_SCOPE))):
    async with SessionFactory() as session:
        records = (await session.scalars(
            select(TenantAPIKey)
            .where(TenantAPIKey.tenant_id == auth.tenant_id)
            .order_by(TenantAPIKey.created_at.desc())
        )).all()
        return [_metadata(record) for record in records]


@router.post("/{key_id}/revoke", response_model=APIKeyMetadata)
async def revoke_api_key(
    key_id: UUID,
    auth: AuthContext = Depends(require_scope(MANAGE_SCOPE)),
):
    if key_id == auth.key_id:
        raise HTTPException(status_code=409, detail="A key cannot revoke itself; use a different administrator key")
    async with SessionFactory() as session:
        await set_tenant_context(session, auth.tenant_id)
        record = await session.scalar(
            select(TenantAPIKey)
            .where(TenantAPIKey.id == key_id, TenantAPIKey.tenant_id == auth.tenant_id)
            .with_for_update()
        )
        if record is None:
            raise HTTPException(status_code=404, detail="API key not found")
        if record.revoked_at is None:
            record.is_active = False
            record.revoked_at = datetime.now(timezone.utc)
            session.add(_audit(auth, "api_key.revoked", str(record.id), {
                "key_prefix": record.key_prefix,
            }))
            await session.commit()
            await session.refresh(record)
        return _metadata(record)


@router.post("/{key_id}/rotate", response_model=APIKeyCreated)
async def rotate_api_key(
    key_id: UUID,
    auth: AuthContext = Depends(require_scope(MANAGE_SCOPE)),
):
    if key_id == auth.key_id:
        raise HTTPException(status_code=409, detail="A key cannot rotate itself; use a different administrator key")
    plaintext, prefix, digest = _new_secret()
    now = datetime.now(timezone.utc)
    async with SessionFactory() as session:
        await set_tenant_context(session, auth.tenant_id)
        old_record = await session.scalar(
            select(TenantAPIKey)
            .where(TenantAPIKey.id == key_id, TenantAPIKey.tenant_id == auth.tenant_id)
            .with_for_update()
        )
        if old_record is None:
            raise HTTPException(status_code=404, detail="API key not found")
        if old_record.revoked_at is not None or not old_record.is_active:
            raise HTTPException(status_code=409, detail="Only an active API key can be rotated")
        old_record.is_active = False
        old_record.revoked_at = now
        replacement = TenantAPIKey(
            tenant_id=auth.tenant_id,
            key_prefix=prefix,
            key_hash=digest,
            scopes=list(old_record.scopes or []),
            is_active=True,
            expires_at=old_record.expires_at,
        )
        session.add(replacement)
        await session.flush()
        session.add(_audit(auth, "api_key.rotated", str(old_record.id), {
            "old_key_prefix": old_record.key_prefix,
            "replacement_key_id": str(replacement.id),
            "replacement_key_prefix": prefix,
        }))
        await session.commit()
        await session.refresh(replacement)
    return APIKeyCreated(**_metadata(replacement).model_dump(), api_key=plaintext)
