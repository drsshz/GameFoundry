from dataclasses import dataclass

from gamefoundry.contracts import (
    Action,
    ActionRisk,
    BoardMap,
    ExecutionMode,
    GameObservation,
    MissionObjective,
    RiskAssessment,
    RouteAssessment,
    RouteCandidate,
)


ACTION_FROM_DELTA: dict[tuple[int, int], Action] = {
    (0, 1): Action.NORTH,
    (0, -1): Action.SOUTH,
    (1, 0): Action.EAST,
    (-1, 0): Action.WEST,
}


class AssessmentError(ValueError):
    """An advisory response is inconsistent with its supplied snapshot."""


class NoRouteError(AssessmentError):
    """No supplied legal route reaches remaining food."""


class RiskThresholdError(AssessmentError):
    """Every available food route exceeds the mission risk threshold."""


@dataclass(frozen=True)
class Decision:
    action: Action
    route: RouteCandidate | None
    risk: ActionRisk | None
    reason: str


def choose_action(
    *,
    observation: GameObservation,
    board_map: BoardMap,
    execution_mode: ExecutionMode,
    objective: MissionObjective,
    routes: RouteAssessment | None = None,
    risks: RiskAssessment | None = None,
    max_acceptable_risk: float = 0.0,
) -> Decision:
    if execution_mode == ExecutionMode.MCP_BASELINE:
        return choose_manhattan_baseline(observation)
    if routes is None or risks is None:
        raise AssessmentError("Multi-agent mode requires both specialist results.")
    return choose_multi_agent_action(
        observation=observation,
        board_map=board_map,
        routes=routes,
        risks=risks,
        objective=objective,
        max_acceptable_risk=max_acceptable_risk,
    )


def choose_multi_agent_action(
    *,
    observation: GameObservation,
    board_map: BoardMap,
    routes: RouteAssessment,
    risks: RiskAssessment,
    objective: MissionObjective,
    max_acceptable_risk: float,
) -> Decision:
    _validate_assessment_version(
        observation.game_id,
        observation.version,
        routes.game_id,
        routes.observed_version,
        "route",
    )
    _validate_assessment_version(
        observation.game_id,
        observation.version,
        risks.game_id,
        risks.observed_version,
        "risk",
    )

    legal_actions = set(observation.player.legal_actions)
    risk_by_action = _unique_risk_actions(risks)
    if set(risk_by_action) != legal_actions:
        raise AssessmentError("Risk assessment must cover every legal action exactly once.")

    route_by_action = _unique_routes(observation, board_map, routes)
    if not route_by_action:
        raise NoRouteError("Route Planner returned no route to remaining food.")

    candidates: list[tuple[RouteCandidate, ActionRisk]] = []
    for action, route in route_by_action.items():
        risk = risk_by_action[action]
        if risk.death_probability >= 1.0:
            continue
        if (
            objective == MissionObjective.SURVIVAL_FIRST
            and risk.death_probability > max_acceptable_risk
        ):
            continue
        candidates.append((route, risk))

    if not candidates:
        raise RiskThresholdError(
            "No food route has a non-lethal risk estimate within policy."
        )

    if objective == MissionObjective.SURVIVAL_FIRST:
        route, risk = min(
            candidates,
            key=lambda item: (
                item[1].death_probability,
                item[0].distance,
                -item[0].expected_food_reward,
                item[0].first_action.value,
                item[0].target_food,
            ),
        )
        reason = (
            "survival_first: lowest-risk route within threshold, then shortest "
            "distance"
        )
    else:
        route, risk = min(
            candidates,
            key=lambda item: (
                -_score_first_utility(item[0], item[1]),
                item[0].distance,
                item[1].death_probability,
                item[0].first_action.value,
                item[0].target_food,
            ),
        )
        reason = (
            "score_first: highest expected food reward per step after "
            "one-turn death-risk discount"
        )

    return Decision(route.first_action, route, risk, reason)


