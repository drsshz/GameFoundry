from urllib.parse import urlsplit

import uvicorn
from a2a.server.agent_execution import AgentExecutor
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
)
from starlette.applications import Starlette


def build_agent_card(
    *,
    name: str,
    description: str,
    skill_id: str,
    skill_name: str,
    skill_description: str,
    url: str,
) -> AgentCard:
    skill = AgentSkill(
        id=skill_id,
        name=skill_name,
        description=skill_description,
        tags=["gamefoundry", "analysis"],
        input_modes=["application/json"],
        output_modes=["application/json"],
    )
    return AgentCard(
        name=name,
        description=description,
        version="0.3.0",
        default_input_modes=["application/json"],
        default_output_modes=["application/json"],
        capabilities=AgentCapabilities(streaming=False),
        supported_interfaces=[
            AgentInterface(
                protocol_binding="JSONRPC",
                protocol_version="1.0",
                url=url,
            )
        ],
        skills=[skill],
    )


def build_agent_app(agent_card: AgentCard, executor: AgentExecutor) -> Starlette:
    request_handler = DefaultRequestHandler(
        agent_executor=executor,
        task_store=InMemoryTaskStore(),
        agent_card=agent_card,
    )
    routes = [
        *create_agent_card_routes(agent_card),
        *create_jsonrpc_routes(request_handler, "/"),
    ]
    return Starlette(routes=routes)


def run_agent_app(app: Starlette, url: str) -> None:
    parsed_url = urlsplit(url)
    if parsed_url.hostname is None:
        raise ValueError(f"A2A URL must include a hostname: {url}")
    uvicorn.run(app, host=parsed_url.hostname, port=parsed_url.port or 80)
