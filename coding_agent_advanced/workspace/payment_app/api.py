"""A tiny simulated payment API (not an HTTP server)."""
from validation import validate_payment_id


def get_payment_status(transaction_id: str) -> dict:
    if not validate_payment_id(transaction_id):
        return {'error': 'invalid_transaction_id'}
    return {'transaction_id': transaction_id, 'status': 'pending'}
