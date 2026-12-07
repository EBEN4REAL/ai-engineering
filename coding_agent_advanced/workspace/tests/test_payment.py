from payment_app.api import get_payment_status


def test_rejects_non_numeric_transaction_id():
    # This fails until we implement stricter validation in Lesson 22B.
    assert get_payment_status('TXN-ABCD') == {'error': 'invalid_transaction_id'}
