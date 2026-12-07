"""Payment ID validation in the practice project."""

def validate_payment_id(value: str) -> bool:
    # BUG: should reject malformed strings such as 'TXN-ABCD'.
    return value.startswith('TXN-')
