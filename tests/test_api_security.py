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
async def test_tenant_key_rejects_credentials_not_returned_by_active_key_query(monkeypatch):
    monkeypatch.setattr(security, "SessionFactory", lambda: FakeSession(None))
    with pytest.raises(HTTPException) as error:
        await security.require_tenant_context("ak_abc123.secret")
    assert error.value.status_code == 401
    assert error.value.detail == "Invalid or missing API key"


@pytest.mark.asyncio
async def test_scope_dependency_accepts_wildcard_permission():
    dependency = security.require_scope("support:investigate")
    auth = security.AuthContext(tenant_id="tenant-a", key_id=uuid4(), scopes=frozenset({"*"}))
    assert await dependency(auth) is auth


@pytest.mark.parametrize(
    "provided_key",
    [
        "ak_.secret",
        "ak_12345678901234567.secret",
        "ak_abc123.",
        "ak_abc123.secret.extra",
        "",
    ],
)
@pytest.mark.asyncio
async def test_tenant_key_rejects_malformed_key_shapes(provided_key):
    with pytest.raises(HTTPException) as error:
        await security.require_tenant_context(provided_key)
    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_authentication_query_requires_active_unrevoked_key_and_active_tenant(monkeypatch):
    class CapturingSession(FakeSession):
        async def execute(self, statement):
            self.statement = statement
            return FakeResult(None)

    session = CapturingSession(None)
    monkeypatch.setattr(security, "SessionFactory", lambda: session)
    with pytest.raises(HTTPException) as error:
        await security.require_tenant_context("ak_abc123.secret")

    sql = str(session.statement)
    assert "tenant_api_keys.is_active IS true" in sql
    assert "tenant_api_keys.revoked_at IS NULL" in sql
    assert "tenants.is_active IS true" in sql
    assert error.value.status_code == 401


@pytest.mark.parametrize(
    "required_scope",
    [
        "support:investigate",
        "support:review",
        "support:customer:reply",
        "support:memory:read",
        "support:memory:write",
        "support:memory:delete",
        "support:memory:export",
        "support:memory:consent",
        "support:memory:purge",
        "admin:keys:manage",
    ],
)
@pytest.mark.asyncio
async def test_each_privileged_scope_rejects_an_unrelated_scope(required_scope):
    dependency = security.require_scope(required_scope)
    auth = security.AuthContext(
        tenant_id="tenant-a",
        key_id=uuid4(),
        scopes=frozenset({"support:read"}),
    )
    with pytest.raises(HTTPException) as error:
        await dependency(auth)
    assert error.value.status_code == 403
    assert error.value.detail == "Insufficient API key scope"


@pytest.mark.parametrize(
    "required_scope",
    ["support:investigate", "support:review", "support:memory:purge", "admin:keys:manage"],
)
@pytest.mark.asyncio
async def test_scope_dependency_does_not_mutate_granted_scopes(required_scope):
    granted = frozenset({"support:read", required_scope})
    auth = security.AuthContext(tenant_id="tenant-a", key_id=uuid4(), scopes=granted)
    dependency = security.require_scope(required_scope)
    assert await dependency(auth) is auth
    assert auth.scopes == granted
