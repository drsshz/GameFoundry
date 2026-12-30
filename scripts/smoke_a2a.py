import asyncio
import json
from uuid import uuid4

from a2a.client import ClientConfig, create_client
from a2a.helpers import new_text_message
from a2a.types import Role, SendMessageRequest, TaskState
from mcp import Client as MCPClient

from gamefoundry.contracts import MissionReport, MissionRequest
from gamefoundry.settings import settings


async def main() -> None:
    async with MCPClient(str(settings.mcp_server_url)) as client:
        state_result = await client.call_tool("get_game_state", {})
    if state_result.is_error or state_result.structured_content is None:
        raise RuntimeError(f"MCP get_game_state failed: {state_result.content}")

    mission = MissionRequest(
        mission_id=str(uuid4()),
        game_id=state_result.structured_content["game_id"],
        max_turns=1,
        call_budget=8,
        deadline_seconds=30,
        max_acceptable_risk=1.0,
    )
    client = await create_client(
        agent=str(settings.strategy_url),
        client_config=ClientConfig(streaming=False),
    )
    try:
        request = SendMessageRequest(
            message=new_text_message(
                mission.model_dump_json(),
                media_type="application/json",
                role=Role.ROLE_USER,
            )
        )
        report: MissionReport | None = None
        task_state = None
        async for response in client.send_message(request):
            if not response.HasField("task"):
                continue
            task = response.task
            task_state = task.status.state
            for artifact in task.artifacts:
                for part in artifact.parts:
                    if part.text:
                        report = MissionReport.model_validate_json(part.text)
    finally:
        await client.close()

    if report is None:
        raise RuntimeError("Strategy returned no mission-report artifact.")
    assert task_state == TaskState.TASK_STATE_COMPLETED
    assert report.mission_id == mission.mission_id
    assert report.metrics.calls.route_agent_calls >= 1
    assert report.metrics.calls.risk_agent_calls >= 1
    assert report.progress.turns_completed == 1
    assert report.metrics.calls.mcp_actions == 1
    print(json.dumps(report.model_dump(mode="json"), indent=2))
    print("PASS: one bounded A2A mission delegated and committed through MCP.")


if __name__ == "__main__":
    asyncio.run(main())
