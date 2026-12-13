from app.agents.graph import build_graph


def run_case(message: str, channel: str = "live_chat"):
    graph = build_graph()
    return graph.invoke(
        {"customer_id": "cus_1001", "message": message, "channel": channel},
        config={"configurable": {"thread_id": "test-thread"}},
    )


def test_successful_payment_with_pending_order_requires_review():
    result = run_case("Payment was debited but order is pending. txn_1001")
    assert result["transaction"]["status"] == "success"
    assert result["needs_human_review"] is True
    assert result["status"] == "awaiting_human_review"


def test_failed_payment_is_explained_without_refund_action():
    result = run_case("My payment failed. txn_1002", channel="email")
    assert result["transaction"]["status"] == "failed"
    assert result["needs_human_review"] is False
    assert "Subject:" in result["response"]


def test_refund_request_is_routed_to_human():
    result = run_case("Please issue a refund for my duplicate charge. txn_1003")
    assert result["needs_human_review"] is True
    assert "review" in result["response"].lower()
