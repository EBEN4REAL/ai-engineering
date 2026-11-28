
from payment_agent import PAYMENTS


# Simulated mandate database.
MANDATES = {
    "MND-1001": {
        "owner_id": "customer-001",
        "status": "active",
    },
    "MND-2002": {
        "owner_id": "customer-002",
        "status": "expired",
    },
}

# Associate existing payments with mandates.
# In a real system these relationships live in
# a trusted database, not an in-memory dictionary.
PAYMENT_MANDATES = {
    "TXN-1042": "MND-1001",
    "TXN-2048": "MND-2002",
    "TXN-3001": "MND-1001",
}

# Fictional policy for this learning exercise.
POLICIES = {
    "insufficient_funds": (
        "If a payment fails due to insufficient funds, "
        "advise the customer to verify available balance. "
        "Do not automatically retry the transaction."
    ),
    "mandate_expired": (
        "An expired mandate requires a new authorization "
        "before future direct debit attempts."
    ),
}


def get_payment_status(transaction_id, user_id):
    payment = PAYMENTS.get(transaction_id)

    # Always enforce ownership in the backend.
    if not payment or payment["owner_id"] != user_id:
        return {"error": "not_found"}

    return {
        "transaction_id": transaction_id,
        "status": payment["status"],
        "failure_reason": payment["failure_reason"],
        "mandate_id": PAYMENT_MANDATES.get(transaction_id),
    }


def get_mandate_details(mandate_id, user_id):
    mandate = MANDATES.get(mandate_id)

    if not mandate or mandate["owner_id"] != user_id:
        return {"error": "not_found"}

    return {
        "mandate_id": mandate_id,
        "status": mandate["status"],
    }


def search_payment_policy(topic, user_id):
    # These fictional policies contain no private data.
    # Real retrieval must enforce document permissions.
    policy = POLICIES.get(topic)

    if not policy:
        return {"error": "policy_not_found"}

    return {
        "topic": topic,
        "policy": policy,
    }
