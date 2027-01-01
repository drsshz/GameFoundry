import argparse
import random
import sys
from functools import cache
from threading import Lock
from typing import cast
from uuid import uuid4
from urllib.parse import urlsplit

from mcp.server import MCPServer

from gamefoundry.contracts import (
    Action,
    ActionReceipt,
    BoardMap,
    GameObservation,
    PlayerObservation,
    GhostObservation,
    BoardItems,
    GameRules,
    GameStatus,
    RolloutAssessment,
)
from gamefoundry.settings import settings
from gamefoundry.native_gui import DisplayFrames, run_native_gui
from gamefoundry.rollout import estimate_rollouts


# Berkeley modules use top-level imports such as "from game import ...".
sys.path.insert(0, str(settings.engine_dir))

from game import Grid
from ghostAgents import RandomGhost
from layout import Layout, tryToLoad
from pacman import COLLISION_TOLERANCE, SCARED_TIME, GameState


mcp = MCPServer(settings.mcp_server_name)
state_lock = Lock()


def load_layout() -> Layout:
    loaded_layout = tryToLoad(str(settings.layout_path))
    if loaded_layout is None:
        raise RuntimeError(f"Game layout not found: {settings.layout_path}")
    return loaded_layout


layout: Layout = load_layout()

if settings.ghost_seed is not None:
    random.seed(settings.ghost_seed)

state: GameState = GameState()
state.initialize(layout, layout.getNumGhosts())
game_id = str(uuid4())
state_version = 0
display_frames: DisplayFrames | None = None
command_payloads: dict[str, tuple[Action, int]] = {}
command_receipts: dict[str, ActionReceipt] = {}


def observe(game_state: GameState) -> GameObservation:
    """Convert the engine state into an MCP-friendly observation."""

    food_grid = cast(Grid, game_state.getFood())
    ghost_states = game_state.getGhostStates()
    return GameObservation(
        game_id=game_id,
        version=state_version,
        player=PlayerObservation(
            position=game_state.getPacmanPosition(),
            direction=Action(game_state.getPacmanState().getDirection()),
            legal_actions=tuple(game_state.getLegalActions(0)),
        ),
        ghosts=tuple(
            GhostObservation(
                position=ghost.getPosition(),
                start_position=ghost.start.getPosition(),
                direction=Action(ghost.getDirection()),
                scared_timer=ghost.scaredTimer,
            )
            for ghost in ghost_states
        ),
        items=BoardItems(
            food_positions=tuple(food_grid.asList()),
            capsule_positions=tuple(game_state.getCapsules()),
        ),
        rules=GameRules(
            ghost_policy="RandomGhost",
            scared_time_duration=SCARED_TIME,
            collision_tolerance=COLLISION_TOLERANCE,
        ),
        score=game_state.getScore(),
        status=GameStatus.from_flags(won=game_state.isWin(), lost=game_state.isLose()),
    )


@cache
def board_map() -> BoardMap:
    """Construct and cache the immutable board topology."""
    walls = layout.walls
    return BoardMap(
        layout_id=settings.layout.removesuffix(".lay"),
        width=walls.width,
        height=walls.height,
        wall_positions=tuple(walls.asList()),
    )


@mcp.tool()
def get_game_state() -> GameObservation:
    """Return the current read-only game state."""

    with state_lock:
        return observe(state)


@mcp.tool()
def get_board_map() -> BoardMap:
    """Return the immutable layout topology for route and risk analysis."""

    with state_lock:
        return board_map()


@mcp.tool()
def evaluate_actions(
    expected_game_id: str,
    expected_version: int,
    horizon_turns: int = 5,
    samples_per_action: int = 64,
) -> RolloutAssessment:
    """Read-only Monte Carlo evidence for the exact observed game/version."""
    with state_lock:
        if expected_game_id != game_id or expected_version != state_version:
            raise ValueError("Stale game snapshot for rollouts.")
        return estimate_rollouts(
            state, game_id=game_id, version=state_version,
            horizon_turns=horizon_turns, samples_per_action=samples_per_action,
            seed=state_version,
        )


@mcp.tool()
def apply_action(
    action: Action,
    expected_version: int,
    command_id: str,
) -> ActionReceipt:
    """Apply one version-checked action and return its idempotent receipt."""

    global state
    global state_version

    with state_lock:
        normalized_command_id = command_id.strip()
        if not normalized_command_id:
            raise ValueError("command_id must not be empty.")

        previous_payload = command_payloads.get(normalized_command_id)
        if previous_payload is not None:
            if previous_payload != (action, expected_version):
                raise ValueError(
                    "command_id was already used with a different payload."
                )
            return command_receipts[normalized_command_id]

        if expected_version != state_version:
            raise ValueError(
                f"Stale game version: expected {expected_version}, "
                f"current version is {state_version}."
            )

        if state.isWin() or state.isLose():
            raise ValueError("The game has already ended.")

        legal_actions = state.getLegalActions(0)

        if action.value not in legal_actions:
            raise ValueError(
                f"Illegal action: {action.value}. "
                f"Legal actions: {legal_actions}"
            )

        frames = []
        next_state = state.generateSuccessor(0, action.value)
        if display_frames is not None:
            frames.append(display_frames.capture(next_state.data))

        for ghost_index in range(1, next_state.getNumAgents()):
            if next_state.isWin() or next_state.isLose():
                break

            ghost = RandomGhost(ghost_index)
            ghost_action = ghost.getAction(next_state)
            next_state = next_state.generateSuccessor(
                ghost_index,
                ghost_action,
            )
            if display_frames is not None:
                frames.append(display_frames.capture(next_state.data))

        previous_version = state_version
        state = next_state
        state_version += 1
        receipt = ActionReceipt(
            command_id=normalized_command_id,
            game_id=game_id,
            previous_version=previous_version,
            new_version=state_version,
            action=action,
            observation=observe(state),
        )
        command_payloads[normalized_command_id] = (action, expected_version)
        command_receipts[normalized_command_id] = receipt
        if display_frames is not None:
            display_frames.publish(frames)
        return receipt


@mcp.tool()
def get_action_receipt(command_id: str) -> ActionReceipt:
    """Return a previously committed action receipt by command ID."""

    with state_lock:
        receipt = command_receipts.get(command_id.strip())
        if receipt is None:
            raise ValueError(f"No receipt found for command_id: {command_id}")
        return receipt


def main() -> None:
    global display_frames
    parser = argparse.ArgumentParser(description="GameFoundry MCP server")
    parser.add_argument("--gui", action="store_true", help="Use the local Berkeley graphics UI")
    parser.add_argument("--zoom", type=float, default=1.0, help="Native GUI scale, 0.25–4")
    parser.add_argument(
        "--frame-time", type=float, default=0.4,
        help="Native player animation seconds per move, 0–2",
    )
    args = parser.parse_args()
    if not 0.25 <= args.zoom <= 4 or not 0 <= args.frame_time <= 2:
        parser.error("Use --zoom 0.25–4 and --frame-time 0–2.")
    url = urlsplit(str(settings.mcp_server_url))

    if url.hostname is None:
        raise ValueError("MCP server URL must include a hostname")

    def serve() -> None:
        mcp.run(
            transport="streamable-http",
            host=url.hostname,
            port=url.port or 8000,
        )

    if args.gui:
        display_frames = DisplayFrames()
        run_native_gui(
            state.data, display_frames, serve,
            zoom=args.zoom, frame_time=args.frame_time,
        )
    else:
        serve()


if __name__ == "__main__":
    main()
