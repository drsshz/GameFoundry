import asyncio
import json
from uuid import uuid4

from a2a.client import ClientConfig, create_client
from a2a.helpers import get_message_text, new_text_message
from a2a.types import Role, SendMessageRequest
from mcp import Client as MCPClient

from gamefoundry.contracts import Action, GameObservation
from gamefoundry.settings import settings


async def get_observation() -> GameObservation:
    """Ask the Observer Agent for a game state through A2A."""

    client = await create_client(
        agent=str(settings.a2a_url),
        client_config=ClientConfig(streaming=False),
    )

    try:
        request = SendMessageRequest(
            message=new_text_message(
                "Get the current game state",
                role=Role.ROLE_USER,
            )
        )

        async for response in client.send_message(request):
            # Our Observer Agent currently returns a direct Message.
            if response.HasField("message"):
                text = get_message_text(response.message)
                return GameObservation.model_validate_json(text)

        raise RuntimeError("Observer returned no direct message.")
    finally:
        await client.close()


def choose_action(observation: GameObservation) -> Action:
    """Choose the first legal action that moves Pac-Man."""

    for action in observation.legal_actions:
        if action != Action.STOP:
            return action

    raise RuntimeError("No moving action is available.")


async def apply_action(
    action: Action,
    expected_version: int,
) -> GameObservation:
    """Send the selected action to the game through MCP."""

    async with MCPClient(str(settings.mcp_server_url)) as client:
        result = await client.call_tool(
            "apply_action",
            {
                "action": action.value,
                "expected_version": expected_version,
                "command_id": str(uuid4()),
            },
        )

    if result.is_error or result.structured_content is None:
        raise RuntimeError(f"MCP action failed: {result.content}")

    receipt = result.structured_content
    return GameObservation.model_validate(receipt["observation"])


async def main() -> None:
    before = await get_observation()

    if before.done:
        print("Game has already ended.")
        return

    action = choose_action(before)
    after = await apply_action(action, before.version)

    print("Observation received through A2A:")
    print(json.dumps(before.model_dump(mode="json"), indent=2))

    print(f"\nChosen action: {action.value}")

    print("\nResult received through MCP:")
    print(json.dumps(after.model_dump(mode="json"), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
