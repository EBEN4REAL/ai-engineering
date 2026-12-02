"""Test all exposed tools through the MCP protocol, without an LLM."""

import asyncio

from mcp import Client

from server import mcp


async def main():
    async with Client(mcp) as client:
        tools = await client.list_tools()
        print("Tools:", [t.name for t in tools.tools])
        for transaction_id in ("TXN-1042", "TXN-2048", "BAD"):
            result = await client.call_tool(
                "get_payment_status", {"transaction_id": transaction_id}
            )
            print(transaction_id, "->", result.structured_content)
        result = await client.call_tool("get_mandate_details", {"mandate_id": "MND-1001"})
        print("Mandate:", result.structured_content)
        resources = await client.list_resources()
        print("Resources:", [str(r.uri) for r in resources.resources])
        prompts = await client.list_prompts()
        print("Prompts:", [p.name for p in prompts.prompts])


if __name__ == "__main__":
    asyncio.run(main())
