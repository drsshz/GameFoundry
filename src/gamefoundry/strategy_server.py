from gamefoundry.a2a_runtime import (
    build_agent_app,
    build_agent_card,
    run_agent_app,
)
from gamefoundry.settings import settings
from gamefoundry.strategy_executor import StrategyCoordinatorExecutor


agent_card = build_agent_card(
    name="GameFoundry Strategy Coordinator",
    description=(
        "Runs bounded Pac-Man missions, reads and changes game state through "
        "MCP, and delegates route and ghost-risk analysis over A2A."
    ),
    skill_id="coordinate_pacman_mission",
    skill_name="Coordinate a bounded Pac-Man mission",
    skill_description=(
        "Accepts a versioned game ID and objective, resolves specialist "
        "recommendations, applies legal actions through MCP, and returns a "
        "mission report artifact."
    ),
    url=str(settings.strategy_url),
)
app = build_agent_app(agent_card, StrategyCoordinatorExecutor())


if __name__ == "__main__":
    run_agent_app(app, str(settings.strategy_url))
