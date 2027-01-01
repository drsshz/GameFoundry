"""Wall-aware tactical evidence for the temporary scared-ghost phase."""
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from itertools import product
from math import ceil, floor

from gamefoundry.contracts import Action
from gamefoundry.route_planner import ACTION_DELTAS


Position = tuple[int, int]
CHASE_BUFFER_TURNS = 2


@dataclass(frozen=True)
class ChaseTarget:
    ghost_index: int
    distance_after_move: int
    scared_timer: int

    @property
    def capture_now(self) -> bool:
        return self.distance_after_move == 0


@lru_cache(maxsize=256)
def _distances(
    width: int, height: int, walls: frozenset[Position],
    targets: tuple[Position, ...],
) -> dict[Position, int]:
    """Reverse BFS to the stationary collision cells; private cached map."""
    distances = {target: 0 for target in targets}
    queue = deque(targets)
    while queue:
        x, y = queue.popleft()
        for dx, dy in ACTION_DELTAS.values():
            nx, ny = x + dx, y + dy
            neighbor = (nx, ny)
            if (
                0 <= nx < width and 0 <= ny < height
                and neighbor not in walls and neighbor not in distances
            ):
                distances[neighbor] = distances[x, y] + 1
                queue.append(neighbor)
    return distances


def chase_targets(
    position: Position,
    actions: tuple[Action, ...],
    ghosts: tuple[tuple[tuple[float, float], int], ...],
    width: int,
    height: int,
    walls: frozenset[Position],
    collision_tolerance: float,
) -> dict[Action, ChaseTarget]:
    """Return improving moves toward currently scared, plausibly reachable ghosts.

    Distances are to the ghost's current collision cells, not a prediction
    of its moving trajectory. Leave a small expiry buffer for pursuit, but
    allow immediate contact even on the last scared turn.
    """
    best: dict[Action, ChaseTarget] = {}
    for index, ((gx, gy), timer) in enumerate(ghosts, start=1):
        if timer <= 0:
            continue
        targets = tuple(sorted({
            (x, y)
            for x, y in product((floor(gx), ceil(gx)), (floor(gy), ceil(gy)))
            if 0 <= x < width and 0 <= y < height and (x, y) not in walls
            and abs(x - gx) + abs(y - gy) <= collision_tolerance
        }))
        if not targets:
            continue
        distances = _distances(width, height, walls, targets)
        current = distances.get(position)
        if current is None:
            continue
        for action in actions:
            dx, dy = ACTION_DELTAS.get(action, (0, 0))
            distance = distances.get((position[0] + dx, position[1] + dy))
            if distance is None:
                continue
            if distance != 0 and (
                distance >= current or timer < 1 + distance + CHASE_BUFFER_TURNS
            ):
                continue
            candidate = ChaseTarget(index, distance, timer)
            incumbent = best.get(action)
            if incumbent is None or (
                candidate.distance_after_move, -candidate.scared_timer, index
            ) < (
                incumbent.distance_after_move, -incumbent.scared_timer,
                incumbent.ghost_index,
            ):
                best[action] = candidate
    return best
