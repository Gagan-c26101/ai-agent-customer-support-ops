from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SupportRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    customer_id: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    message: str = Field(min_length=5, max_length=4000)
    channel: Literal["email", "live_chat", "web_form", "phone_follow_up"] = "live_chat"

    @field_validator("message")
    @classmethod
    def reject_empty_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message cannot be blank")
        return value


class SupportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: UUID | None = None
    thread_id: str
    issue_type: str
    diagnosis: str
    response: str
    status: str
    needs_human_review: bool = False
    review_reason: str | None = None
    transaction: dict = Field(default_factory=dict)
    priority: str = "normal"
    confidence: float = 0.5
    case_summary: str = ""
    model_provider: str = "deterministic"


class HumanReviewRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    decision: Literal["approve", "decline", "request_information"]
    note: str = Field(default="", max_length=2000)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str) -> str:
        return value.strip()
