import hashlib
from uuid import uuid4

import pytest
from pydantic import ValidationError
from fastapi import HTTPException

from app.api.admin_keys import APIKeyCreate, _authorize_grants, _new_secret


def test_generated_api_key_contains_high_entropy_secret_and_stored_digest():
    plaintext, prefix, digest = _new_secret()
    assert plaintext.startswith(f"ak_{prefix}.")
    secret = plaintext.split(".", 1)[1]
    assert len(secret) >= 40
    assert digest == hashlib.sha256(secret.encode("utf-8")).hexdigest()
    assert digest != secret


def test_api_key_create_rejects_duplicate_scopes():
    with pytest.raises(ValidationError):
        APIKeyCreate(scopes=["support:investigate", "support:investigate"])


def test_api_key_create_rejects_unknown_scope():
    with pytest.raises(ValidationError):
        APIKeyCreate(scopes=["tenant:delete-all"])


def test_api_key_create_bounds_expiry():
    with pytest.raises(ValidationError):
        APIKeyCreate(scopes=["support:investigate"], expires_in_days=366)


def test_administrator_cannot_grant_scopes_it_does_not_have():
    from app.core.security import AuthContext

    auth = AuthContext(
        tenant_id="tenant-a",
        key_id=uuid4(),
        scopes=frozenset({"admin:keys:manage", "support:investigate"}),
    )
    with pytest.raises(HTTPException) as error:
        _authorize_grants(["support:review"], auth)
    assert error.value.status_code == 403


def test_administrator_can_grant_only_its_own_scopes():
    from app.core.security import AuthContext

    auth = AuthContext(
        tenant_id="tenant-a",
        key_id=uuid4(),
        scopes=frozenset({"admin:keys:manage", "support:investigate"}),
    )
    _authorize_grants(["support:investigate"], auth)
