import pytest
from pydantic import ValidationError

from app.api.schemas import CustomerReplyRequest


def test_customer_reply_accepts_non_blank_message():
    payload = CustomerReplyRequest(message="Here is the bank reference ABC12345.")
    assert payload.message == "Here is the bank reference ABC12345."


@pytest.mark.parametrize("message", ["", "   ", "abc"])
def test_customer_reply_rejects_blank_or_too_short_message(message):
    with pytest.raises(ValidationError):
        CustomerReplyRequest(message=message)


def test_customer_reply_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        CustomerReplyRequest(message="Here are the details.", tenant_id="other-tenant")
