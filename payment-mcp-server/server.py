
from mcp.server import MCPServer

# ---------------------------------
# 1. Create the MCP server
# ---------------------------------
mcp = MCPServer("Payment Operations Demo")


# ---------------------------------
# 2. Simulated payment data
# ---------------------------------
# Fictional records for learning purposes.
# Do not expose real customer payment data.

PAYMENTS = {
    "TXN-1042": {
        "status": "failed",
        "failure_reason": "Insufficient funds",
        "mandate_id": "MND-1001",
    },
    "TXN-3001": {
        "status": "successful",
        "failure_reason": None,
        "mandate_id": "MND-1001",
    },
}


# ---------------------------------
# 3. Tool: Retrieve payment status
# ---------------------------------
@mcp.tool(description="Retrieve the status and failure reason of a fictional payment transaction.")
def get_payment_status(transaction_id: str) -> dict:
    """
    Retrieve the status and failure reason of
    a fictional payment transaction.
    """
    payment = PAYMENTS.get(transaction_id)

    if payment is None:
        return {"error": "payment_not_found"}

    return {
        "transaction_id": transaction_id,
        **payment,
    }


# ---------------------------------
# 4. Resource: Payment error codes
# ---------------------------------
@mcp.resource("payment://docs/error-codes", description="Fictional payment error-code documentation.")
def payment_error_codes() -> str:
    """
    Return fictional payment error-code documentation.
    """
    return (
        "PAY-001: Insufficient funds.\n"
        "PAY-002: Mandate expired.\n"
        "PAY-003: Bank rejected transaction."
    )


# ---------------------------------
# 5. Prompt: Payment investigation
# ---------------------------------
@mcp.prompt()
def investigate_payment(transaction_id: str) -> str:
    """
    Provide a reusable payment investigation prompt.
    """
    return (
        f"Investigate transaction {transaction_id}. "
        "Retrieve its status using the available tools. "
        "Explain any failure using only verified "
        "transaction data and relevant documentation. "
        "Do not invent payment details."
    )


# ---------------------------------
# 6. Start the MCP server
# ---------------------------------
if __name__ == "__main__":
    # Serves at http://127.0.0.1:8000/mcp by default.
    # Use mcp.run() (stdio) when a host app launches this as a subprocess.
    mcp.run(transport="streamable-http")
