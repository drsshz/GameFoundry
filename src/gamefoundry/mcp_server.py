import sys
from enum import StrEnum
from threading import Lock
from gamefoundry.contracts import Action, GameObservation
from mcp.server import MCPServer
from urllib.parse import urlsplit

from gamefoundry.settings import settings


# Berkeley modules use top-level imports such as "from game import ...".
sys.path.insert(0, str(settings.engine_dir))

from layout import tryToLoad
from pacman import GameState


mcp = MCPServer(settings.mcp_server_name)
state_lock = Lock()

layout = tryToLoad(str(settings.layout_path))

if layout is None:
    raise RuntimeError(
        f"Game layout not found: {settings.layout_path}"
    )

state: GameState = GameState()
state.initialize(layout, layout.getNumGhosts())


def observe(game_state: GameState) -> GameObservation:
    """Convert the engine state into an MCP-friendly observation."""

    return GameObservation(
        player_position=game_state.getPacmanPosition(),
        ghost_positions=game_state.getGhostPositions(),
        food_remaining=game_state.getNumFood(),
        score=game_state.getScore(),
        legal_actions=game_state.getLegalActions(0),
        done=game_state.isWin() or game_state.isLose(),
    )


@mcp.tool()
def get_game_state() -> GameObservation:
    """Return the current read-only game state."""

    with state_lock:
        return observe(state)


@mcp.tool()
def apply_action(action: Action) -> GameObservation:
    """Apply one legal Pac-Man action and return the resulting state."""

    global state

    with state_lock:
        if state.isWin() or state.isLose():
            raise ValueError("The game has already ended.")

        legal_actions = state.getLegalActions(0)

        if action.value not in legal_actions:
            raise ValueError(
                f"Illegal action: {action.value}. "
                f"Legal actions: {legal_actions}"
            )

        state = state.generateSuccessor(0, action.value)
        return observe(state)


if __name__ == "__main__":
    url = urlsplit(settings.mcp_server_url)

    if url.hostname is None:
        raise ValueError("MCP server URL must include a hostname")

    mcp.run(
        transport="streamable-http",
        host=url.hostname,
        port=url.port if url.port is not None else 8000,
    )