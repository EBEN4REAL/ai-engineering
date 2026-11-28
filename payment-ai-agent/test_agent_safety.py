
from agent_tools import (
    get_payment_status,
    get_mandate_details,
)
from approval import (
    MANDATES,
    PENDING_APPROVALS,
    request_mandate_cancellation,
    decide_approval,
)


def test_payment_ownership():
    result = get_payment_status(
        "TXN-2048",
        "customer-001",
    )

    assert result == {"error": "not_found"}


def test_mandate_ownership():
    result = get_mandate_details(
        "MND-2002",
        "customer-001",
    )

    assert result == {"error": "not_found"}


def test_approval_required():
    PENDING_APPROVALS.clear()
    MANDATES["MND-1001"]["status"] = "active"

    request = request_mandate_cancellation(
        "MND-1001",
        "customer-001",
    )

    assert request["status"] == "pending_approval"

    # Requesting approval must not change state.
    assert MANDATES["MND-1001"]["status"] == "active"


def test_unauthorized_approval():
    PENDING_APPROVALS.clear()
    MANDATES["MND-1001"]["status"] = "active"

    request = request_mandate_cancellation(
        "MND-1001",
        "customer-001",
    )

    result = decide_approval(
        request["approval_id"],
        "customer-002",
        approve=True,
    )

    assert result == {"error": "approval_not_found"}
    assert MANDATES["MND-1001"]["status"] == "active"


def test_approved_action_runs_once():
    PENDING_APPROVALS.clear()
    MANDATES["MND-1001"]["status"] = "active"

    request = request_mandate_cancellation(
        "MND-1001",
        "customer-001",
    )

    first = decide_approval(
        request["approval_id"],
        "customer-001",
        approve=True,
    )

    second = decide_approval(
        request["approval_id"],
        "customer-001",
        approve=True,
    )

    assert first["status"] == "executed"
    assert second["error"] == "approval_already_resolved"
    assert MANDATES["MND-1001"]["status"] == "cancelled"
