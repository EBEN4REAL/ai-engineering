
import asyncio

from mcp import Client
from mcp.types import TextResourceContents

from server import mcp


async def main():
    # Connect directly to our MCPServer in memory.
    # No network connection or subprocess is needed.
    async with Client(mcp) as client:

        # ---------------------------------
        # 1. Discover tools
        # ---------------------------------
        tool_list = await client.list_tools()

        print("\nAVAILABLE TOOLS")

        for tool in tool_list.tools:
            print("23 => ", tool.model_dump_json(indent=2, exclude_none=True))

        for tool in tool_list.tools:
            print("Name:", tool.name)
            print("Description:", tool.description)
            print("Input schema:", tool.input_schema)

        # ---------------------------------
        # 2. Invoke a tool
        # ---------------------------------
        result = await client.call_tool(
            "get_payment_status",
            {"transaction_id": "TXN-1042"},
        )

        print("\nPAYMENT TOOL RESULT")
        print("Structured output:", result.structured_content)
        print("Tool error:", result.is_error)

        # ---------------------------------
        # 3. Read an MCP resource
        # ---------------------------------
        resources = await client.list_resources()

        print("\nAVAILABLE RESOURCES")
        for resource in resources.resources:
            print("4 => ", tool.model_dump_json(indent=2, exclude_none=True))
            print(resource.uri)

        content = await client.read_resource(
            "payment://docs/error-codes"
        )

        for item in content.contents:
            if isinstance(item, TextResourceContents):
                print("\nRESOURCE CONTENT")
                print(item.text)

        # ---------------------------------
        # 4. Retrieve a prompt
        # ---------------------------------
        prompts = await client.list_prompts()

        print("\nAVAILABLE PROMPTS")
        for prompt in prompts.prompts:
            print(prompt.name)

        prompt_result = await client.get_prompt(
            "investigate_payment",
            {"transaction_id": "TXN-1042"},
        )

        for message in prompt_result.messages:
            print("\nPROMPT MESSAGE")
            print(message.role, message.content)


if __name__ == "__main__":
    asyncio.run(main())
