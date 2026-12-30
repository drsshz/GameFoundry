from collections import deque

from gamefoundry.contracts import (
    Action,
    BoardMap,
    GameObservation,
    RouteAssessment,
    RouteCandidate,
)


ACTION_DELTAS: dict[Action, tuple[int, int]] = {
    Action.NORTH: (0, 1),
    Action.SOUTH: (0, -1),
    Action.EAST: (1, 0),
    Action.WEST: (-1, 0),
}

NEIGHBOR_ORDER = (
    Action.NORTH,
    Action.SOUTH,
    Action.EAST,
    Action.WEST,
)


def plan_routes(
    observation: GameObservation,
    board_map: BoardMap,
) -> RouteAssessment:
    """Find one shortest route to reachable food for each legal first move."""

    player_x, player_y = observation.player.position
    if not player_x.is_integer() or not player_y.is_integer():
        raise ValueError("Route planning requires a grid-aligned player position.")

    start = (int(player_x), int(player_y))
    walls = set(board_map.wall_positions)
    foods = set(observation.items.food_positions)

    if not _is_open(start, board_map, walls):
        raise ValueError("Player position is outside the open board topology.")

    candidates: list[RouteCandidate] = []
    for action in observation.player.legal_actions:
        if action == Action.STOP:
            continue

        delta = ACTION_DELTAS[action]
        first_position = (start[0] + delta[0], start[1] + delta[1])
        if not _is_open(first_position, board_map, walls):
            raise ValueError(
                f"Legal action {action.value} points into a blocked map cell."
            )

        path = _shortest_food_path(
            start=start,
            first_position=first_position,
            foods=foods,
            board_map=board_map,
            walls=walls,
        )
        if path is None:
            continue

        candidates.append(
            RouteCandidate(
                first_action=action,
                target_food=path[-1],
                distance=len(path) - 1,
                path=path,
            )
        )

    candidates.sort(
        key=lambda candidate: (
            candidate.distance,
            candidate.first_action.value,
            candidate.target_food,
        )
    )
    return RouteAssessment(
        game_id=observation.game_id,
        observed_version=observation.version,
        candidates=candidates,
    )


def _shortest_food_path(
    *,
    start: tuple[int, int],
    first_position: tuple[int, int],
    foods: set[tuple[int, int]],
    board_map: BoardMap,
    walls: set[tuple[int, int]],
) -> list[tuple[int, int]] | None:
    if not foods:
        return None

    queue = deque([first_position])
    parents: dict[tuple[int, int], tuple[int, int] | None] = {
        start: None,
        first_position: start,
    }
    target: tuple[int, int] | None = None

    while queue:
        position = queue.popleft()
        if position in foods:
            target = position
            break

        for action in NEIGHBOR_ORDER:
            delta = ACTION_DELTAS[action]
            neighbor = (position[0] + delta[0], position[1] + delta[1])
            if neighbor in parents or not _is_open(neighbor, board_map, walls):
                continue
            parents[neighbor] = position
            queue.append(neighbor)

    if target is None:
        return None

    path: list[tuple[int, int]] = []
    current: tuple[int, int] | None = target
    while current is not None:
        path.append(current)
        current = parents[current]
    path.reverse()
    return path


def _is_open(
    position: tuple[int, int],
    board_map: BoardMap,
    walls: set[tuple[int, int]],
) -> bool:
    x, y = position
    return (
        0 <= x < board_map.width
        and 0 <= y < board_map.height
        and position not in walls
    )
