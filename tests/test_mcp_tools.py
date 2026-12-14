from app.tools.mcp_data import customer_profile, payment_transaction


def test_customer_profile_returns_known_fixture():
    result = customer_profile("cus_1001")
    assert result["found"] is True
    assert result["customer_id"] == "cus_1001"


def test_customer_profile_does_not_return_unknown_customer():
    result = customer_profile("cus_missing")
    assert result == {"found": False, "customer_id": "cus_missing"}


def test_transaction_requires_matching_customer_id():
    result = payment_transaction("txn_1001", "cus_1002")
    assert result == {"found": False, "transaction_id": "txn_1001"}


def test_transaction_returns_record_for_matching_customer():
    result = payment_transaction("txn_1001", "cus_1001")
    assert result["found"] is True
    assert result["transaction_id"] == "txn_1001"


def test_transaction_fixtures_expose_no_mutation_capability():
    forbidden = {"refund", "refund_status", "wallet_balance_after", "mutation"}
    result = payment_transaction("txn_1001", "cus_1001")
    assert forbidden.isdisjoint(result)
