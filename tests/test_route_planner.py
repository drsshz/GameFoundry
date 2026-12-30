import unittest

from gamefoundry.contracts import Action, BoardMap, GameObservation
from gamefoundry.route_planner import plan_routes


def make_observation(
    *,
    player_position: tuple[float, float],
    food_positions: list[tuple[int, int]],
    legal_actions: list[Action],
) -> GameObservation:
    return GameObservation(
        game_id="fixture-game",
        version=7,
        player_position=player_position,
        player_direction=Action.STOP,
        ghost_positions=[],
        ghost_start_positions=[],
        ghost_directions=[],
        ghost_scared_timers=[],
        ghost_policy="RandomGhost",
        scared_time_duration=40,
        collision_tolerance=0.7,
        food_positions=food_positions,
        capsule_positions=[],
        food_remaining=len(food_positions),
        score=0,
        legal_actions=legal_actions,
        done=False,
        won=False,
        lost=False,
    )


class RoutePlannerTests(unittest.TestCase):
    def test_ranks_direct_food_route_before_longer_route(self) -> None:
        observation = make_observation(
            player_position=(1.0, 1.0),
            food_positions=[(3, 1)],
            legal_actions=[Action.NORTH, Action.EAST, Action.STOP],
        )
        board_map = BoardMap(
            layout_id="open-fixture",
            width=5,
            height=5,
            wall_positions=(),
        )

        assessment = plan_routes(observation, board_map)

        self.assertEqual(assessment.game_id, "fixture-game")
        self.assertEqual(assessment.observed_version, 7)
        self.assertEqual(assessment.candidates[0].first_action, Action.EAST)
        self.assertEqual(assessment.candidates[0].distance, 2)
        self.assertEqual(
            assessment.candidates[0].path,
            [(1, 1), (2, 1), (3, 1)],
        )
        self.assertEqual(assessment.candidates[1].distance, 4)

    def test_bfs_routes_around_a_wall(self) -> None:
        observation = make_observation(
            player_position=(1.0, 1.0),
            food_positions=[(3, 1)],
            legal_actions=[Action.NORTH],
        )
        board_map = BoardMap(
            layout_id="detour-fixture",
            width=5,
            height=3,
            wall_positions=((2, 1),),
        )

        assessment = plan_routes(observation, board_map)

        candidate = assessment.candidates[0]
        self.assertEqual(candidate.distance, 4)
        self.assertEqual(candidate.path[0], (1, 1))
        self.assertEqual(candidate.path[-1], (3, 1))
        self.assertNotIn((2, 1), candidate.path)

    def test_omits_first_moves_that_cannot_reach_food(self) -> None:
        observation = make_observation(
            player_position=(1.0, 1.0),
            food_positions=[(3, 1)],
            legal_actions=[Action.NORTH],
        )
        board_map = BoardMap(
            layout_id="split-fixture",
            width=5,
            height=3,
            wall_positions=((2, 0), (2, 1), (2, 2)),
        )

        assessment = plan_routes(observation, board_map)

        self.assertEqual(assessment.candidates, [])

    def test_rejects_non_grid_aligned_player_position(self) -> None:
        observation = make_observation(
            player_position=(1.5, 1.0),
            food_positions=[(3, 1)],
            legal_actions=[Action.EAST],
        )
        board_map = BoardMap(
            layout_id="fractional-fixture",
            width=5,
            height=3,
            wall_positions=(),
        )

        with self.assertRaisesRegex(ValueError, "grid-aligned"):
            plan_routes(observation, board_map)


if __name__ == "__main__":
    unittest.main()
