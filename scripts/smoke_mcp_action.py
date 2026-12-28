import asyncio
import json
from gamefoundry.settings import settings
from mcp import Client


async def call_tool(client: Client, name: str, arguments: dict) -> dict:
    result = await client.call_tool(name, arguments)

    if result.is_error or result.structured_content is None:
        raise RuntimeError(f"{name} failed: {result.content}")

    return result.structured_content


async def main() -> None:

    async with Client(settings.mcp_server_url) as client:
        before = await call_tool(client, "get_game_state", {})

        if before["done"]:
            raise RuntimeError("The game has already ended.")

        moving_actions = [
            action
            for action in before["legal_actions"]
            if action != "Stop"
        ]

        if not moving_actions:
            raise RuntimeError("No moving action is currently available.")

        action = moving_actions[0]

        after = await call_tool(
            client,
            "apply_action",
            {"action": action},
        )

        observed = await call_tool(client, "get_game_state", {})

        assert after["player_position"] != before["player_position"]
        assert observed == after

        print(f"Action: {action}")
        print("Before:")
        print(json.dumps(before, indent=2))
        print("After:")
        print(json.dumps(after, indent=2))
        print("PASS: move applied and subsequent observation matches.")


if __name__ == "__main__":
    asyncio.run(main())