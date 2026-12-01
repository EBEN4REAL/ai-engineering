
import asyncio
from mcp import Client


async def main():
    async with Client(
        "http://localhost:8000/mcp"
    ) as client:

        tools = await client.list_tools()

        print("Discovered tools:")
        for tool in tools.tools:
            print("-", tool.name)

        result = await client.call_tool(
            "get_payment_status",
            {"transaction_id": "TXN-1042"},
        )

        print("Payment:", result.structured_content)


if __name__ == "__main__":
    asyncio.run(main())
