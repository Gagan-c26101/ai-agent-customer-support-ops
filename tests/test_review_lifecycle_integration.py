import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from starlette.requests import Request

from app.api.schemas import CustomerReplyRequest, HumanReviewRequest, ReviewerAssignmentRequest
from app.core.security import AuthContext
from app.db.models import AuditEvent, IdempotencyRecord, SupportCase, Tenant, TenantAPIKey
from app.db.session import SessionFactory, set_tenant_context
from app.main import assign_support_case, resume_after_customer_reply, review_support_case


pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="PostgreSQL lifecycle integration tests require DATABASE_URL",
)


async def create_tenant(tenant_id: str) -> None:
    async with SessionFactory() as session:
        session.add(Tenant(id=tenant_id, display_name="Review Lifecycle Integration"))
        await session.commit()


async def cleanup_tenant(tenant_id: str) -> None:
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        await session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.tenant_id == tenant_id))
        await session.execute(delete(AuditEvent).where(AuditEvent.tenant_id == tenant_id))
        await session.execute(delete(SupportCase).where(SupportCase.tenant_id == tenant_id))
        await session.execute(delete(TenantAPIKey).where(TenantAPIKey.tenant_id == tenant_id))
        await session.commit()
    async with SessionFactory() as session:
        await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await session.commit()


@pytest.mark.asyncio
async def test_reviewer_assignment_persists_and_audits_assignment_and_unassignment():
    tenant_id = f"review-assignment-{uuid4()}"
    case_id = uuid4()
    reviewer_id = uuid4()
    actor_id = uuid4()
    await create_tenant(tenant_id)

    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            session.add_all([
                TenantAPIKey(
                    id=reviewer_id,
                    tenant_id=tenant_id,
                    key_prefix=f"rv{uuid4().hex[:10]}",
                    key_hash="a" * 64,
                    scopes=["support:review"],
                ),
                SupportCase(
                    id=case_id,
                    tenant_id=tenant_id,
                    customer_id="customer_123",
                    channel="live_chat",
                    status="awaiting_human_review",
                    request_text="Please investigate this payment.",
                    review_reason="Payment reconciliation requires review",
                ),
            ])
            await session.commit()

        auth = AuthContext(tenant_id=tenant_id, key_id=actor_id, scopes=frozenset({"support:review"}))
        assigned = await assign_support_case(
            case_id, ReviewerAssignmentRequest(reviewer_key_id=reviewer_id), auth
        )
        assert assigned.assigned_reviewer == str(reviewer_id)

        unassigned = await assign_support_case(
            case_id, ReviewerAssignmentRequest(reviewer_key_id=None), auth
        )
        assert unassigned.assigned_reviewer is None

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            case = await session.get(SupportCase, case_id)
            events = (
                await session.scalars(
                    select(AuditEvent)
                    .where(AuditEvent.tenant_id == tenant_id, AuditEvent.resource_id == str(case_id))
                    .order_by(AuditEvent.created_at)
                )
            ).all()
            assert case is not None
            assert case.assigned_reviewer is None
            assert [event.event_type for event in events] == [
                "support.case.assigned",
                "support.case.unassigned",
            ]
    finally:
        await cleanup_tenant(tenant_id)


class FakeSupportGraph:
    def __init__(self):
        self.calls = []

    async def ainvoke(self, state, config):
        self.calls.append((state, config))
        return {
            "issue_type": "account_access",
            "diagnosis": "The customer supplied the requested account details.",
            "response": "Thank you. We have updated the case.",
            "status": "resolved",
            "priority": "normal",
            "confidence": 0.95,
            "case_summary": "Account access follow-up",
            "model_provider": "deterministic",
        }


