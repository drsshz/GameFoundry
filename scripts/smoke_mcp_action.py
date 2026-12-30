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
        assert before["status"] in {"ongoing", "win", "loss"}
        assert before["player"]["direction"] in {"North", "South", "East", "West", "Stop"}
        assert all(
            len(ghost["position"]) == len(ghost["start_position"]) == 2
            and ghost["scared_timer"] >= 0
            and ghost["direction"] in {"North", "South", "East", "West", "Stop"}
            for ghost in before["ghosts"]
        )
        assert before["rules"]["ghost_policy"] == "RandomGhost"
        assert before["rules"]["scared_time_duration"] > 0
        assert before["rules"]["collision_tolerance"] > 0
        assert all(len(position) == 2 for position in before["items"]["food_positions"])
        assert all(len(position) == 2 for position in before["items"]["capsule_positions"])
        assert board["width"] > 0 and board["height"] > 0
        assert board["wall_positions"]

        if before["status"] != "ongoing":
            raise RuntimeError("The game has already ended.")

        moving_actions = [
            action
            for action in before["player"]["legal_actions"]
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

        assert after["player"]["position"] != before["player"]["position"]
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
