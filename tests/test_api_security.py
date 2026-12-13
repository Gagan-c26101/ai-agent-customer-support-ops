import pytest
from fastapi import HTTPException
from pydantic import SecretStr

from app.core import security


@pytest.mark.asyncio
async def test_api_key_accepts_matching_secret(monkeypatch):
    monkeypatch.setattr(security.settings, "api_key", SecretStr("test-secret"))
    assert await security.require_api_key("test-secret") is None


@pytest.mark.asyncio
async def test_api_key_rejects_missing_key(monkeypatch):
    monkeypatch.setattr(security.settings, "api_key", SecretStr("test-secret"))
    with pytest.raises(HTTPException) as error:
        await security.require_api_key(None)
    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_api_key_fails_closed_when_not_configured(monkeypatch):
    monkeypatch.setattr(security.settings, "api_key", None)
    with pytest.raises(HTTPException) as error:
        await security.require_api_key("anything")
    assert error.value.status_code == 503
