"""Synthetic support-system tools. No real payment actions are performed."""
from langchain_core.tools import tool

TRANSACTIONS = {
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

CUSTOMERS = {
    "cus_1001": {"customer_id": "cus_1001", "name": "Aarav", "tier": "gold"},
    "cus_1002": {"customer_id": "cus_1002", "name": "Diya", "tier": "standard"},
    "cus_1003": {"customer_id": "cus_1003", "name": "Kabir", "tier": "standard"},
}


@tool
def lookup_transaction(transaction_id: str) -> dict:
    """Look up a synthetic payment transaction by its transaction ID."""
    return TRANSACTIONS.get(transaction_id, {"error": "Transaction not found", "transaction_id": transaction_id})


@tool
def lookup_customer(customer_id: str) -> dict:
    """Look up a synthetic customer profile by customer ID."""
    return CUSTOMERS.get(customer_id, {"error": "Customer not found", "customer_id": customer_id})
