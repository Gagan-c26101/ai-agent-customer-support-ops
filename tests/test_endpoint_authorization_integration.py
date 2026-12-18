import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from starlette.requests import Request

from app.api.schemas import HumanReviewRequest
from app.core.security import AuthContext
from app.db.models import AuditEvent, IdempotencyRecord, SupportCase, Tenant
from app.db.session import SessionFactory, set_tenant_context
from app.main import list_review_queue, review_support_case


pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="PostgreSQL endpoint authorization tests require DATABASE_URL",
)


async def create_tenant(tenant_id: str) -> None:
    async with SessionFactory() as session:
        session.add(Tenant(id=tenant_id, display_name="Endpoint Authorization"))
        await session.commit()


async def cleanup_tenant(tenant_id: str) -> None:
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        await session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.tenant_id == tenant_id))
        await session.execute(delete(AuditEvent).where(AuditEvent.tenant_id == tenant_id))
        await session.execute(delete(SupportCase).where(SupportCase.tenant_id == tenant_id))
        await session.commit()
    async with SessionFactory() as session:
        await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await session.commit()


class GraphMustNotRun:
    async def aget_state(self, _config):
        raise AssertionError("Cross-tenant review must not inspect the graph")

    async def ainvoke(self, *_args, **_kwargs):
        raise AssertionError("Cross-tenant review must not resume the graph")


@pytest.mark.asyncio
async def test_review_endpoint_hides_case_owned_by_another_tenant():
    owner_tenant = f"review-owner-{uuid4()}"
    caller_tenant = f"review-caller-{uuid4()}"
    case_id = uuid4()
    await create_tenant(owner_tenant)
    await create_tenant(caller_tenant)
    request = Request({
        "type": "http",
        "method": "POST",
        "path": f"/api/v1/support/cases/{case_id}/review",
        "headers": [],
        "query_string": b"",
        "app": SimpleNamespace(state=SimpleNamespace(support_graph=GraphMustNotRun())),
        "state": {"request_id": "cross-tenant-review-test"},
    })

    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, owner_tenant)
            session.add(SupportCase(
                id=case_id,
                tenant_id=owner_tenant,
                customer_id="customer_review_owner",
                channel="email",
                status="awaiting_human_review",
                request_text="Owner tenant's private support case",
            ))
            await session.commit()

        caller_auth = AuthContext(
            tenant_id=caller_tenant,
            key_id=uuid4(),
            scopes=frozenset({"support:review"}),
        )
        with pytest.raises(HTTPException) as error:
            await review_support_case(
                case_id,
                HumanReviewRequest(decision="approve", note="Unauthorized attempt"),
                request,
                caller_auth,
            )
        assert error.value.status_code == 404

        async with SessionFactory() as session:
            await set_tenant_context(session, owner_tenant)
            case = await session.get(SupportCase, case_id)
            assert case is not None
            assert case.status == "awaiting_human_review"
            assert case.review_decision is None
            assert case.reviewed_by is None
            events = (await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.tenant_id == owner_tenant,
                    AuditEvent.resource_id == str(case_id),
                )
            )).all()
            assert events == []
    finally:
        await cleanup_tenant(owner_tenant)
        await cleanup_tenant(caller_tenant)


@pytest.mark.asyncio
async def test_review_queue_returns_only_cases_for_authenticated_tenant():
    owner_tenant = f"queue-owner-{uuid4()}"
    other_tenant = f"queue-other-{uuid4()}"
    owner_case_id = uuid4()
    foreign_case_id = uuid4()
    await create_tenant(owner_tenant)
    await create_tenant(other_tenant)

    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, owner_tenant)
            session.add(SupportCase(
                id=owner_case_id,
                tenant_id=owner_tenant,
                customer_id="customer_queue_owner",
                channel="email",
                status="awaiting_human_review",
                request_text="Owner tenant case",
            ))
            await session.commit()

        async with SessionFactory() as session:
            await set_tenant_context(session, other_tenant)
            session.add(SupportCase(
                id=foreign_case_id,
                tenant_id=other_tenant,
                customer_id="customer_queue_foreign",
                channel="email",
                status="awaiting_human_review",
                request_text="Foreign tenant case must not leak",
            ))
            await session.commit()

        owner_auth = AuthContext(
            tenant_id=owner_tenant,
            key_id=uuid4(),
            scopes=frozenset({"support:review"}),
        )
        items = await list_review_queue("all", 50, 0, owner_auth)
        assert [item.case_id for item in items] == [owner_case_id]
        assert foreign_case_id not in {item.case_id for item in items}
        assert all(item.customer_id != "customer_queue_foreign" for item in items)
    finally:
        await cleanup_tenant(owner_tenant)
        await cleanup_tenant(other_tenant)
