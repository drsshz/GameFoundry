import json
from urllib.parse import urlsplit
import uvicorn
from a2a.helpers import new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import (
    create_agent_card_routes,
    create_jsonrpc_routes,
)
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    Role,
)
from mcp import Client
from starlette.applications import Starlette

from gamefoundry.settings import settings



class GameObserverExecutor(AgentExecutor):
    async def execute(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        """Read the current game state through MCP."""

        async with Client(str(settings.mcp_server_url)) as client:
            result = await client.call_tool("get_game_state", {})

        if result.is_error or result.structured_content is None:
            raise RuntimeError(f"MCP tool call failed: {result.content}")

        response = json.dumps(result.structured_content, indent=2)

        await event_queue.enqueue_event(
            new_text_message(response, role=Role.ROLE_AGENT)
        )

    async def cancel(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        raise NotImplementedError("Cancellation is not supported.")


skill = AgentSkill(
    id="observe_game",
    name="Observe game",
    description="Read the current game state through the MCP server.",
    tags=["game", "observation"],
    input_modes=["text/plain"],
    output_modes=["text/plain"],
)

agent_card = AgentCard(
    name="GameFoundry Observer",
    description="Returns a GameFoundry game observation using MCP.",
    version="0.1.0",
    default_input_modes=["text/plain"],
    default_output_modes=["text/plain"],
    capabilities=AgentCapabilities(streaming=False),
    supported_interfaces=[
        AgentInterface(
            protocol_binding="JSONRPC",
            protocol_version="1.0",
            url=str(settings.a2a_url),
        )
    ],
    skills=[skill],
)

request_handler = DefaultRequestHandler(
    agent_executor=GameObserverExecutor(),
    task_store=InMemoryTaskStore(),
    agent_card=agent_card,
)

routes = []
routes.extend(create_agent_card_routes(agent_card))
routes.extend(create_jsonrpc_routes(request_handler, "/"))

app = Starlette(routes=routes)


if __name__ == "__main__":
    url = urlsplit(str(settings.a2a_url))
    if url.hostname is None:
        raise ValueError("MCP server URL must include a hostname")
    uvicorn.run(app, host=url.hostname, port=url.port or 9999)