import pytest
from mcp import Client

from server import mcp


@pytest.mark.asyncio
async def test_mcp_denies_other_customers_payment():
    async with Client(mcp) as client:
        result = await client.call_tool("get_payment_status", {"transaction_id": "TXN-2048"})
        assert result.structured_content["ok"] is False
        assert result.structured_content["error"] == "not_found"


@pytest.mark.asyncio
async def test_mcp_validates_bad_id():
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_payment_status", {"transaction_id": "../../etc/passwd"}
        )
        assert result.structured_content["error"] == "invalid_transaction_id"


@pytest.mark.asyncio
async def test_mcp_exposes_only_read_tools():
    async with Client(mcp) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert names == {"get_payment_status", "get_mandate_details"}
