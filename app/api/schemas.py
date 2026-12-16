from datetime import datetime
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
    memory_context: list[dict] = Field(default_factory=list)


class HumanReviewRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    decision: Literal["approve", "decline", "request_information"]
    note: str = Field(default="", max_length=2000)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str) -> str:
        return value.strip()




class CustomerReplyRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    message: str = Field(min_length=5, max_length=4000)

    @field_validator("message")
    @classmethod
    def reject_blank_reply(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Customer reply cannot be blank")
        return value


class ReviewerAssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer_key_id: UUID | None


class ReviewQueueItem(BaseModel):
    case_id: UUID
    customer_id: str
    issue_type: str | None
    status: str
    priority: str
    assigned_reviewer: str | None = None
    review_reason: str | None
    request_text: str
    created_at: datetime


class CustomerMemoryWrite(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    memory_key: str = Field(min_length=3, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    category: Literal["communication_preference", "product_context", "support_context"]
    value: str = Field(min_length=2, max_length=500)
    consent_confirmed: bool
    consent_note: str = Field(default="", max_length=200)
    expires_in_days: int = Field(default=30, ge=1, le=90)

    @field_validator("value")
    @classmethod
    def reject_sensitive_values(cls, value: str) -> str:
        import re

        if re.search(r"(?i)\b(password|passcode|otp|cvv|pin|aadhaar|ssn|bank account|card number|api key|secret)\b", value):
            raise ValueError("Sensitive credentials and identifiers cannot be stored in customer memory")
        digit_count = len(re.sub(r"\D", "", value))
        if digit_count >= 8 or re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Personal identifiers and contact details cannot be stored in customer memory")
        return value.strip()

    @field_validator("consent_note")
    @classmethod
    def reject_sensitive_consent_note(cls, value: str) -> str:
        import re

        if re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) or len(re.sub(r"\D", "", value)) >= 8:
            raise ValueError("Personal identifiers and contact details cannot be stored in the consent note")
        return value.strip()

    @field_validator("consent_confirmed")
    @classmethod
    def require_consent(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Explicit customer consent is required")
        return value


class CustomerMemoryItem(BaseModel):
    memory_key: str
    category: str
    value: str
    expires_at: datetime


class CustomerMemoryConsentRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    consent_confirmed: bool
    consent_note: str = Field(default="", max_length=200)

    @field_validator("consent_confirmed")
    @classmethod
    def require_explicit_consent(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Explicit customer consent is required")
        return value

    @field_validator("consent_note")
    @classmethod
    def reject_sensitive_consent_note(cls, value: str) -> str:
        import re
        if re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) or len(re.sub(r"\D", "", value)) >= 8:
            raise ValueError("Personal identifiers and contact details cannot be stored in the consent note")
        return value.strip()


class CustomerMemoryExport(BaseModel):
    customer_id: str
    exported_at: datetime
    items: list[CustomerMemoryItem]
