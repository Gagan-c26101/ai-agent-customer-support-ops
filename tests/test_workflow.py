import pytest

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
            if include_transaction
            else {"skipped": True}
        )
        return customer, transaction

    monkeypatch.setattr(nodes, "lookup_support_records", fake_lookup)


async def run_case(message: str, channel: str = "live_chat"):
    graph = build_graph()
    return await graph.ainvoke(
        {
            "tenant_id": "tenant-workflow-test",
            "customer_id": "cus_1001" if "txn_1001" in message else (
                "cus_1002" if "txn_1002" in message else "cus_1003"
            ),
            "message": message,
            "channel": channel,
        },
        config={"configurable": {"thread_id": "test-thread"}},
    )


@pytest.mark.asyncio
async def test_successful_payment_with_pending_order_requires_review(mcp_lookup_stub):
    result = await run_case("Payment was debited but order is pending. txn_1001")
    assert result["transaction"]["status"] == "success"
    assert result["needs_human_review"] is True
    assert result["status"] == "awaiting_human_review"


@pytest.mark.asyncio
async def test_failed_payment_is_explained_without_refund_action(mcp_lookup_stub):
    result = await run_case("My payment failed. txn_1002", channel="email")
    assert result["transaction"]["status"] == "failed"
    assert result["needs_human_review"] is False
    assert "Subject:" in result["response"]


@pytest.mark.asyncio
async def test_refund_request_is_routed_to_human(mcp_lookup_stub):
    result = await run_case("Please issue a refund for my duplicate charge. txn_1003")
    assert result["needs_human_review"] is True
    assert "review" in result["response"].lower()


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
        "lookup_customer_profile",
        "lookup_payment_transaction",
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
