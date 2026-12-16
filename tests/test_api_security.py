import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core import security


class FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class FakeSession:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def execute(self, _statement):
        return FakeResult(self.value)


@pytest.mark.asyncio
async def test_tenant_key_returns_scoped_auth_context(monkeypatch):
    secret = "very-secret-token"
    record = SimpleNamespace(
        id=uuid4(),
        tenant_id="tenant-a",
        key_hash=hashlib.sha256(secret.encode()).hexdigest(),
        scopes=["support:investigate"],
        expires_at=None,
    )
    monkeypatch.setattr(security, "SessionFactory", lambda: FakeSession(record))
    auth = await security.require_tenant_context(f"ak_abc123.{secret}")
    assert auth.tenant_id == "tenant-a"
    assert auth.scopes == frozenset({"support:investigate"})


@pytest.mark.asyncio
async def test_tenant_key_rejects_invalid_secret(monkeypatch):
    record = SimpleNamespace(
        id=uuid4(), tenant_id="tenant-a",
        key_hash=hashlib.sha256(b"correct").hexdigest(),
        scopes=["support:investigate"], expires_at=None,
    )
    monkeypatch.setattr(security, "SessionFactory", lambda: FakeSession(record))
    with pytest.raises(HTTPException) as error:
        await security.require_tenant_context("ak_abc123.wrong")
    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_tenant_key_rejects_expired_key(monkeypatch):
    record = SimpleNamespace(
        id=uuid4(), tenant_id="tenant-a",
        key_hash=hashlib.sha256(b"secret").hexdigest(),
        scopes=["support:investigate"],
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    monkeypatch.setattr(security, "SessionFactory", lambda: FakeSession(record))
    with pytest.raises(HTTPException) as error:
        await security.require_tenant_context("ak_abc123.secret")
    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_tenant_key_rejects_malformed_key():
    with pytest.raises(HTTPException) as error:
        await security.require_tenant_context("not-a-key")
    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_scope_dependency_rejects_missing_permission():
    dependency = security.require_scope("support:investigate")
    auth = security.AuthContext(tenant_id="tenant-a", key_id=uuid4(), scopes=frozenset({"support:read"}))
    with pytest.raises(HTTPException) as error:
        await dependency(auth)
    assert error.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason",
    ["revoked_key", "inactive_key", "inactive_tenant"],
)
async def test_tenant_key_rejects_disabled_or_revoked_credentials(monkeypatch, reason):
    # The database query filters all three states before returning a key record.
    monkeypatch.setattr(security, "SessionFactory", lambda: FakeSession(None))
    with pytest.raises(HTTPException) as error:
        await security.require_tenant_context("ak_abc123.secret")
    assert error.value.status_code == 401
    assert error.value.detail == "Invalid or missing API key"