@pytest.mark.asyncio
async def test_customer_reply_resumes_persists_audits_and_replays_idempotently():
    tenant_id = f"customer-reply-{uuid4()}"
    case_id = uuid4()
    actor_id = uuid4()
    idempotency_key = "customer-reply-123"
    await create_tenant(tenant_id)
    graph = FakeSupportGraph()
    request_app = SimpleNamespace(state=SimpleNamespace(support_graph=graph))
    request = Request({
        "type": "http",
        "method": "POST",
        "path": f"/api/v1/support/cases/{case_id}/customer-reply",
        "headers": [],
        "query_string": b"",
        "app": request_app,
        "state": {"request_id": "review-lifecycle-test"},
    })
    auth = AuthContext(
        tenant_id=tenant_id,
        key_id=actor_id,
        scopes=frozenset({"support:customer:reply"}),
    )
    payload = CustomerReplyRequest(message="The bank reference is now available.")

    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            session.add(SupportCase(
                id=case_id,
                tenant_id=tenant_id,
                customer_id="customer_456",
                channel="email",
                status="awaiting_customer",
                request_text="Please provide the bank reference.",
                response_text="We need one more detail.",
            ))
            await session.commit()

        first = await resume_after_customer_reply(
            case_id, payload, request, idempotency_key, auth
        )
        replay = await resume_after_customer_reply(
            case_id, payload, request, idempotency_key, auth
        )

        assert first.status == "resolved"
        assert replay.model_dump(mode="json") == first.model_dump(mode="json")
        assert len(graph.calls) == 1
        state, config = graph.calls[0]
        assert "Customer follow-up: The bank reference is now available." in state["message"]
        assert config["configurable"]["thread_id"] == f"{tenant_id}:{case_id}"

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            case = await session.get(SupportCase, case_id)
            record = await session.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.tenant_id == tenant_id,
                    IdempotencyRecord.idempotency_key == f"reply:{idempotency_key}",
                )
            )
            events = (
                await session.scalars(
                    select(AuditEvent).where(
                        AuditEvent.tenant_id == tenant_id,
                        AuditEvent.resource_id == str(case_id),
                    )
                )
            ).all()
            assert case is not None
            assert case.status == "resolved"
            assert "Customer follow-up:" in case.request_text
            assert record is not None
            assert record.status == "completed"
            assert record.response_json["status"] == "resolved"
            assert [event.event_type for event in events] == ["support.case.customer_replied"]
    finally:
        await cleanup_tenant(tenant_id)


@pytest.mark.asyncio
async def test_customer_reply_rejects_case_from_another_tenant():
    owner_tenant = f"customer-reply-owner-{uuid4()}"
    other_tenant = f"customer-reply-other-{uuid4()}"
    case_id = uuid4()
    await create_tenant(owner_tenant)
    await create_tenant(other_tenant)
    request = Request({
        "type": "http",
        "method": "POST",
        "path": f"/api/v1/support/cases/{case_id}/customer-reply",
        "headers": [],
        "query_string": b"",
        "app": SimpleNamespace(state=SimpleNamespace(support_graph=FakeSupportGraph())),
        "state": {"request_id": "review-lifecycle-test"},
    })
    auth = AuthContext(
        tenant_id=other_tenant,
        key_id=uuid4(),
        scopes=frozenset({"support:customer:reply"}),
    )

    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, owner_tenant)
            session.add(SupportCase(
                id=case_id,
                tenant_id=owner_tenant,
                customer_id="customer_789",
                channel="web_form",
                status="awaiting_customer",
                request_text="Original request.",
            ))
            await session.commit()

        with pytest.raises(HTTPException) as error:
            await resume_after_customer_reply(
                case_id,
                CustomerReplyRequest(message="Here is the additional information."),
                request,
                "cross-tenant-reply",
                auth,
            )
        assert error.value.status_code == 404
    finally:
        await cleanup_tenant(owner_tenant)
        await cleanup_tenant(other_tenant)



@pytest.mark.asyncio
async def test_assignment_rejects_cross_tenant_case_and_reviewer_key():
    owner_tenant = f"assignment-owner-{uuid4()}"
    other_tenant = f"assignment-other-{uuid4()}"
    case_id = uuid4()
    foreign_reviewer_id = uuid4()
    await create_tenant(owner_tenant)
    await create_tenant(other_tenant)

    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, owner_tenant)
            session.add(SupportCase(
                id=case_id,
                tenant_id=owner_tenant,
                customer_id="customer_assignment",
                channel="email",
                status="awaiting_human_review",
                request_text="Please review this support case.",
            ))
            await session.commit()

        async with SessionFactory() as session:
            await set_tenant_context(session, other_tenant)
            session.add(TenantAPIKey(
                id=foreign_reviewer_id,
                tenant_id=other_tenant,
                key_prefix=f"fr{uuid4().hex[:10]}",
                key_hash="b" * 64,
                scopes=["support:review"],
            ))
            await session.commit()

        owner_auth = AuthContext(
            tenant_id=owner_tenant,
            key_id=uuid4(),
            scopes=frozenset({"support:review"}),
        )
        with pytest.raises(HTTPException) as foreign_reviewer_error:
            await assign_support_case(
                case_id,
                ReviewerAssignmentRequest(reviewer_key_id=foreign_reviewer_id),
                owner_auth,
            )
        assert foreign_reviewer_error.value.status_code == 422

        foreign_auth = AuthContext(
            tenant_id=other_tenant,
            key_id=uuid4(),
            scopes=frozenset({"support:review"}),
        )
        with pytest.raises(HTTPException) as foreign_case_error:
            await assign_support_case(
                case_id,
                ReviewerAssignmentRequest(reviewer_key_id=None),
                foreign_auth,
            )
        assert foreign_case_error.value.status_code == 404
    finally:
        await cleanup_tenant(owner_tenant)
        await cleanup_tenant(other_tenant)



