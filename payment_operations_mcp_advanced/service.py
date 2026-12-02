"""Business logic independent of MCP. All records here are fictional."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

"""
@dataclass comes from Python's standard library. It turns a class into a 
simple data container. You list the fields with type hints, and Python writes 
the routine methods for you.
"""


@dataclass(frozen=True)  # A frozen dataclass prevents ordinary reassignment of its fields:
class Principal:
    user_id: str


class PaymentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    transaction_id: str | None = None
    status: Literal["failed", "successful"] | None = None
    failure_reason: str | None = None
    mandate_id: str | None = None
    error: str | None = None


class MandateResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    mandate_id: str | None = None
    status: Literal["active", "expired", "cancelled"] | None = None
    error: str | None = None


class PaymentService:
    def __init__(self):
        self._payments = {
            "TXN-1042": {
                "owner": "customer-001",
                "status": "failed",
                "failure_reason": "Insufficient funds",
                "mandate_id": "MND-1001",
            },
            "TXN-2048": {
                "owner": "customer-002",
                "status": "failed",
                "failure_reason": "Mandate expired",
                "mandate_id": "MND-2002",
            },
            "TXN-3001": {
                "owner": "customer-001",
                "status": "successful",
                "failure_reason": None,
                "mandate_id": "MND-1001",
            },
        }
        self._mandates = {
            "MND-1001": {"owner": "customer-001", "status": "active"},
            "MND-2002": {"owner": "customer-002", "status": "expired"},
        }

    def get_payment(self, principal: Principal, transaction_id: str) -> PaymentResult:
        record = self._payments.get(transaction_id)
        # A missing record and a forbidden record have the same result.
        if record is None or record["owner"] != principal.user_id:
            return PaymentResult(ok=False, error="not_found")
        return PaymentResult(
            ok=True,
            transaction_id=transaction_id,
            status=record["status"],
            failure_reason=record["failure_reason"],
            mandate_id=record["mandate_id"],
        )

    def get_mandate(self, principal: Principal, mandate_id: str) -> MandateResult:
        record = self._mandates.get(mandate_id)
        if record is None or record["owner"] != principal.user_id:
            return MandateResult(ok=False, error="not_found")
        return MandateResult(ok=True, mandate_id=mandate_id, status=record["status"])
