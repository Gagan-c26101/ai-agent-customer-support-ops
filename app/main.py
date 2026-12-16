import hashlib
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Request
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from sqlalchemy import desc, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
import structlog

from app.agents.graph import build_graph
from app.api.admin_keys import router as admin_keys_router
from app.api.schemas import (
    CustomerMemoryConsentRequest, CustomerMemoryExport, CustomerMemoryItem, CustomerMemoryWrite, CustomerReplyRequest, HumanReviewRequest, ReviewerAssignmentRequest, ReviewQueueItem, SupportRequest, SupportResponse,
)
from app.core.config import settings
from app.core.checkpoint_security import build_checkpoint_serializer
from app.core.logging import configure_logging
from app.core.security import AuthContext, require_scope
from app.db.models import AuditEvent, IdempotencyRecord, SupportCase, TenantAPIKey
from app.tools.customer_memory import (
    ConsentWithdrawnError, delete_customer_memory, export_customer_memory, get_customer_memory_context, grant_customer_memory_consent, purge_customer_memory, save_customer_memory, withdraw_customer_memory_consent,
)
from app.db.session import SessionFactory, engine, set_tenant_context

configure_logging()
logger = structlog.get_logger()
IDEMPOTENCY_LEASE_SECONDS = 300


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        checkpoint_serde = build_checkpoint_serializer(
            settings.checkpoint_encryption_keys,
            settings.checkpoint_encryption_active_key_id,
            settings.app_env,
        )
        async with AsyncPostgresSaver.from_conn_string(
            settings.checkpoint_db_uri,
            serde=checkpoint_serde,
        ) as checkpointer:
            await checkpointer.setup()
            app.state.support_graph = build_graph(checkpointer=checkpointer)
            yield
    finally:
        await engine.dispose()