def choose_manhattan_baseline(observation: GameObservation) -> Decision:
    """Choose a legal move that minimizes Manhattan distance to remaining food."""

    if not observation.items.food_positions:
        raise NoRouteError("The baseline has no remaining food target.")

    start_x, start_y = observation.player.position
    if not start_x.is_integer() or not start_y.is_integer():
        raise AssessmentError("Baseline requires a grid-aligned player position.")

    choices: list[tuple[int, str, Action]] = []
    for action in observation.player.legal_actions:
        if action == Action.STOP:
            continue
        dx, dy = {
            Action.NORTH: (0, 1),
            Action.SOUTH: (0, -1),
            Action.EAST: (1, 0),
            Action.WEST: (-1, 0),
        }[action]
        next_position = (int(start_x) + dx, int(start_y) + dy)
        distance = min(
            abs(next_position[0] - food_x) + abs(next_position[1] - food_y)
            for food_x, food_y in observation.items.food_positions
        )
        choices.append((distance, action.value, action))

    if not choices:
        raise NoRouteError("The baseline has no legal moving action.")
    _, _, action = min(choices)
    return Decision(
        action=action,
        route=None,
        risk=None,
        reason="mcp_baseline: legal move nearest to food by Manhattan distance",
    )


def _validate_assessment_version(
    expected_game_id: str,
    expected_version: int,
    actual_game_id: str,
    actual_version: int,
    kind: str,
) -> None:
    if actual_game_id != expected_game_id or actual_version != expected_version:
        raise AssessmentError(f"{kind} assessment refers to a different snapshot.")


def _unique_risk_actions(
    assessment: RiskAssessment,
) -> dict[Action, ActionRisk]:
    result: dict[Action, ActionRisk] = {}
    for candidate in assessment.candidates:
        if candidate.action in result:
            raise AssessmentError("Risk assessment contains a duplicate action.")
        result[candidate.action] = candidate
    return result


def _unique_routes(
    observation: GameObservation,
    board_map: BoardMap,
    assessment: RouteAssessment,
) -> dict[Action, RouteCandidate]:
    result: dict[Action, RouteCandidate] = {}
    if any(not value.is_integer() for value in observation.player.position):
        raise AssessmentError("Route validation requires a grid-aligned player tile.")
    start = tuple(int(value) for value in observation.player.position)
    walls = set(board_map.wall_positions)
    food_positions = set(observation.items.food_positions)

    for candidate in assessment.candidates:
        action = candidate.first_action
        if action in result:
            raise AssessmentError("Route assessment contains a duplicate first action.")
        if action not in observation.player.legal_actions or action == Action.STOP:
            raise AssessmentError("Route assessment recommends an illegal first action.")
        if candidate.target_food not in food_positions:
            raise AssessmentError("Route assessment target is not remaining food.")
        if not candidate.path or candidate.path[0] != start:
            raise AssessmentError("Route path does not start at the observed player tile.")
        if candidate.path[-1] != candidate.target_food:
            raise AssessmentError("Route path does not end at its target food.")
        if candidate.distance != len(candidate.path) - 1:
            raise AssessmentError("Route distance does not match path length.")
        for position in candidate.path:
            x, y = position
            if not (0 <= x < board_map.width and 0 <= y < board_map.height):
                raise AssessmentError("Route path leaves the board map.")
            if position in walls:
                raise AssessmentError("Route path crosses a wall.")
        for first, second in zip(candidate.path, candidate.path[1:]):
            if abs(first[0] - second[0]) + abs(first[1] - second[1]) != 1:
                raise AssessmentError("Route path contains a non-adjacent step.")
        first_delta = (
            candidate.path[1][0] - candidate.path[0][0],
            candidate.path[1][1] - candidate.path[0][1],
        ) if len(candidate.path) > 1 else None
        if first_delta is None or ACTION_FROM_DELTA[first_delta] != action:
            raise AssessmentError("Route path does not match its first action.")
        result[action] = candidate
    return result


def _score_first_utility(route: RouteCandidate, risk: ActionRisk) -> float:
    steps = max(route.distance, 1)
    expected_reward_rate = route.expected_food_reward / steps
    return expected_reward_rate * (1.0 - risk.death_probability)
