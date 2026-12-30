import unittest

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
from gamefoundry.strategy_policy import (
    AssessmentError,
    RiskThresholdError,
    choose_action,
)


def make_observation() -> GameObservation:
    return GameObservation(
        game_id="policy-fixture",
        version=9,
        player_position=(1.0, 1.0),
        player_direction=Action.STOP,
        ghost_positions=[],
        ghost_start_positions=[],
        ghost_directions=[],
        ghost_scared_timers=[],
        ghost_policy="RandomGhost",
        scared_time_duration=40,
        collision_tolerance=0.7,
        food_positions=[(2, 1), (1, 3)],
        capsule_positions=[],
        food_remaining=2,
        score=0,
        legal_actions=[Action.NORTH, Action.EAST],
        done=False,
        won=False,
        lost=False,
    )


def make_routes(version: int = 9) -> RouteAssessment:
    return RouteAssessment(
        game_id="policy-fixture",
        observed_version=version,
        candidates=[
            RouteCandidate(
                first_action=Action.EAST,
                target_food=(2, 1),
                distance=1,
                path=[(1, 1), (2, 1)],
            ),
            RouteCandidate(
                first_action=Action.NORTH,
                target_food=(1, 3),
                distance=2,
                path=[(1, 1), (1, 2), (1, 3)],
            ),
        ],
    )


def make_risks(
    north: float = 0.0,
    east: float = 0.0,
    version: int = 9,
) -> RiskAssessment:
    return RiskAssessment(
        game_id="policy-fixture",
        observed_version=version,
        horizon_turns=1,
        ghost_policy="RandomGhost",
        assumptions=["fixture"],
        candidates=[
            ActionRisk(
                action=Action.NORTH,
                death_probability=north,
                evaluated_sequences=1,
                lethal_sequences=int(north > 0),
            ),
            ActionRisk(
                action=Action.EAST,
                death_probability=east,
                evaluated_sequences=1,
                lethal_sequences=int(east > 0),
            ),
        ],
    )


def make_board() -> BoardMap:
    return BoardMap(
        layout_id="policy-fixture",
        width=4,
        height=4,
        wall_positions=(),
    )


class StrategyPolicyTests(unittest.TestCase):
    def test_survival_first_rejects_short_route_above_risk_threshold(self) -> None:
        decision = choose_action(
            observation=make_observation(),
            board_map=make_board(),
            execution_mode=ExecutionMode.MULTI_AGENT,
            objective=MissionObjective.SURVIVAL_FIRST,
            routes=make_routes(),
            risks=make_risks(east=0.1),
            max_acceptable_risk=0.05,
        )

        self.assertEqual(decision.action, Action.NORTH)
        self.assertEqual(decision.route.target_food, (1, 3))

    def test_survival_first_stops_if_every_route_exceeds_threshold(self) -> None:
        with self.assertRaises(RiskThresholdError):
            choose_action(
                observation=make_observation(),
                board_map=make_board(),
                execution_mode=ExecutionMode.MULTI_AGENT,
                objective=MissionObjective.SURVIVAL_FIRST,
                routes=make_routes(),
                risks=make_risks(north=0.2, east=0.1),
                max_acceptable_risk=0.05,
            )

    def test_score_first_uses_food_rate_discounted_by_one_turn_risk(self) -> None:
        decision = choose_action(
            observation=make_observation(),
            board_map=make_board(),
            execution_mode=ExecutionMode.MULTI_AGENT,
            objective=MissionObjective.SCORE_FIRST,
            routes=make_routes(),
            risks=make_risks(east=0.1),
        )

        self.assertEqual(decision.action, Action.EAST)

    def test_rejects_stale_specialist_result(self) -> None:
        with self.assertRaisesRegex(AssessmentError, "different snapshot"):
            choose_action(
                observation=make_observation(),
                board_map=make_board(),
                execution_mode=ExecutionMode.MULTI_AGENT,
                objective=MissionObjective.SURVIVAL_FIRST,
                routes=make_routes(version=8),
                risks=make_risks(),
            )

    def test_baseline_chooses_nearest_food_by_manhattan_distance(self) -> None:
        decision = choose_action(
            observation=make_observation(),
            board_map=make_board(),
            execution_mode=ExecutionMode.MCP_BASELINE,
            objective=MissionObjective.SURVIVAL_FIRST,
        )

        self.assertEqual(decision.action, Action.EAST)
        self.assertIsNone(decision.risk)


if __name__ == "__main__":
    unittest.main()
