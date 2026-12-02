from service import PaymentService, Principal


def test_authorized_payment():
    service = PaymentService()
    result = service.get_payment(Principal("customer-001"), "TXN-1042")
    assert result.ok is True
    assert result.status == "failed"
    assert result.failure_reason == "Insufficient funds"


def test_unauthorized_payment_is_not_found():
    service = PaymentService()
    assert service.get_payment(Principal("customer-001"), "TXN-2048").error == "not_found"


def test_unknown_payment_is_not_found():
    service = PaymentService()
    assert service.get_payment(Principal("customer-001"), "TXN-9999").error == "not_found"


def test_unauthorized_mandate_is_not_found():
    service = PaymentService()
    assert service.get_mandate(Principal("customer-001"), "MND-2002").error == "not_found"


def test_authorized_mandate():
    service = PaymentService()
    result = service.get_mandate(Principal("customer-001"), "MND-1001")
    assert result.ok is True and result.status == "active"
