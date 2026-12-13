from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
import structlog

from app.agents.graph import build_graph
from app.api.schemas import SupportRequest, SupportResponse
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.security import AuthContext, require_scope
from app.db.models import AuditEvent, SupportCase
from app.db.session import SessionFactory, engine

configure_logging()
logger = structlog.get_logger()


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
    version="0.4.0",
    description="Tenant-scoped, checkpointed LangGraph customer-support operations API",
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


@app.post(
    "/api/v1/support/investigate",
    response_model=SupportResponse,
    tags=["support"],
)
async def investigate_support_case(
    payload: SupportRequest,
    request: Request,
    auth: AuthContext = Depends(require_scope("support:investigate")),
):
    if len(payload.message) > settings.max_request_chars:
        raise HTTPException(status_code=413, detail="Support request is too large")

    case_id = uuid4()
    # Namespace thread IDs so checkpoint state cannot collide across tenants.
    thread_id = f"{auth.tenant_id}:{case_id}"
    try:
        result = await request.app.state.support_graph.ainvoke(
            {"customer_id": payload.customer_id, "message": payload.message, "channel": payload.channel},
            config={"configurable": {"thread_id": thread_id}},
        )
        async with SessionFactory() as session:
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
                    "status": result.get("status", "unknown"),
                    "needs_human_review": result.get("needs_human_review", False),
                    "request_id": request.state.request_id,
                },
            ))
            await session.commit()
    except Exception:
        logger.exception("support_workflow_or_persistence_failed", thread_id=thread_id)
        raise HTTPException(status_code=500, detail="The support workflow failed. Please retry.")

    return SupportResponse(
        thread_id=thread_id,
        issue_type=result.get("issue_type", "unknown"),
        diagnosis=result.get("diagnosis", ""),
        response=result.get("response", ""),
        status=result.get("status", "unknown"),
        needs_human_review=result.get("needs_human_review", False),
        review_reason=result.get("review_reason"),
        transaction=result.get("transaction", {}),
    )
