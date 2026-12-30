import unittest

from gamefoundry.contracts import (Action, BoardMap, GameObservation, PlayerObservation, GhostObservation, BoardItems, GameRules, GameStatus)
from pydantic import ValidationError
from gamefoundry.risk_analyzer import assess_risk


def make_observation(
    *,
    player_position: tuple[float, float] = (1.0, 1.0),
    action: Action = Action.EAST,
    ghosts: tuple[GhostObservation, ...] = (),
    food_positions: list[tuple[int, int]] | None = None,
    capsule_positions: list[tuple[int, int]] | None = None,
) -> GameObservation:
    return GameObservation(
        game_id="risk-fixture",
        version=3,
        player=PlayerObservation(position=player_position, direction=Action.STOP, legal_actions=(action,)),
        ghosts=ghosts,
        items=BoardItems(food_positions=tuple(food_positions or []), capsule_positions=tuple(capsule_positions or [])),
        rules=GameRules(ghost_policy="RandomGhost", scared_time_duration=40, collision_tolerance=0.7),
        score=0,
        status=GameStatus.ONGOING,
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
            ghosts=(GhostObservation(position=(3.0, 1.0), direction=Action.NORTH, scared_timer=0, start_position=(4.0, 4.0)),),
        )

        assessment = assess_risk(observation, open_board())

        candidate = assessment.candidates[0]
        self.assertAlmostEqual(candidate.death_probability, 1 / 3)
        self.assertEqual(candidate.evaluated_sequences, 3)
        self.assertEqual(candidate.lethal_sequences, 1)

    def test_reports_immediate_collision_as_certain_death(self) -> None:
        observation = make_observation(
            ghosts=(GhostObservation(position=(2.0, 1.0), direction=Action.NORTH, scared_timer=0, start_position=(4.0, 4.0)),),
        )

        assessment = assess_risk(observation, open_board())

        self.assertEqual(assessment.candidates[0].death_probability, 1.0)
        self.assertEqual(assessment.candidates[0].lethal_sequences, 1)

    def test_capsule_turns_an_immediate_collision_into_a_scared_capture(self) -> None:
        observation = make_observation(
            ghosts=(GhostObservation(position=(2.0, 1.0), direction=Action.NORTH, scared_timer=0, start_position=(4.0, 4.0)),),
            capsule_positions=[(2, 1)],
        )

        assessment = assess_risk(observation, open_board())

        self.assertEqual(assessment.candidates[0].death_probability, 0.0)

    def test_last_food_win_precedes_ghost_collision_check(self) -> None:
        observation = make_observation(
            ghosts=(GhostObservation(position=(2.0, 1.0), direction=Action.NORTH, scared_timer=0, start_position=(4.0, 4.0)),),
            food_positions=[(2, 1)],
        )

        assessment = assess_risk(observation, open_board())

        self.assertEqual(assessment.candidates[0].death_probability, 0.0)

    def test_scared_half_step_collision_is_not_lethal(self) -> None:
        observation = make_observation(
            ghosts=(GhostObservation(position=(3.0, 1.0), direction=Action.WEST, scared_timer=2, start_position=(4.0, 4.0)),),
        )

        assessment = assess_risk(observation, open_board())

        self.assertEqual(assessment.candidates[0].death_probability, 0.0)

    def test_rejects_incomplete_ghost_state(self) -> None:
        with self.assertRaises(ValidationError):
            GhostObservation.model_validate({
                "position": [3.0, 1.0],
                "direction": "North",
                "start_position": [4.0, 4.0],
            })


if __name__ == "__main__":
    unittest.main()
