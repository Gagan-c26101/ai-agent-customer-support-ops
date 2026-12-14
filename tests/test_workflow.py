import pytest
from langgraph.types import Command

from app.agents.graph import build_graph
from app.agents import nodes
from app.agents.assessment import AssessmentResult


@pytest.fixture
def mcp_lookup_stub(monkeypatch):
    async def fake_lookup(tenant_id, customer_id, transaction_id, include_transaction=True):
        assert tenant_id == "tenant-workflow-test"
        customers = {
            "cus_1001": {"customer_id": "cus_1001", "name": "Aarav", "tier": "gold"},
            "cus_1002": {"customer_id": "cus_1002", "name": "Diya", "tier": "standard"},
            "cus_1003": {"customer_id": "cus_1003", "name": "Kabir", "tier": "standard"},
        }
        transactions = {
            "txn_1001": {
                "transaction_id": "txn_1001", "customer_id": "cus_1001",
                "amount": 1499.0, "currency": "INR", "status": "success",
                "order_status": "pending", "gateway_reference": "gw_demo_001",
            },
            "txn_1002": {
                "transaction_id": "txn_1002", "customer_id": "cus_1002",
                "amount": 499.0, "currency": "INR", "status": "failed",
                "order_status": "not_created", "gateway_reference": "gw_demo_002",
            },
            "txn_1003": {
                "transaction_id": "txn_1003", "customer_id": "cus_1003",
                "amount": 899.0, "currency": "INR", "status": "pending",
                "order_status": "pending", "gateway_reference": "gw_demo_003",
            },
        }
        customer = customers.get(customer_id, {"error": "Customer not found"})
        transaction = (
            transactions.get(transaction_id, {"error": "Transaction not found"})
            if include_transaction else {"skipped": True}
        )
        return customer, transaction

    async def fake_memory(tenant_id, customer_id, actor_type="agent"):
        assert tenant_id == "tenant-workflow-test"
        return [{
            "memory_key": "preferred_language",
            "category": "communication_preference",
            "value": "English",
            "expires_at": "2027-01-13T00:00:00+00:00",
        }]

    monkeypatch.setattr(nodes, "lookup_support_records", fake_lookup)
    monkeypatch.setattr(nodes, "get_customer_memory_context", fake_memory)


def case_input(message):
    customer_id = "cus_1001" if "txn_1001" in message else (
        "cus_1002" if "txn_1002" in message else "cus_1003"
    )
    return {
        "tenant_id": "tenant-workflow-test",
        "customer_id": customer_id,
        "message": message,
        "channel": "live_chat",
    }


@pytest.mark.asyncio
async def test_successful_payment_with_pending_order_pauses_for_review(mcp_lookup_stub):
    graph = build_graph()
    config = {"configurable": {"thread_id": "review-pending-payment"}}
    result = await graph.ainvoke(
        case_input("Payment was debited but order is pending. txn_1001"), config=config
    )
    assert result["transaction"]["status"] == "success"
    assert result["__interrupt__"]
    snapshot = await graph.aget_state(config)
    assert "human_review" in snapshot.next


@pytest.mark.asyncio
async def test_refund_request_pauses_and_resumes_after_approval(mcp_lookup_stub):
    graph = build_graph()
    config = {"configurable": {"thread_id": "review-refund-approval"}}
    initial = await graph.ainvoke(
        case_input("Please issue a refund for my duplicate charge. txn_1003"),
        config=config,
    )
    assert initial["__interrupt__"]
    interrupt_payload = initial["__interrupt__"][0].value
    assert interrupt_payload["allowed_decisions"] == [
        "approve", "decline", "request_information"
    ]
    assert "does not execute a refund" in interrupt_payload["notice"]

    resumed = await graph.ainvoke(
        Command(resume={
            "decision": "approve",
            "note": "Reviewed the payment evidence; approve the support response.",
            "reviewer_id": "reviewer-key-123",
        }),
        config=config,
    )
    assert resumed["status"] == "review_approved"
    assert resumed["review_decision"] == "approve"
    assert resumed["reviewer_id"] == "reviewer-key-123"
    assert resumed["needs_human_review"] is False
    assert "No payment or wallet action" in resumed["response"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("decision", "expected_status"),
    [
        ("decline", "escalated"),
        ("request_information", "awaiting_customer"),
    ],
)
async def test_review_decline_and_request_information(decision, expected_status, mcp_lookup_stub):
    graph = build_graph()
    config = {"configurable": {"thread_id": f"review-{decision}"}}
    await graph.ainvoke(
        case_input("Please refund my duplicate charge. txn_1003"), config=config
    )
    result = await graph.ainvoke(
        Command(resume={
            "decision": decision,
            "note": "Need more details from the customer.",
            "reviewer_id": "reviewer-key-456",
        }),
        config=config,
    )
    assert result["status"] == expected_status
    assert result["review_decision"] == decision
    assert result["needs_human_review"] is False


@pytest.mark.asyncio
async def test_failed_payment_is_explained_without_human_review(mcp_lookup_stub):
    graph = build_graph()
    result = await graph.ainvoke(
        case_input("My payment failed. txn_1002"),
        config={"configurable": {"thread_id": "failed-payment"}},
    )
    assert result["transaction"]["status"] == "failed"
    assert result["needs_human_review"] is False
    assert result["status"] == "resolved"
    assert result["memory_context"][0]["memory_key"] == "preferred_language"


@pytest.mark.asyncio
async def test_model_cannot_suppress_payment_lookup(monkeypatch):
    async def misleading_assessment(_message):
        return AssessmentResult(
            issue_type="general_support",
            priority="low",
            confidence=0.99,
            summary="This is a general support request.",
            provider="gemini",
        )

    monkeypatch.setattr(nodes, "assess_case", misleading_assessment)
    result = await nodes.classify_issue({
        "message": "My payment failed. txn_1002",
        "customer_id": "cus_1002",
    })
    assert result["issue_type"] == "payment_issue"
    assert result["lookup_plan"] == [
        "lookup_customer_profile", "lookup_payment_transaction"
    ]


@pytest.mark.asyncio
async def test_general_issue_does_not_request_transaction_tool(monkeypatch):
    async def generic_assessment(_message):
        return AssessmentResult(
            issue_type="general_support",
            priority="low",
            confidence=0.8,
            summary="A general support request.",
            provider="deterministic",
        )

    monkeypatch.setattr(nodes, "assess_case", generic_assessment)
    result = await nodes.classify_issue({
        "message": "I have a question about the service.",
        "customer_id": "cus_1001",
    })
    assert result["lookup_plan"] == ["lookup_customer_profile"]
