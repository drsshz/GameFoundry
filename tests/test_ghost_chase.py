import unittest
from types import SimpleNamespace

from gamefoundry.contracts import Action
from gamefoundry.ghost_chase import chase_targets
from gamefoundry.rollout import continuation_action


class GhostChaseTests(unittest.TestCase):
    def test_wall_detour_is_preferred_over_manhattan_direction(self):
        # A wall separates the player and target. East leads into a
        # dead end, whereas North reduces the real maze distance.
        options = chase_targets(
            (1, 1), (Action.NORTH, Action.EAST, Action.STOP),
            (((4, 1), 20),), 6, 5,
            frozenset({(3, 0), (3, 1), (2, 0), (2, 2)}), 0.7,
        )
        self.assertIn(Action.NORTH, options)
        self.assertNotIn(Action.EAST, options)
        self.assertNotIn(Action.STOP, options)

    def test_half_cell_ghost_can_be_captured_on_last_scared_turn(self):
        options = chase_targets(
            (1, 1), (Action.EAST, Action.WEST),
            (((2.5, 1), 1),), 5, 5, frozenset(), 0.7,
        )
        self.assertTrue(options[Action.EAST].capture_now)
        self.assertNotIn(Action.WEST, options)

    def test_expiring_or_active_ghost_is_not_chased(self):
        for timer in (0, 1, 2, 3):
            with self.subTest(timer=timer):
                self.assertEqual(chase_targets(
                    (1, 1), (Action.EAST,), (((4, 1), timer),),
                    6, 5, frozenset(), 0.7,
                ), {})

    def test_rollout_continuation_prefers_food_and_chases_only_on_tie(self):
        class Grid:
            width = height = 5
            def __getitem__(self, _): return [False] * 5
            def asList(self): return []
        class State:
            def getPacmanPosition(self): return (1, 1)
            def getFood(self): return SimpleNamespace(asList=lambda: self.food)
            def getCapsules(self): return []
            def getGhostStates(self):
                return [SimpleNamespace(scaredTimer=self.timer, getPosition=lambda: (3, 1))]
            def getWalls(self): return Grid()
            def getLegalActions(self, _): return ["North", "East", "Stop"]
        state = State()
        state.timer = 20
        state.food = [(1, 2), (1, 3)]
        self.assertEqual(continuation_action(state), "North")
        # Equally good food progress permits a nearby capture opportunity.
        state.food = [(2, 2), (4, 4)]
        self.assertEqual(continuation_action(state), "East")
        state.food = [(1, 2), (1, 3)]
        state.timer = 0
        self.assertEqual(continuation_action(state), "North")
