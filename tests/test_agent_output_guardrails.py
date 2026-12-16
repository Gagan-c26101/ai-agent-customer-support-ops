import pytest

from app.agents.assessment import CaseAssessment
from app.agents.safety import redact_pii


def test_model_summary_pii_is_redacted_before_api_result():
    summary = "Customer email is person@example.com and phone is 9876543210."
    safe = redact_pii(summary)
    assert "person@example.com" not in safe
    assert "9876543210" not in safe
    assert "[REDACTED_EMAIL]" in safe
    assert "[REDACTED_PHONE]" in safe


def test_structured_assessment_rejects_unexpected_model_fields():
    with pytest.raises(Exception):
        CaseAssessment.model_validate({
            "issue_type": "payment_issue",
            "priority": "normal",
            "confidence": 0.9,
            "summary": "Payment is pending.",
            "tool_call": {"name": "refund"},
        })
