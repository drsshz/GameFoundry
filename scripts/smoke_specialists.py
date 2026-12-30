import asyncio

from a2a.client import ClientConfig, create_client
from a2a.helpers import get_message_text, new_text_message
from a2a.types import Role, SendMessageRequest
from mcp import Client as MCPClient

from gamefoundry.contracts import (
    RiskAnalysisRequest,
    RiskAssessment,
    RouteAssessment,
)
from gamefoundry.settings import settings


async def call_mcp(client: MCPClient, name: str) -> dict:
    result = await client.call_tool(name, {})
    if result.is_error or result.structured_content is None:
        raise RuntimeError(f"MCP {name} failed: {result.content}")
    return result.structured_content


async def call_specialist(url: str, payload: str) -> str:
    client = await create_client(
        agent=url,
        client_config=ClientConfig(streaming=False),
    )
    try:
        request = SendMessageRequest(
            message=new_text_message(
                payload,
                media_type="application/json",
                role=Role.ROLE_USER,
            )
        )
        async for response in client.send_message(request):
            if response.HasField("message"):
                return get_message_text(response.message)
        raise RuntimeError(f"Specialist at {url} returned no message.")
    finally:
        await client.close()


async def main() -> None:
    async with MCPClient(str(settings.mcp_server_url)) as client:
        observation_data = await call_mcp(client, "get_game_state")
        board_data = await call_mcp(client, "get_board_map")

    request = RiskAnalysisRequest.model_validate(
        {"observation": observation_data, "board_map": board_data}
    )
    payload = request.model_dump_json()
    route_task = call_specialist(str(settings.route_planner_url), payload)
    risk_task = call_specialist(str(settings.risk_analyst_url), payload)
    route_json, risk_json = await asyncio.gather(route_task, risk_task)
    routes = RouteAssessment.model_validate_json(route_json)
    risks = RiskAssessment.model_validate_json(risk_json)

    assert routes.game_id == request.observation.game_id
    assert routes.observed_version == request.observation.version
    assert risks.game_id == request.observation.game_id
    assert risks.observed_version == request.observation.version
    assert {candidate.action for candidate in risks.candidates} == set(
        request.observation.player.legal_actions
    )
    assert all(
        candidate.first_action in request.observation.player.legal_actions
        for candidate in routes.candidates
    )

    print(f"Food route candidates: {len(routes.candidates)}")
    print(f"Risk action candidates: {len(risks.candidates)}")
    print("PASS: both independent A2A specialists returned typed assessments.")


if __name__ == "__main__":
    asyncio.run(main())