app = FastAPI(
    title=settings.app_name,
    version="0.7.0",
    description="Tenant-scoped LangGraph support operations with resumable human review",
    lifespan=lifespan,
)
app.include_router(admin_keys_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type", "X-API-Key", "X-Request-ID", "Idempotency-Key"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid4())
    request.state.request_id = request_id
    structlog.contextvars.bind_contextvars(request_id=request_id)
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        structlog.contextvars.clear_contextvars()


@app.get("/health/live", tags=["health"])
async def liveness():
    return {"status": "alive"}


@app.get("/health/ready", tags=["health"])
async def readiness():
    try:
        async with engine.connect() as connection:
            from sqlalchemy import text
            await connection.execute(text("SELECT 1"))
    except Exception as exc:
        logger.exception("readiness_check_failed")
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ready", "database": "connected"}


@app.post(
    "/api/v1/customers/{customer_id}/memory",
    response_model=CustomerMemoryItem,
    tags=["customer memory"],
)
async def write_customer_memory(
    payload: CustomerMemoryWrite,
    customer_id: str = Path(pattern=r"^[A-Za-z0-9_-]{3,64}$"),
    auth: AuthContext = Depends(require_scope("support:memory:write")),
):
    """Persist one explicitly consented, non-sensitive memory with bounded retention."""
    try:
        result = await save_customer_memory(
            tenant_id=auth.tenant_id,
            customer_id=customer_id,
            memory_key=payload.memory_key,
            category=payload.category,
            value=payload.value,
            consented_by=auth.key_id,
            consent_note=payload.consent_note,
            expires_in_days=payload.expires_in_days,
        )
        return CustomerMemoryItem(**result)
    except ConsentWithdrawnError as exc:
        raise HTTPException(status_code=409, detail="Customer memory consent has been withdrawn") from exc
    except RuntimeError as exc:
        logger.warning("customer_memory_encryption_unavailable", tenant_id=auth.tenant_id, error=str(exc))
        raise HTTPException(status_code=503, detail="Customer memory encryption is not configured") from exc
    except Exception:
        logger.exception("customer_memory_write_failed", tenant_id=auth.tenant_id)
        raise HTTPException(status_code=500, detail="Unable to save customer memory")


@app.get(
    "/api/v1/customers/{customer_id}/memory",
    response_model=list[CustomerMemoryItem],
    tags=["customer memory"],
)
async def read_customer_memory(
    customer_id: str = Path(pattern=r"^[A-Za-z0-9_-]{3,64}$"),
    auth: AuthContext = Depends(require_scope("support:memory:read")),
):
    """List only active, unexpired memory for the authenticated tenant/customer."""
    items = await get_customer_memory_context(
        tenant_id=auth.tenant_id,
        customer_id=customer_id,
        actor_type=f"api_key:{auth.key_id}",
    )
    return [CustomerMemoryItem(**item) for item in items]


@app.delete(
    "/api/v1/customers/{customer_id}/memory/{memory_key}",
    tags=["customer memory"],
)
async def remove_customer_memory(
    customer_id: str = Path(pattern=r"^[A-Za-z0-9_-]{3,64}$"),
    memory_key: str = Path(pattern=r"^[a-z][a-z0-9_]{2,63}$"),
    auth: AuthContext = Depends(require_scope("support:memory:delete")),
):
    """Delete a single memory item within the authenticated tenant/customer boundary."""
    deleted = await delete_customer_memory(
        tenant_id=auth.tenant_id,
        customer_id=customer_id,
        memory_key=memory_key,
        actor_type=f"api_key:{auth.key_id}",
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Customer memory not found")
    return {"deleted": True}


@app.get("/api/v1/customers/{customer_id}/memory/export", response_model=CustomerMemoryExport, tags=["customer memory"])
async def export_customer_memory_route(customer_id: str = Path(pattern=r"^[A-Za-z0-9_-]{3,64}$"),
    auth: AuthContext = Depends(require_scope("support:memory:export"))):
    items = await export_customer_memory(auth.tenant_id, customer_id, f"api_key:{auth.key_id}")
    return CustomerMemoryExport(customer_id=customer_id, exported_at=datetime.now(timezone.utc), items=items)


@app.post("/api/v1/customers/{customer_id}/memory/consent", tags=["customer memory"])
async def grant_customer_memory_consent_route(payload: CustomerMemoryConsentRequest,
    customer_id: str = Path(pattern=r"^[A-Za-z0-9_-]{3,64}$"),
    auth: AuthContext = Depends(require_scope("support:memory:consent"))):
    await grant_customer_memory_consent(tenant_id=auth.tenant_id, customer_id=customer_id,
        consented_by=auth.key_id, consent_note=payload.consent_note, actor_type=f"api_key:{auth.key_id}")
    return {"customer_id": customer_id, "consent": "active"}


@app.post("/api/v1/customers/{customer_id}/memory/consent/withdraw", tags=["customer memory"])
async def withdraw_customer_memory_consent_route(customer_id: str = Path(pattern=r"^[A-Za-z0-9_-]{3,64}$"),
    auth: AuthContext = Depends(require_scope("support:memory:consent"))):
    count = await withdraw_customer_memory_consent(tenant_id=auth.tenant_id, customer_id=customer_id,
        actor_type=f"api_key:{auth.key_id}")
    return {"customer_id": customer_id, "consent": "withdrawn", "deleted_memories": count}


@app.delete("/api/v1/customers/{customer_id}/memory", tags=["customer memory"])
async def purge_customer_memory_route(customer_id: str = Path(pattern=r"^[A-Za-z0-9_-]{3,64}$"),
    auth: AuthContext = Depends(require_scope("support:memory:purge"))):
    count = await purge_customer_memory(tenant_id=auth.tenant_id, customer_id=customer_id,
        actor_type=f"api_key:{auth.key_id}")
    return {"customer_id": customer_id, "purged": True, "deleted_memories": count}


async def reserve_idempotency(
    tenant_id: str,
    idempotency_key: str,
    request_hash: str,
) -> tuple[UUID, dict | None]:
    """Reserve a tenant/key pair or return the already committed response."""
    now = datetime.now(timezone.utc)
    proposed_case_id = uuid4()
    async with SessionFactory() as session:
        await set_tenant_context(session, tenant_id)
        statement = (
            pg_insert(IdempotencyRecord)
            .values(
                tenant_id=tenant_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                case_id=proposed_case_id,
                status="in_progress",
                lease_expires_at=now + timedelta(seconds=IDEMPOTENCY_LEASE_SECONDS),
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "idempotency_key"])
            .returning(IdempotencyRecord.case_id)
        )
        inserted_case_id = (await session.execute(statement)).scalar_one_or_none()
        if inserted_case_id is not None:
            await session.commit()
            return inserted_case_id, None

        existing = await session.scalar(
            select(IdempotencyRecord)
            .where(
                IdempotencyRecord.tenant_id == tenant_id,
                IdempotencyRecord.idempotency_key == idempotency_key,
            )
            .with_for_update()
        )
        if existing is None:
            raise HTTPException(status_code=503, detail="Unable to reserve request. Retry shortly.")
        if existing.request_hash != request_hash:
            raise HTTPException(status_code=409, detail="This Idempotency-Key was already used with a different request body.")
        if existing.status == "completed" and existing.response_json is not None:
            return existing.case_id, existing.response_json
        if existing.lease_expires_at > now:
            raise HTTPException(
                status_code=409,
                detail="A request with this Idempotency-Key is still processing. Retry shortly.",
                headers={"Retry-After": "5"},
            )
        existing.status = "in_progress"
        existing.lease_expires_at = now + timedelta(seconds=IDEMPOTENCY_LEASE_SECONDS)
        await session.commit()
        return existing.case_id, None


def response_from_state(case_id: UUID, thread_id: str, result: dict, pending: bool = False) -> SupportResponse:
    status = "awaiting_human_review" if pending else result.get("status", "unknown")
    return SupportResponse(
        case_id=case_id,
        thread_id=thread_id,
        issue_type=result.get("issue_type", "unknown"),
        diagnosis=result.get("diagnosis", ""),
        response=(
            "This case is awaiting an authorized human review. No payment, refund, or wallet action has been performed."
            if pending else result.get("response", "")
        ),
        status=status,
        needs_human_review=pending or result.get("needs_human_review", False),
        review_reason=result.get("review_reason") or (
            "Sensitive refund/duplicate-charge request" if result.get("issue_type") == "refund_or_duplicate_charge"
            else "Critical-priority case requires an operations review" if result.get("priority") == "critical"
            else "Payment reconciliation requires an operations review" if pending else None
        ),
        transaction=result.get("transaction", {}),
        priority=result.get("priority", "normal"),
        confidence=result.get("confidence", 0.5),
        case_summary=result.get("case_summary", ""),
        model_provider=result.get("model_provider", "deterministic"),
        memory_context=result.get("memory_context", []),
    )


@app.post("/api/v1/support/investigate", response_model=SupportResponse, tags=["support"])
async def investigate_support_case(
    payload: SupportRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
    auth: AuthContext = Depends(require_scope("support:investigate")),
):
    if len(payload.message) > settings.max_request_chars:
        raise HTTPException(status_code=413, detail="Support request is too large")
    canonical_request = json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    request_hash = hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()

    try:
        case_id, cached_response = await reserve_idempotency(auth.tenant_id, idempotency_key, request_hash)
        if cached_response is not None:
            return SupportResponse.model_validate(cached_response)

        thread_id = f"{auth.tenant_id}:{case_id}"
        result = await request.app.state.support_graph.ainvoke(
            {
                "tenant_id": auth.tenant_id,
                "customer_id": payload.customer_id,
                "message": payload.message,
                "channel": payload.channel,
            },
            config={"configurable": {"thread_id": thread_id}},
        )
        pending = bool(result.get("__interrupt__"))
        response = response_from_state(case_id, thread_id, result, pending=pending)
        response_json = response.model_dump(mode="json")

        async with SessionFactory() as session:
            await set_tenant_context(session, auth.tenant_id)
            record = await session.scalar(
                select(IdempotencyRecord)
                .where(
                    IdempotencyRecord.tenant_id == auth.tenant_id,
                    IdempotencyRecord.idempotency_key == idempotency_key,
                )
                .with_for_update()
            )
            if record is None or record.case_id != case_id:
                raise RuntimeError("Idempotency reservation disappeared or changed")
            session.add(SupportCase(
                id=case_id,
                tenant_id=auth.tenant_id,
                customer_id=payload.customer_id,
                channel=payload.channel,
                issue_type=result.get("issue_type"),
                status=response.status,
                request_text=payload.message,
                diagnosis=result.get("diagnosis"),
                response_text=response.response,
                investigation=result.get("transaction", {}),
                review_reason=response.review_reason,
            ))
            session.add(AuditEvent(
                tenant_id=auth.tenant_id,
                actor_type=f"api_key:{auth.key_id}",
                event_type="support.case.awaiting_review" if pending else "support.case.investigated",
                resource_id=str(case_id),
                event_metadata={
                    "issue_type": result.get("issue_type"),
                    "priority": result.get("priority"),
                    "model_provider": result.get("model_provider", "deterministic"),
                    "status": response.status,
                    "needs_human_review": response.needs_human_review,
                    "request_id": request.state.request_id,
                },
            ))
            record.status = "completed"
            record.response_json = response_json
            await session.commit()
        return response
    except HTTPException:
        raise
    except Exception:
        logger.exception("support_workflow_or_persistence_failed", tenant_id=auth.tenant_id)
        raise HTTPException(status_code=500, detail="The support workflow failed. Retry with the same Idempotency-Key.")


@app.post("/api/v1/support/cases/{case_id}/review", response_model=SupportResponse, tags=["human review"])
async def review_support_case(
    case_id: UUID,
    payload: HumanReviewRequest,
    request: Request,
    auth: AuthContext = Depends(require_scope("support:review")),
):
    """Resume a paused graph using a tenant-authorized reviewer decision."""
    thread_id = f"{auth.tenant_id}:{case_id}"
    config = {"configurable": {"thread_id": thread_id}}
    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, auth.tenant_id)
            case = await session.scalar(
                select(SupportCase)
                .where(SupportCase.id == case_id, SupportCase.tenant_id == auth.tenant_id)
                .with_for_update()
            )
            if case is None:
                raise HTTPException(status_code=404, detail="Support case not found")
            if case.status != "awaiting_human_review":
                raise HTTPException(status_code=409, detail="This case is not awaiting human review")
            if case.assigned_reviewer and case.assigned_reviewer != str(auth.key_id):
                raise HTTPException(status_code=403, detail="This case is assigned to another reviewer")

            snapshot = await request.app.state.support_graph.aget_state(config)
            if "human_review" not in snapshot.next:
                raise HTTPException(status_code=409, detail="The workflow is not paused at a review checkpoint")

            result = await request.app.state.support_graph.ainvoke(
                Command(resume={
                    "decision": payload.decision,
                    "note": payload.note,
                    "reviewer_id": str(auth.key_id),
                }),
                config=config,
            )
            response = response_from_state(case_id, thread_id, result)
            case.status = response.status
            case.response_text = response.response
            case.review_decision = payload.decision
            case.review_note = payload.note
            case.reviewed_by = str(auth.key_id)
            case.reviewed_at = datetime.now(timezone.utc)
            case_requests = (await session.scalars(
                select(IdempotencyRecord)
                .where(
                    IdempotencyRecord.tenant_id == auth.tenant_id,
                    IdempotencyRecord.case_id == case_id,
                )
                .with_for_update()
            )).all()
            for case_request in case_requests:
                if case_request.status == "completed":
                    case_request.response_json = response.model_dump(mode="json")
            session.add(AuditEvent(
                tenant_id=auth.tenant_id,
                actor_type=f"api_key:{auth.key_id}",
                event_type="support.case.reviewed",
                resource_id=str(case_id),
                event_metadata={
                    "decision": payload.decision,
                    "note_present": bool(payload.note),
                    "resulting_status": response.status,
                    "request_id": request.state.request_id,
                },
            ))
            await session.commit()
            return response
    except HTTPException:
        raise
    except Exception:
        logger.exception("support_case_review_failed", tenant_id=auth.tenant_id, case_id=str(case_id))
        raise HTTPException(status_code=500, detail="Unable to resume the support case. Contact an administrator.")


