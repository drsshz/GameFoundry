import asyncio
import json
from uuid import uuid4

from mcp import Client

from gamefoundry.settings import settings


async def call_tool(client: Client, name: str, arguments: dict) -> dict:
    result = await client.call_tool(name, arguments)
    if result.is_error or result.structured_content is None:
        raise RuntimeError(f"{name} failed: {result.content}")
    return result.structured_content


async def main() -> None:
    async with Client(str(settings.mcp_server_url)) as client:
        before = await call_tool(client, "get_game_state", {})
        assert before["food_remaining"] == 1
        assert before["ghost_positions"] == []
        assert "East" in before["legal_actions"]
        assert "North" not in before["legal_actions"]

        invalid = await client.call_tool(
            "apply_action",
            {
                "action": "North",
                "expected_version": before["version"],
                "command_id": str(uuid4()),
            },
        )
        assert invalid.is_error
        unchanged = await call_tool(client, "get_game_state", {})
        assert unchanged == before

        command = {
            "action": "East",
            "expected_version": before["version"],
            "command_id": str(uuid4()),
        }
        receipt = await call_tool(client, "apply_action", command)
        duplicate = await call_tool(client, "apply_action", command)
        lookup = await call_tool(
            client,
            "get_action_receipt",
            {"command_id": command["command_id"]},
        )
        after = await call_tool(client, "get_game_state", {})

        assert receipt == duplicate == lookup
        assert receipt["new_version"] == before["version"] + 1
        assert after == receipt["observation"]
        assert after["done"] and after["won"] and not after["lost"]

        terminal_action = await client.call_tool(
            "apply_action",
            {
                "action": "East",
                "expected_version": after["version"],
                "command_id": str(uuid4()),
            },
        )
        assert terminal_action.is_error

    print(json.dumps(receipt, indent=2))
    print("PASS: invalid action had no effect; final food wins; receipt replay and terminal rejection verified.")


if __name__ == "__main__":
    asyncio.run(main())
