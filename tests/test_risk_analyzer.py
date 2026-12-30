import unittest

from gamefoundry.contracts import Action, BoardMap, GameObservation
from gamefoundry.risk_analyzer import assess_risk


def make_observation(
    *,
    player_position: tuple[float, float] = (1.0, 1.0),
    action: Action = Action.EAST,
    ghost_positions: list[tuple[float, float]] | None = None,
    ghost_directions: list[Action] | None = None,
    ghost_scared_timers: list[int] | None = None,
    ghost_start_positions: list[tuple[float, float]] | None = None,
    food_positions: list[tuple[int, int]] | None = None,
    capsule_positions: list[tuple[int, int]] | None = None,
) -> GameObservation:
    ghosts = ghost_positions or []
    return GameObservation(
        game_id="risk-fixture",
        version=3,
        player_position=player_position,
        player_direction=Action.STOP,
        ghost_positions=ghosts,
        ghost_start_positions=ghost_start_positions or ghosts,
        ghost_directions=ghost_directions or [],
        ghost_scared_timers=ghost_scared_timers or [],
        ghost_policy="RandomGhost",
        scared_time_duration=40,
        collision_tolerance=0.7,
        food_positions=food_positions or [],
        capsule_positions=capsule_positions or [],
        food_remaining=len(food_positions or []),
        score=0,
        legal_actions=[action],
        done=False,
        won=False,
        lost=False,
    )


def open_board() -> BoardMap:
    return BoardMap(
        layout_id="risk-fixture",
        width=5,
        height=5,
        wall_positions=(),
    )


class RiskAnalyzerTests(unittest.TestCase):
    def test_exactly_counts_one_lethal_random_ghost_choice(self) -> None:
        observation = make_observation(
            ghost_positions=[(3.0, 1.0)],
            ghost_directions=[Action.NORTH],
            ghost_scared_timers=[0],
            ghost_start_positions=[(4.0, 4.0)],
        )

        assessment = assess_risk(observation, open_board())

        candidate = assessment.candidates[0]
        self.assertAlmostEqual(candidate.death_probability, 1 / 3)
        self.assertEqual(candidate.evaluated_sequences, 3)
        self.assertEqual(candidate.lethal_sequences, 1)

    def test_reports_immediate_collision_as_certain_death(self) -> None:
        observation = make_observation(
            ghost_positions=[(2.0, 1.0)],
            ghost_directions=[Action.NORTH],
            ghost_scared_timers=[0],
            ghost_start_positions=[(4.0, 4.0)],
        )

        assessment = assess_risk(observation, open_board())

        self.assertEqual(assessment.candidates[0].death_probability, 1.0)
        self.assertEqual(assessment.candidates[0].lethal_sequences, 1)

    def test_capsule_turns_an_immediate_collision_into_a_scared_capture(self) -> None:
        observation = make_observation(
            ghost_positions=[(2.0, 1.0)],
            ghost_directions=[Action.NORTH],
            ghost_scared_timers=[0],
            ghost_start_positions=[(4.0, 4.0)],
            capsule_positions=[(2, 1)],
        )

        assessment = assess_risk(observation, open_board())

        self.assertEqual(assessment.candidates[0].death_probability, 0.0)

    def test_last_food_win_precedes_ghost_collision_check(self) -> None:
        observation = make_observation(
            ghost_positions=[(2.0, 1.0)],
            ghost_directions=[Action.NORTH],
            ghost_scared_timers=[0],
            ghost_start_positions=[(4.0, 4.0)],
            food_positions=[(2, 1)],
        )

        assessment = assess_risk(observation, open_board())

        self.assertEqual(assessment.candidates[0].death_probability, 0.0)

    def test_scared_half_step_collision_is_not_lethal(self) -> None:
        observation = make_observation(
            ghost_positions=[(3.0, 1.0)],
            ghost_directions=[Action.WEST],
            ghost_scared_timers=[2],
            ghost_start_positions=[(4.0, 4.0)],
        )

        assessment = assess_risk(observation, open_board())

        self.assertEqual(assessment.candidates[0].death_probability, 0.0)

    def test_rejects_misaligned_ghost_state(self) -> None:
        observation = make_observation(
            ghost_positions=[(3.0, 1.0)],
            ghost_directions=[Action.NORTH],
            ghost_scared_timers=[],
            ghost_start_positions=[(4.0, 4.0)],
        )

        with self.assertRaisesRegex(ValueError, "arrays must align"):
            assess_risk(observation, open_board())


if __name__ == "__main__":
    unittest.main()
