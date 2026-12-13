import secrets

from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyHeader

from app.core.config import settings

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def require_api_key(provided_key: str | None = Depends(api_key_header)) -> None:
    """Service-level authentication; tenant identity/RBAC is a release milestone."""
    configured = settings.api_key
    if configured is None:
        raise HTTPException(status_code=503, detail="API authentication is not configured")
    expected = configured.get_secret_value()
    if provided_key is None or not secrets.compare_digest(provided_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
            headers={"WWW-Authenticate": "ApiKey"},
        )
