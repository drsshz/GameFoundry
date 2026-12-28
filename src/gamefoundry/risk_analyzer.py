from dataclasses import dataclass
from math import floor

from gamefoundry.contracts import (
    Action,
    ActionRisk,
    BoardMap,
    GameObservation,
    RiskAssessment,
)


ACTION_DELTAS: dict[Action, tuple[int, int]] = {
    Action.NORTH: (0, 1),
    Action.SOUTH: (0, -1),
    Action.EAST: (1, 0),
    Action.WEST: (-1, 0),
    Action.STOP: (0, 0),
}
REVERSE_ACTION: dict[Action, Action] = {
    Action.NORTH: Action.SOUTH,
    Action.SOUTH: Action.NORTH,
    Action.EAST: Action.WEST,
    Action.WEST: Action.EAST,
    Action.STOP: Action.STOP,
}
GHOST_ACTION_ORDER = (
    Action.NORTH,
    Action.SOUTH,
    Action.EAST,
    Action.WEST,
    Action.STOP,
)
POSITION_TOLERANCE = 0.001


@dataclass(frozen=True)
class _Ghost:
    position: tuple[float, float]
    direction: Action
    scared_timer: int
    start_position: tuple[float, float]


@dataclass(frozen=True)
class _Outcomes:
    death_probability: float
    evaluated_sequences: int
    lethal_sequences: int


def assess_risk(
    observation: GameObservation,
    board_map: BoardMap,
) -> RiskAssessment:
    """Exactly enumerate lethal outcomes for one Pac-Man/ghost turn cycle."""

    if observation.ghost_policy != "RandomGhost":
        raise ValueError(
            f"Unsupported ghost policy: {observation.ghost_policy}"
        )

    ghost_count = len(observation.ghost_positions)
    if not (
        len(observation.ghost_directions)
        == len(observation.ghost_scared_timers)
        == len(observation.ghost_start_positions)
        == ghost_count
    ):
        raise ValueError("Ghost position, direction, timer, and start arrays must align.")

    if observation.done:
        return RiskAssessment(
            game_id=observation.game_id,
            observed_version=observation.version,
            horizon_turns=1,
            candidates=[],
            ghost_policy=observation.ghost_policy,
            assumptions=_assumptions(),
        )

    player_x, player_y = observation.player_position
    if not _is_grid_aligned((player_x, player_y)):
        raise ValueError("Risk analysis requires a grid-aligned Pac-Man position.")

    walls = set(board_map.wall_positions)
    ghosts = tuple(
        _Ghost(position, direction, timer, start)
        for position, direction, timer, start in zip(
            observation.ghost_positions,
            observation.ghost_directions,
            observation.ghost_scared_timers,
            observation.ghost_start_positions,
            strict=True,
        )
    )

    candidates: list[ActionRisk] = []
    for action in observation.legal_actions:
        result = _assess_action(
            action=action,
            observation=observation,
            board_map=board_map,
            walls=walls,
            initial_ghosts=ghosts,
        )
        candidates.append(
            ActionRisk(
                action=action,
                death_probability=result.death_probability,
                evaluated_sequences=result.evaluated_sequences,
                lethal_sequences=result.lethal_sequences,
            )
        )

    return RiskAssessment(
        game_id=observation.game_id,
        observed_version=observation.version,
        horizon_turns=1,
        candidates=candidates,
        ghost_policy=observation.ghost_policy,
        assumptions=_assumptions(),
    )


def _assess_action(
    *,
    action: Action,
    observation: GameObservation,
    board_map: BoardMap,
    walls: set[tuple[int, int]],
    initial_ghosts: tuple[_Ghost, ...],
) -> _Outcomes:
    dx, dy = ACTION_DELTAS[action]
    player_position = (
        observation.player_position[0] + dx,
        observation.player_position[1] + dy,
    )
    if not _is_open(player_position, board_map, walls):
        raise ValueError(f"Legal Pac-Man action {action.value} points into a wall.")

    ghosts = initial_ghosts
    if player_position in observation.capsule_positions:
        ghosts = tuple(
            _Ghost(
                ghost.position,
                ghost.direction,
                observation.scared_time_duration,
                ghost.start_position,
            )
            for ghost in ghosts
        )

    # Berkeley stops ghost turns if Pac-Man consumes the last remaining food.
    if (
        observation.food_remaining == 1
        and player_position in observation.food_positions
    ):
        return _Outcomes(0.0, 1, 0)

    ghosts, immediate_death = _resolve_player_move_collision(
        player_position,
        ghosts,
        observation.collision_tolerance,
    )
    if immediate_death:
        return _Outcomes(1.0, 1, 1)

    return _enumerate_ghost_turns(
        ghost_index=0,
        player_position=player_position,
        ghosts=ghosts,
        board_map=board_map,
        walls=walls,
        collision_tolerance=observation.collision_tolerance,
    )


