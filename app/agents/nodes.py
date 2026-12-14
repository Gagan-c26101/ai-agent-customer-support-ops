import re

from langgraph.types import interrupt

from app.agents.assessment import assess_case, deterministic_assessment
from app.agents.state import SupportState
from app.tools.customer_memory import get_customer_memory_context
from app.tools.mcp_client import lookup_support_records


async def classify_issue(state: SupportState) -> dict:
    """Assess the case while keeping routing and lookup permissions app-owned."""
    message = state["message"]
    match = re.search(r"\btxn_[0-9]+\b", message, re.IGNORECASE)
    baseline = deterministic_assessment(message)
    assessment = await assess_case(message)
    issue_type = baseline.issue_type if baseline.issue_type != "general_support" else assessment.issue_type
    lookup_plan = ["lookup_customer_profile"]
    if match and baseline.issue_type in {"payment_issue", "refund_or_duplicate_charge"}:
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
    customer, transaction = await lookup_support_records(
        tenant_id=state["tenant_id"],
        customer_id=state["customer_id"],
        transaction_id=state.get("transaction_id"),
        include_transaction="lookup_payment_transaction" in state.get("lookup_plan", []),
    )
    memory_context = await get_customer_memory_context(
        tenant_id=state["tenant_id"],
        customer_id=state["customer_id"],
    )
    return {
        "transaction": transaction,
        "customer": customer,
        "memory_context": memory_context,
    }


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
    """Pause the graph until an authenticated reviewer explicitly resumes it."""
    reason = (
        "Sensitive refund/duplicate-charge request"
        if state.get("issue_type") == "refund_or_duplicate_charge"
        else "Critical-priority case requires an operations review"
        if state.get("priority") == "critical"
        else "Payment reconciliation requires an operations review"
    )
    decision = interrupt({
        "type": "human_review_required",
        "reason": reason,
        "issue_type": state.get("issue_type"),
        "priority": state.get("priority"),
        "summary": state.get("case_summary"),
        "diagnosis": state.get("diagnosis"),
        "transaction": state.get("transaction", {}),
        "allowed_decisions": ["approve", "decline", "request_information"],
        "notice": "Approval authorizes the support response workflow only. It does not execute a refund, payment, or wallet change.",
    })
    return {
        "review_reason": reason,
        "review_decision": decision["decision"],
        "review_note": decision.get("note", ""),
        "reviewer_id": decision["reviewer_id"],
        "needs_human_review": False,
        "status": {
            "approve": "review_approved",
            "decline": "escalated",
            "request_information": "awaiting_customer",
        }[decision["decision"]],
    }


def draft_response(state: SupportState) -> dict:
    channel = state.get("channel", "live_chat")
    tx = state.get("transaction", {})
    greeting = f"Hello {state.get('customer', {}).get('name', 'there')},"
    decision = state.get("review_decision")
    if decision == "approve":
        body = f"Our support operations reviewer has reviewed this case and approved the next support step. {state.get('diagnosis', '')} No payment or wallet action has been performed."
    elif decision == "decline":
        body = f"Our reviewer has escalated this case to a specialist team for further investigation. {state.get('diagnosis', '')} We will update you when the investigation is complete."
    elif decision == "request_information":
        body = f"We need a little more information before we can continue. {state.get('review_note') or state.get('diagnosis', '')} Please reply with the requested details."
    elif state.get("needs_human_review"):
        body = f"This case is awaiting review by our support operations team. {state.get('diagnosis', '')}"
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
