"""Pure, read-only accessors for the synthetic MCP fixture dataset."""
from app.tools.support_tools import CUSTOMERS, TRANSACTIONS


def customer_profile(customer_id: str) -> dict:
    customer = CUSTOMERS.get(customer_id)
    if customer is None:
        return {"found": False, "customer_id": customer_id}
    return {"found": True, **customer}


def payment_transaction(transaction_id: str, customer_id: str) -> dict:
    transaction = TRANSACTIONS.get(transaction_id)
    if transaction is None or transaction.get("customer_id") != customer_id:
        return {"found": False, "transaction_id": transaction_id}
    return {"found": True, **transaction}