@app.get("/api/v1/support/reviews", response_model=list[ReviewQueueItem], tags=["human review"])
async def list_review_queue(
    status_filter: str = "awaiting_human_review",
    limit: int = 50,
    offset: int = 0,
    auth: AuthContext = Depends(require_scope("support:review")),
):
    """Return a paginated review queue scoped to the authenticated tenant."""
    allowed_statuses = {"awaiting_human_review", "awaiting_customer", "all"}
    if status_filter not in allowed_statuses:
        raise HTTPException(status_code=422, detail="Unsupported review queue status")
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(status_code=422, detail="Invalid pagination parameters")
    async with SessionFactory() as session:
        await set_tenant_context(session, auth.tenant_id)
        query = select(SupportCase).where(SupportCase.tenant_id == auth.tenant_id)
        if status_filter != "all":
            query = query.where(SupportCase.status == status_filter)
        else:
            query = query.where(SupportCase.status.in_(["awaiting_human_review", "awaiting_customer"]))
        cases = (await session.scalars(
            query.order_by(desc(SupportCase.created_at)).limit(limit).offset(offset)
        )).all()
        return [
            ReviewQueueItem(
                case_id=case.id,
                customer_id=case.customer_id,
                issue_type=case.issue_type,
                status=case.status,
                priority="review",
                assigned_reviewer=case.assigned_reviewer,
                review_reason=case.review_reason,
                request_text=case.request_text,
                created_at=case.created_at,
            )
            for case in cases
        ]


