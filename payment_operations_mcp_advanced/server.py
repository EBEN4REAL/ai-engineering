"""Create the MCP adapterLocal-only MCP adapter. Not safe to expose as a shared remote service."""

import re

from mcp.server import MCPServer

from service import MandateResult, PaymentResult, PaymentService, Principal


def create_server(service: PaymentService, principal: Principal) -> MCPServer:
    mcp = MCPServer("Payment Operations - Local Demo")

    @mcp.tool()
    def get_payment_status(transaction_id: str) -> PaymentResult:
        """Read a payment owned by the authenticated demo user (TXN-1234 format)."""
        if not re.fullmatch(r"TXN-[0-9]{4,12}", transaction_id):
            return PaymentResult(ok=False, error="invalid_transaction_id")
        return service.get_payment(principal, transaction_id)

    @mcp.tool()
    def get_mandate_details(mandate_id: str) -> MandateResult:
        """Read a mandate owned by the authenticated demo user (MND-1234 format)."""
        if not re.fullmatch(r"MND-[0-9]{4,12}", mandate_id):
            return MandateResult(ok=False, error="invalid_mandate_id")
        return service.get_mandate(principal, mandate_id)

    @mcp.resource("payment://docs/failure-reasons")
    def failure_reasons() -> str:
        """Fictional public guidance; not private customer information."""
        return (
            "Insufficient funds: verify the available balance; do not automatically retry.\n"
            "Mandate expired: the customer must authorize a new mandate.\n"
            "This document is illustrative, not an actual bank policy."
        )

    @mcp.prompt()
    def investigate_payment(transaction_id: str) -> str:
        """Return a reusable read-only payment investigation prompt."""
        return (
            f"Investigate transaction {transaction_id} using authorized MCP tools. "
            "Use only tool results and the fictional failure-reasons resource. "
            "If access is denied, do not guess or try alternate IDs. "
            "Never claim that a payment was changed."
        )

    return mcp


# Identity is fixed by the trusted local demo launcher; the LLM can't select it.
# NOT a network authentication mechanism.
service = PaymentService()
mcp = create_server(service, Principal(user_id="customer-001"))

if __name__ == "__main__":
    mcp.run()
