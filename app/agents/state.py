from typing import Literal, TypedDict


Channel = Literal["email", "live_chat", "web_form", "phone_follow_up"]


class SupportState(TypedDict, total=False):
    tenant_id: str
    customer_id: str
    message: str
    channel: Channel
    transaction_id: str | None
    issue_type: str
    priority: str
    confidence: float
    case_summary: str
    model_provider: str
    lookup_plan: list[str]
    transaction: dict
    customer: dict
    memory_context: list[dict]
    diagnosis: str
    needs_human_review: bool
    review_reason: str | None
    review_decision: str | None
    review_note: str | None
    reviewer_id: str | None
    response: str
    status: str
    error: str | None