@app.post(
    "/api/v1/support/cases/{case_id}/customer-reply",
    response_model=SupportResponse,
    tags=["human review"],
)
async def resume_after_customer_reply(
    case_id: UUID,
    payload: CustomerReplyRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=120),
    auth: AuthContext = Depends(require_scope("support:customer:reply")),
):
    """Append a customer reply and resume the case's existing LangGraph thread."""
    reply_key = f"reply:{idempotency_key}"
    request_hash = hashlib.sha256(payload.message.strip().encode("utf-8")).hexdigest()
    thread_id = f"{auth.tenant_id}:{case_id}"
    try:
        async with SessionFactory() as session:
            await set_tenant_context(session, auth.tenant_id)
            case = await session.scalar(
                select(SupportCase)
                .where(SupportCase.id == case_id, SupportCase.tenant_id == auth.tenant_id)
                .with_for_update()
            )
            if case is None:
                raise HTTPException(status_code=404, detail="Support case not found")
            if case.status != "awaiting_customer":
                raise HTTPException(status_code=409, detail="This case is not awaiting a customer reply")

            statement = (
                pg_insert(IdempotencyRecord)
                .values(
                    tenant_id=auth.tenant_id,
                    idempotency_key=reply_key,
                    request_hash=request_hash,
                    case_id=case_id,
                    status="in_progress",
                    lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=IDEMPOTENCY_LEASE_SECONDS),
                )
                .on_conflict_do_nothing(index_elements=["tenant_id", "idempotency_key"])
                .returning(IdempotencyRecord.id)
            )
            inserted = (await session.execute(statement)).scalar_one_or_none()
            if inserted is None:
                existing = await session.scalar(
                    select(IdempotencyRecord)
                    .where(
                        IdempotencyRecord.tenant_id == auth.tenant_id,
                        IdempotencyRecord.idempotency_key == reply_key,
                    )
                    .with_for_update()
                )
                if existing is None or existing.case_id != case_id or existing.request_hash != request_hash:
                    raise HTTPException(status_code=409, detail="Idempotency key was already used for a different reply")
                if existing.status == "completed" and existing.response_json:
                    return SupportResponse.model_validate(existing.response_json)
                raise HTTPException(status_code=409, detail="This customer reply is already processing", headers={"Retry-After": "5"})

            prior_text = case.request_text
            combined_message = f"{prior_text}\n\nCustomer follow-up: {payload.message.strip()}"
            result = await request.app.state.support_graph.ainvoke(
                {
                    "tenant_id": auth.tenant_id,
                    "customer_id": case.customer_id,
                    "message": combined_message,
                    "channel": case.channel,
                    "review_decision": None,
                    "review_note": None,
                    "reviewer_id": None,
                    "needs_human_review": False,
                    "status": None,
                },
                config={"configurable": {"thread_id": thread_id}},
            )
            pending = bool(result.get("__interrupt__"))
            response = response_from_state(case_id, thread_id, result, pending=pending)
            case.request_text = combined_message
            case.status = response.status
            case.response_text = response.response
            case.review_reason = response.review_reason
            record = await session.scalar(
                select(IdempotencyRecord)
                .where(IdempotencyRecord.id == inserted)
                .with_for_update()
            )
            record.status = "completed"
            record.response_json = response.model_dump(mode="json")
            record.lease_expires_at = datetime.now(timezone.utc)
            session.add(AuditEvent(
                tenant_id=auth.tenant_id,
                actor_type=f"api_key:{auth.key_id}",
                event_type="support.case.customer_replied",
                resource_id=str(case_id),
                event_metadata={
                    "resulting_status": response.status,
                    "request_id": request.state.request_id,
                },
            ))
            await session.commit()
            return response
    except HTTPException:
        raise
    except Exception:
        logger.exception("support_customer_reply_resume_failed", tenant_id=auth.tenant_id, case_id=str(case_id))
        raise HTTPException(status_code=500, detail="Unable to resume the support case. Retry with the same Idempotency-Key.")


