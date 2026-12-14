import re

from app.agents.assessment import assess_case
from app.agents.state import SupportState
from app.tools.mcp_client import lookup_support_records


SENSITIVE_REFUND_TERMS = ("refund", "chargeback", "duplicate", "charged twice")


async def classify_issue(state: SupportState) -> dict:
    """Assess the case with Gemini when configured, otherwise use deterministic rules."""
    message = state["message"]
    match = re.search(r"\btxn_[0-9]+\b", message, re.IGNORECASE)
    assessment = await assess_case(message)
    issue_type = assessment.issue_type

    # Sensitive money-movement requests are always escalated by application policy.
    if any(term in message.lower() for term in SENSITIVE_REFUND_TERMS):
        issue_type = "refund_or_duplicate_charge"

    # Tool selection is deterministic and allowlisted; model output cannot invoke tools.
    lookup_plan = ["lookup_customer_profile"]
    if match and issue_type in {"payment_issue", "refund_or_duplicate_charge"}:
        lookup_plan.append("lookup_payment_transaction")

    return {
        "issue_type": issue_type,
        "transaction_id": match.group(0) if match else None,
        "priority": assessment.priority,
        "confidence": assessment.confidence,
        "case_summary": assessment.summary,
        "model_provider": assessment.provider,
        "lookup_plan": lookup_plan,
    }


async def investigate(state: SupportState) -> dict:
    """Investigate through the tenant-bound MCP server using an app-owned tool plan."""
    customer, transaction = await lookup_support_records(
        tenant_id=state["tenant_id"],
        customer_id=state["customer_id"],
        transaction_id=state.get("transaction_id"),
        include_transaction="lookup_payment_transaction" in state.get("lookup_plan", []),
    )
    return {"transaction": transaction, "customer": customer}


def diagnose(state: SupportState) -> dict:
    tx = state.get("transaction", {})
    if tx.get("status") == "success" and tx.get("order_status") == "pending":
        diagnosis = "Payment succeeded but order status is pending. This may be a payment-to-order reconciliation delay."
    elif tx.get("status") == "failed":
        diagnosis = "The payment failed and no order was created. Confirm whether the bank has reversed any debit."
    elif tx.get("status") == "pending":
        diagnosis = "The payment is still pending at the gateway. Wait for the final gateway status before taking action."
    elif tx.get("error"):
        diagnosis = tx["error"] + ". Ask the customer for a valid transaction ID."
    else:
        diagnosis = "The available records do not show a confirmed payment issue. More information is needed."
    return {"diagnosis": diagnosis}


def route_for_review(state: SupportState) -> str:
    if state.get("issue_type") == "refund_or_duplicate_charge":
        return "human_review"
    if state.get("priority") == "critical":
        return "human_review"
    if state.get("transaction", {}).get("status") == "success" and state.get("transaction", {}).get("order_status") == "pending":
        return "human_review"
    return "draft_response"


def human_review(state: SupportState) -> dict:
    if state.get("issue_type") == "refund_or_duplicate_charge":
        reason = "Sensitive refund/duplicate-charge request"
    elif state.get("priority") == "critical":
        reason = "Critical-priority case requires an operations review"
    else:
        reason = "Payment reconciliation requires an operations review"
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
    else:
        response = f"{greeting} {body}"
    return {
        "response": response,
        "status": state.get("status", "resolved"),
        "needs_human_review": bool(state.get("needs_human_review", False)),
    }
