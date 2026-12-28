import asyncio
import json

from mcp import Client
from gamefoundry.settings import settings

async def main() -> None:
    

    async with Client(str(settings.mcp_server_url)) as client:
        tools = await client.list_tools()
        print("Tools:", [tool.name for tool in tools.tools])

        result = await client.call_tool("get_game_state", {})

        if result.is_error or result.structured_content is None:
            raise RuntimeError(f"Tool call failed: {result.content}")

        print(json.dumps(result.structured_content, indent=2))


if __name__ == "__main__":
    asyncio.run(main())