import asyncio
import json
from uuid import uuid4

from gamefoundry.settings import settings
from mcp import Client


async def call_tool(client: Client, name: str, arguments: dict) -> dict:
    result = await client.call_tool(name, arguments)

    if result.is_error or result.structured_content is None:
        raise RuntimeError(f"{name} failed: {result.content}")

    return result.structured_content


async def main() -> None:

    async with Client(str(settings.mcp_server_url)) as client:
        before = await call_tool(client, "get_game_state", {})
        board = await call_tool(client, "get_board_map", {})

        assert before["game_id"]
        assert before["version"] >= 0
        assert before["done"] == (before["won"] or before["lost"])
        assert not (before["won"] and before["lost"])
        assert before["player_direction"] in {"North", "South", "East", "West", "Stop"}
        assert len(before["ghost_directions"]) == len(before["ghost_positions"])
        assert len(before["ghost_start_positions"]) == len(before["ghost_positions"])
        assert len(before["ghost_scared_timers"]) == len(before["ghost_positions"])
        assert all(timer >= 0 for timer in before["ghost_scared_timers"])
        assert before["ghost_policy"] == "RandomGhost"
        assert before["scared_time_duration"] > 0
        assert before["collision_tolerance"] > 0
        assert len(before["food_positions"]) == before["food_remaining"]
        assert all(len(position) == 2 for position in before["capsule_positions"])
        assert board["width"] > 0 and board["height"] > 0
        assert board["wall_positions"]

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
        command_id = str(uuid4())
        command = {
            "action": action,
            "expected_version": before["version"],
            "command_id": command_id,
        }

        receipt = await call_tool(client, "apply_action", command)
        duplicate_receipt = await call_tool(
            client,
            "apply_action",
            command,
        )
        looked_up_receipt = await call_tool(
            client,
            "get_action_receipt",
            {"command_id": command_id},
        )
        after = receipt["observation"]

        observed = await call_tool(client, "get_game_state", {})

        assert after["player_position"] != before["player_position"]
        assert after["game_id"] == before["game_id"]
        assert after["version"] == before["version"] + 1
        assert receipt["previous_version"] == before["version"]
        assert receipt["new_version"] == after["version"]
        assert duplicate_receipt == receipt
        assert looked_up_receipt == receipt
        assert observed == after

        conflicting_result = await client.call_tool(
            "apply_action",
            {
                **command,
                "action": "Stop" if action != "Stop" else "North",
            },
        )
        assert conflicting_result.is_error

        stale_result = await client.call_tool(
            "apply_action",
            {
                "action": action,
                "expected_version": before["version"],
                "command_id": str(uuid4()),
            },
        )
        assert stale_result.is_error

        print(f"Action: {action}")
        print("Before:")
        print(json.dumps(before, indent=2))
        print("Receipt:")
        print(json.dumps(receipt, indent=2))
        print("After:")
        print(json.dumps(after, indent=2))
        print("Board map:")
        print(json.dumps(board, indent=2))
        print(
            "PASS: versioned map/observation, duplicate-safe action, "
            "receipt lookup, conflicting command and stale version verified."
        )


if __name__ == "__main__":
    asyncio.run(main())
