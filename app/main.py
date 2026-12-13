from uuid import uuid4

from fastapi import FastAPI, HTTPException

from app.agents.graph import support_graph
from app.api.schemas import SupportRequest, SupportResponse
from app.core.config import settings

app = FastAPI(title=settings.app_name, version="0.1.0", description="LangGraph-powered support operations demo")


@app.get("/health")
def health():
    return {"status": "ok", "service": settings.app_name}


@app.post("/api/v1/support/investigate", response_model=SupportResponse)
def investigate_support_case(payload: SupportRequest):
    thread_id = str(uuid4())
    initial_state = {
        "customer_id": payload.customer_id,
        "message": payload.message,
        "channel": payload.channel,
    }
    try:
        result = support_graph.invoke(
            initial_state,
            config={"configurable": {"thread_id": thread_id}},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail="The support workflow failed. Please retry.") from exc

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
