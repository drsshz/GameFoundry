from gamefoundry.a2a_runtime import (
    build_agent_app,
    build_agent_card,
    run_agent_app,
)
from gamefoundry.settings import settings
from gamefoundry.specialist_agents import RoutePlannerExecutor


agent_card = build_agent_card(
    name="GameFoundry Food Route Planner",
    description=(
        "Finds deterministic shortest food routes through the supplied "
        "Pac-Man board topology."
    ),
    skill_id="food_route_planning",
    skill_name="Plan routes to food",
    skill_description=(
        "Runs breadth-first search over an immutable game observation and "
        "board map; does not call MCP or mutate game state."
    ),
    url=str(settings.route_planner_url),
)
app = build_agent_app(agent_card, RoutePlannerExecutor())


if __name__ == "__main__":
    run_agent_app(app, str(settings.route_planner_url))