@pytest.mark.asyncio
async def test_only_assigned_reviewer_can_decide_case():
    tenant_id = f"review-decision-{uuid4()}"
    case_id = uuid4()
    assigned_reviewer_id = uuid4()
    other_reviewer_id = uuid4()
    await create_tenant(tenant_id)

    class UnusedGraph:
        async def aget_state(self, _config):
            raise AssertionError("Graph must not be accessed by an unassigned reviewer")

        async def ainvoke(self, *_args, **_kwargs):
            raise AssertionError("Graph must not be resumed by an unassigned reviewer")

    request = Request({
        "type": "http",
        "method": "POST",
        "path": f"/api/v1/support/cases/{case_id}/review",
        "headers": [],
        "query_string": b"",
        "app": SimpleNamespace(state=SimpleNamespace(support_graph=UnusedGraph())),
        "state": {"request_id": "review-assignment-authorization-test"},
    })
    auth = AuthContext(
        tenant_id=tenant_id,
        key_id=other_reviewer_id,
        scopes=frozenset({"support:review"}),
    )

    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            session.add(SupportCase(
                id=case_id,
                tenant_id=tenant_id,
                customer_id="customer_review_auth",
                channel="email",
                status="awaiting_human_review",
                request_text="Please review this payment case.",
                assigned_reviewer=str(assigned_reviewer_id),
            ))
            await session.commit()

        with pytest.raises(HTTPException) as error:
            await review_support_case(
                case_id,
                HumanReviewRequest(decision="approve", note="Reviewed"),
                request,
                auth,
            )
        assert error.value.status_code == 403

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            case = await session.get(SupportCase, case_id)
            assert case is not None
            assert case.status == "awaiting_human_review"
            assert case.review_decision is None
            assert case.reviewed_by is None
    finally:
        await cleanup_tenant(tenant_id)



@pytest.mark.parametrize("key_state", ["inactive", "revoked", "expired", "missing_scope"])
@pytest.mark.asyncio
async def test_assignment_rejects_unusable_reviewer_keys(key_state):
    tenant_id = f"assignment-invalid-{uuid4()}"
    case_id = uuid4()
    reviewer_id = uuid4()
    await create_tenant(tenant_id)

    reviewer_values = {
        "id": reviewer_id,
        "tenant_id": tenant_id,
        "key_prefix": f"iv{uuid4().hex[:10]}",
        "key_hash": "c" * 64,
        "scopes": ["support:review"],
        "is_active": True,
        "revoked_at": None,
        "expires_at": None,
    }
    if key_state == "inactive":
        reviewer_values["is_active"] = False
    elif key_state == "revoked":
        reviewer_values["revoked_at"] = datetime.now(timezone.utc)
    elif key_state == "expired":
        reviewer_values["expires_at"] = datetime.now(timezone.utc) - timedelta(minutes=1)
    elif key_state == "missing_scope":
        reviewer_values["scopes"] = ["support:investigate"]

    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            session.add_all([
                TenantAPIKey(**reviewer_values),
                SupportCase(
                    id=case_id,
                    tenant_id=tenant_id,
                    customer_id="customer_invalid_reviewer",
                    channel="email",
                    status="awaiting_human_review",
                    request_text="Please review this support case.",
                ),
            ])
            await session.commit()

        auth = AuthContext(
            tenant_id=tenant_id,
            key_id=uuid4(),
            scopes=frozenset({"support:review"}),
        )
        with pytest.raises(HTTPException) as error:
            await assign_support_case(
                case_id,
                ReviewerAssignmentRequest(reviewer_key_id=reviewer_id),
                auth,
            )
        assert error.value.status_code == 422

        async with SessionFactory() as session:
            await set_tenant_context(session, tenant_id)
            case = await session.get(SupportCase, case_id)
            assert case is not None
            assert case.assigned_reviewer is None
    finally:
        await cleanup_tenant(tenant_id)
