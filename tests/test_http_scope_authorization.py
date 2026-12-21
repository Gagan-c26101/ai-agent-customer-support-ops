from uuid import uuid4

import httpx
import pytest

from app.core.security import AuthContext, require_tenant_context
from app.main import app


@pytest.mark.parametrize(
    ("method", "path", "required_scope", "json_body", "headers"),
    [
        (
            "POST",
            "/api/v1/support/investigate",
            "support:investigate",
            {"customer_id": "customer_123", "message": "Please check my payment."},
            {"Idempotency-Key": "missing-scope-case-01"},
        ),
        (
            "POST",
            f"/api/v1/support/cases/{uuid4()}/review",
            "support:review",
            {"decision": "approve", "note": "Reviewed"},
            {},
        ),
        ("GET", "/api/v1/support/reviews", "support:review", None, {}),
        (
            "PUT",
            f"/api/v1/support/cases/{uuid4()}/assignment",
            "support:review",
            {"reviewer_key_id": None},
            {},
        ),
        (
            "POST",
            f"/api/v1/support/cases/{uuid4()}/customer-reply",
            "support:customer:reply",
            {"message": "Here is the requested reference."},
            {"Idempotency-Key": "missing-scope-reply-01"},
        ),
        ("GET", "/api/v1/customers/customer_123/memory", "support:memory:read", None, {}),
        (
            "POST",
            "/api/v1/customers/customer_123/memory",
            "support:memory:write",
            {
                "memory_key": "preferred_language",
                "category": "communication_preference",
                "value": "English",
                "consent_confirmed": True,
                "consent_note": "Customer opted in",
            },
            {},
        ),
        (
            "DELETE",
            "/api/v1/customers/customer_123/memory/preferred_language",
            "support:memory:delete",
            None,
            {},
        ),
        (
            "GET",
            "/api/v1/customers/customer_123/memory/export",
            "support:memory:export",
            None,
            {},
        ),
        (
            "POST",
            "/api/v1/customers/customer_123/memory/consent",
            "support:memory:consent",
            {"consent_confirmed": True, "consent_note": "Customer opted in"},
            {},
        ),
        (
            "POST",
            "/api/v1/customers/customer_123/memory/consent/withdraw",
            "support:memory:consent",
            None,
            {},
        ),
        ("DELETE", "/api/v1/customers/customer_123/memory", "support:memory:purge", None, {}),
        (
            "GET",
            "/api/v1/admin/api-keys",
            "admin:keys:manage",
            None,
            {},
        ),
    ],
)
@pytest.mark.asyncio
async def test_protected_http_endpoints_reject_missing_scope(
    method, path, required_scope, json_body, headers
):
    auth = AuthContext(
        tenant_id="http-scope-test-tenant",
        key_id=uuid4(),
        scopes=frozenset({"support:read"}),
    )

    async def provide_auth():
        return auth

    previous_override = app.dependency_overrides.get(require_tenant_context)
    app.dependency_overrides[require_tenant_context] = provide_auth
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.request(
                method,
                path,
                json=json_body,
                headers=headers,
            )
        assert response.status_code == 403, (
            f"{method} {path} requiring {required_scope} returned "
            f"{response.status_code}: {response.text}"
        )
        assert response.json()["detail"] == "Insufficient API key scope"
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(require_tenant_context, None)
        else:
            app.dependency_overrides[require_tenant_context] = previous_override
