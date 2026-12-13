import re

from app.agents.state import SupportState
from app.tools.support_tools import lookup_customer, lookup_transaction


def classify_issue(state: SupportState) -> dict:
    """Classify the request using a fast deterministic baseline."""
    message = state["message"].lower()
    if any(word in message for word in ("refund", "chargeback", "duplicate", "charged twice")):
        issue = "refund_or_duplicate_charge"
    elif any(word in message for word in ("payment", "debited", "transaction", "pending", "failed")):
        issue = "payment_issue"
    elif any(word in message for word in ("login", "password", "account", "otp")):
        issue = "account_access"
    else:
        issue = "general_support"

    match = re.search(r"\btxn_[0-9]+\b", state["message"], re.IGNORECASE)
    return {"issue_type": issue, "transaction_id": match.group(0) if match else None}


def investigate(state: SupportState) -> dict:
    """Call business tools and attach their results to the graph state."""
    tx_id = state.get("transaction_id")
    transaction = lookup_transaction.invoke({"transaction_id": tx_id}) if tx_id else {
        "error": "No transaction ID was supplied"
    }
    customer = lookup_customer.invoke({"customer_id": state["customer_id"]})
    return {"transaction": transaction, "customer": customer}


def diagnose(state: SupportState) -> dict:
    tx = state.get("transaction", {})
    if tx.get("error"):
        diagnosis = tx["error"] + ". Ask the customer for a valid transaction ID."
    elif tx.get("status") == "success" and tx.get("order_status") == "pending":
        diagnosis = "Payment succeeded but order status is pending. This may be a payment-to-order reconciliation delay."
    elif tx.get("status") == "failed":
        diagnosis = "The payment failed and no order was created. Confirm whether the bank has reversed any debit."
    elif tx.get("status") == "pending":
        diagnosis = "The payment is still pending at the gateway. Wait for the final gateway status before taking action."
    else:
        diagnosis = "The available records do not show a confirmed payment issue. More information is needed."
    return {"diagnosis": diagnosis}


def route_for_review(state: SupportState) -> str:
    if state.get("issue_type") == "refund_or_duplicate_charge":
        return "human_review"
    if state.get("transaction", {}).get("status") == "success" and state.get("transaction", {}).get("order_status") == "pending":
        return "human_review"
    return "draft_response"


def human_review(state: SupportState) -> dict:
    reason = "Sensitive refund/duplicate-charge request" if state.get("issue_type") == "refund_or_duplicate_charge" else "Payment reconciliation requires an operations review"
    return {
        "needs_human_review": True,
        "review_reason": reason,
        "status": "awaiting_human_review",
    }


def draft_response(state: SupportState) -> dict:
    channel = state.get("channel", "live_chat")
    tx = state.get("transaction", {})
    greeting = f"Hello {state.get('customer', {}).get('name', 'there')},"
    if state.get("needs_human_review"):
        body = f"We've sent this case to our support operations team for review. {state.get('diagnosis', '')} We will update you after the review."
    elif tx.get("status") == "failed":
        body = f"Our records show that transaction {tx.get('transaction_id')} failed. {state.get('diagnosis', '')} If an amount was debited, please share the bank reference so the team can verify it."
    else:
        body = f"We checked the available records. {state.get('diagnosis', '')} Please share any additional reference details if the issue continues."

    if channel == "email":
        response = f"Subject: Update on your support request\n\n{greeting}\n\n{body}\n\nRegards,\nCustomer Support"
    elif channel == "phone_follow_up":
        response = f"Call follow-up notes: {greeting} {body} Confirm the customer has understood the next step and record any new reference number."
    elif channel == "web_form":
        response = f"{greeting} {body}"
    else:
        response = f"{greeting} {body}"
    return {
        "response": response,
        "status": state.get("status", "resolved"),
        "needs_human_review": bool(state.get("needs_human_review", False)),
    }