def _resolve_player_move_collision(
    player_position: tuple[float, float],
    ghosts: tuple[_Ghost, ...],
    collision_tolerance: float,
) -> tuple[tuple[_Ghost, ...], bool]:
    resolved: list[_Ghost] = []
    for ghost in ghosts:
        if _manhattan_distance(player_position, ghost.position) <= collision_tolerance:
            if ghost.scared_timer <= 0:
                return ghosts, True
            resolved.append(
                _Ghost(ghost.start_position, Action.STOP, 0, ghost.start_position)
            )
        else:
            resolved.append(ghost)
    return tuple(resolved), False


def _enumerate_ghost_turns(
    *,
    ghost_index: int,
    player_position: tuple[float, float],
    ghosts: tuple[_Ghost, ...],
    board_map: BoardMap,
    walls: set[tuple[int, int]],
    collision_tolerance: float,
) -> _Outcomes:
    if ghost_index == len(ghosts):
        return _Outcomes(0.0, 1, 0)

    ghost = ghosts[ghost_index]
    legal_actions = _legal_ghost_actions(ghost, board_map, walls)
    if not legal_actions:
        raise ValueError(f"Ghost {ghost_index + 1} has no legal action.")

    probability = 0.0
    evaluated_sequences = 0
    lethal_sequences = 0
    branch_probability = 1.0 / len(legal_actions)
    for action in legal_actions:
        next_ghost = _move_ghost(ghost, action)
        next_ghosts = list(ghosts)
        next_ghosts[ghost_index] = next_ghost

        if _manhattan_distance(player_position, next_ghost.position) <= collision_tolerance:
            if next_ghost.scared_timer <= 0:
                probability += branch_probability
                evaluated_sequences += 1
                lethal_sequences += 1
                continue
            next_ghosts[ghost_index] = _Ghost(
                next_ghost.start_position,
                Action.STOP,
                0,
                next_ghost.start_position,
            )

        child = _enumerate_ghost_turns(
            ghost_index=ghost_index + 1,
            player_position=player_position,
            ghosts=tuple(next_ghosts),
            board_map=board_map,
            walls=walls,
            collision_tolerance=collision_tolerance,
        )
        probability += branch_probability * child.death_probability
        evaluated_sequences += child.evaluated_sequences
        lethal_sequences += child.lethal_sequences

    return _Outcomes(probability, evaluated_sequences, lethal_sequences)


def _legal_ghost_actions(
    ghost: _Ghost,
    board_map: BoardMap,
    walls: set[tuple[int, int]],
) -> tuple[Action, ...]:
    if not _is_grid_aligned(ghost.position):
        return (ghost.direction,)

    x = int(ghost.position[0] + 0.5)
    y = int(ghost.position[1] + 0.5)
    possible: list[Action] = []
    for action in GHOST_ACTION_ORDER:
        dx, dy = ACTION_DELTAS[action]
        if _is_open((x + dx, y + dy), board_map, walls):
            possible.append(action)

    if Action.STOP in possible:
        possible.remove(Action.STOP)
    reverse = REVERSE_ACTION[ghost.direction]
    if reverse in possible and len(possible) > 1:
        possible.remove(reverse)
    return tuple(possible)


def _move_ghost(ghost: _Ghost, action: Action) -> _Ghost:
    speed = 0.5 if ghost.scared_timer > 0 else 1.0
    dx, dy = ACTION_DELTAS[action]
    position = (ghost.position[0] + dx * speed, ghost.position[1] + dy * speed)
    timer = max(0, ghost.scared_timer - 1)
    if ghost.scared_timer == 1:
        position = (float(floor(position[0] + 0.5)), float(floor(position[1] + 0.5)))
    return _Ghost(position, action, timer, ghost.start_position)


def _is_grid_aligned(position: tuple[float, float]) -> bool:
    return all(abs(value - round(value)) <= POSITION_TOLERANCE for value in position)


def _is_open(
    position: tuple[float, float],
    board_map: BoardMap,
    walls: set[tuple[int, int]],
) -> bool:
    if not _is_grid_aligned(position):
        return True
    x = int(round(position[0]))
    y = int(round(position[1]))
    return 0 <= x < board_map.width and 0 <= y < board_map.height and (x, y) not in walls


def _manhattan_distance(
    first: tuple[float, float],
    second: tuple[float, float],
) -> float:
    return abs(first[0] - second[0]) + abs(first[1] - second[1])


def _assumptions() -> list[str]:
    return [
        "RandomGhost samples uniformly from the engine's legal actions.",
        "Risk covers the candidate Pac-Man move and the following ghost cycle only.",
        "Berkeley ghost reversal, scared speed/timer, capsule, and collision rules are modeled.",
        "Future Pac-Man decisions and later ghost cycles are outside this horizon.",
    ]
