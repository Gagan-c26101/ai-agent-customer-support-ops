from app.tools.support_tools import CUSTOMERS, TRANSACTIONS


def test_customer_fixture_lookup_is_read_only():
    original = dict(CUSTOMERS["cus_1001"])
    result = CUSTOMERS.get("cus_1001")
    assert result is not None
    assert result["customer_id"] == "cus_1001"
    assert CUSTOMERS["cus_1001"] == original


def test_transaction_requires_matching_customer_id():
    transaction = TRANSACTIONS["txn_1001"]
    assert transaction["customer_id"] == "cus_1001"
    assert transaction["customer_id"] != "cus_1002"


def test_transaction_fixtures_contain_no_mutation_fields():
    forbidden = {"refund", "refund_status", "wallet_balance_after", "mutation"}
    for transaction in TRANSACTIONS.values():
        assert forbidden.isdisjoint(transaction)
