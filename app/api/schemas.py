from typing import Literal
from pydantic import BaseModel, Field


class SupportRequest(BaseModel):
    customer_id: str = Field(min_length=3, max_length=64)
    message: str = Field(min_length=5, max_length=4000)
    channel: Literal["email", "live_chat", "web_form", "phone_follow_up"] = "live_chat"


class SupportResponse(BaseModel):
    thread_id: str
    issue_type: str
    diagnosis: str
    response: str
    status: str
    needs_human_review: bool = False
    review_reason: str | None = None
    transaction: dict = Field(default_factory=dict)
