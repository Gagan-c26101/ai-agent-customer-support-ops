import hashlib
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
import structlog

from app.agents.graph import build_graph
from app.api.schemas import SupportRequest, SupportResponse
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.security import AuthContext, require_scope
from app.db.models import AuditEvent, IdempotencyRecord, SupportCase
from app.db.session import SessionFactory, engine

configure_logging()
logger = structlog.get_logger()
IDEMPOTENCY_LEASE_SECONDS = 300


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        async with AsyncPostgresSaver.from_conn_string(settings.checkpoint_db_uri) as checkpointer:
            await checkpointer.setup()
            app.state.support_graph = build_graph(checkpointer=checkpointer)
            yield
    finally:
        await engine.dispose()


app = FastAPI(
    title=settings.app_name,
    version="0.6.0",
    description="Tenant-scoped LangGraph support operations with bounded structured LLM assessment",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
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


async def reserve_idempotency(
    tenant_id: str,
    idempotency_key: str,
    request_hash: str,
) -> tuple[UUID, dict | None]:
    """Reserve a tenant/key pair or return the already committed response.

    A live lease prevents concurrent duplicate work. Expired leases can be
    reclaimed after a worker crash. The graph's tools are read-only, so a
    reclaimed execution cannot repeat payment mutations.
    """
    now = datetime.now(timezone.utc)
    proposed_case_id = uuid4()
    async with SessionFactory() as session:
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
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "idempotency_key"]
            )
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
            raise HTTPException(
                status_code=409,
                detail="This Idempotency-Key was already used with a different request body.",
            )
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


@app.post(
    "/api/v1/support/investigate",
    response_model=SupportResponse,
    tags=["support"],
)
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
        case_id, cached_response = await reserve_idempotency(
            auth.tenant_id, idempotency_key, request_hash
        )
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
        response = SupportResponse(
            thread_id=thread_id,
            issue_type=result.get("issue_type", "unknown"),
            diagnosis=result.get("diagnosis", ""),
            response=result.get("response", ""),
            status=result.get("status", "unknown"),
            needs_human_review=result.get("needs_human_review", False),
            review_reason=result.get("review_reason"),
            transaction=result.get("transaction", {}),
            priority=result.get("priority", "normal"),
            confidence=result.get("confidence", 0.5),
            case_summary=result.get("case_summary", ""),
            model_provider=result.get("model_provider", "deterministic"),
        )
        response_json = response.model_dump(mode="json")

        # Case, audit event and idempotent response commit atomically.
        async with SessionFactory() as session:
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
                status=result.get("status", "unknown"),
                request_text=payload.message,
                diagnosis=result.get("diagnosis"),
                response_text=result.get("response"),
                investigation=result.get("transaction", {}),
            ))
            session.add(AuditEvent(
                tenant_id=auth.tenant_id,
                actor_type=f"api_key:{auth.key_id}",
                event_type="support.case.investigated",
                resource_id=str(case_id),
                event_metadata={
                    "issue_type": result.get("issue_type"),
                    "priority": result.get("priority"),
                    "model_provider": result.get("model_provider", "deterministic"),
                    "status": result.get("status", "unknown"),
                    "needs_human_review": result.get("needs_human_review", False),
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
        raise HTTPException(
            status_code=500,
            detail="The support workflow failed. Retry with the same Idempotency-Key.",
        )