@app.put(
    "/api/v1/support/cases/{case_id}/assignment",
    response_model=ReviewQueueItem,
    tags=["human review"],
)
async def assign_support_case(
    case_id: UUID,
    payload: ReviewerAssignmentRequest,
    auth: AuthContext = Depends(require_scope("support:review")),
):
    """Assign or unassign a pending case to an active reviewer key in this tenant."""
    async with SessionFactory() as session:
        await set_tenant_context(session, auth.tenant_id)
        case = await session.scalar(
            select(SupportCase)
            .where(SupportCase.id == case_id, SupportCase.tenant_id == auth.tenant_id)
            .with_for_update()
        )
        if case is None:
            raise HTTPException(status_code=404, detail="Support case not found")
        if case.status != "awaiting_human_review":
            raise HTTPException(status_code=409, detail="Only cases awaiting human review can be assigned")
        if payload.reviewer_key_id is not None:
            reviewer = await session.scalar(
                select(TenantAPIKey).where(
                    TenantAPIKey.id == payload.reviewer_key_id,
                    TenantAPIKey.tenant_id == auth.tenant_id,
                    TenantAPIKey.is_active.is_(True),
                    TenantAPIKey.revoked_at.is_(None),
                )
            )
            if (
                reviewer is None
                or "support:review" not in (reviewer.scopes or [])
                or (reviewer.expires_at is not None and reviewer.expires_at <= datetime.now(timezone.utc))
            ):
                raise HTTPException(status_code=422, detail="Reviewer key must be active and have support:review scope")
            case.assigned_reviewer = str(reviewer.id)
        else:
            case.assigned_reviewer = None
        session.add(AuditEvent(
            tenant_id=auth.tenant_id,
            actor_type=f"api_key:{auth.key_id}",
            event_type="support.case.assigned" if case.assigned_reviewer else "support.case.unassigned",
            resource_id=str(case_id),
            event_metadata={"assigned_reviewer": case.assigned_reviewer},
        ))
        await session.commit()
        await session.refresh(case)
        return ReviewQueueItem(
            case_id=case.id,
            customer_id=case.customer_id,
            issue_type=case.issue_type,
            status=case.status,
            priority="review",
            assigned_reviewer=case.assigned_reviewer,
            review_reason=case.review_reason,
            request_text=case.request_text,
            created_at=case.created_at,
        )
