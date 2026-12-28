from gamefoundry.a2a_runtime import (
    build_agent_app,
    build_agent_card,
    run_agent_app,
)
from gamefoundry.settings import settings
from gamefoundry.specialist_agents import RiskAnalystExecutor


agent_card = build_agent_card(
    name="GameFoundry Ghost Risk Analyst",
    description=(
        "Enumerates one-turn lethal outcomes for supplied Pac-Man moves "
        "under the Berkeley RandomGhost policy."
    ),
    skill_id="analyze_ghost_risk",
    skill_name="Analyze one-turn ghost risk",
    skill_description=(
        "Returns exact one-turn enumeration probabilities from the supplied "
        "observation and board map; does not call MCP or mutate game state."
    ),
    url=str(settings.risk_analyst_url),
)
app = build_agent_app(agent_card, RiskAnalystExecutor())


if __name__ == "__main__":
    run_agent_app(app, str(settings.risk_analyst_url))
