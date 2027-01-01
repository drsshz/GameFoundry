"""Small deterministic engine fixture tests; no vendor or network required."""
import random
import unittest
from copy import deepcopy
from unittest.mock import patch
from types import SimpleNamespace

from pydantic import ValidationError

from gamefoundry.contracts import Action, RolloutAssessment, RolloutCandidate
from gamefoundry.rollout import estimate_rollouts


class FixtureState:
    explored = {"original"}

    def __init__(self):
        self.turn = 0
        self.first = None
        self.win = self.loss = False
        self.data = SimpleNamespace(_eaten=[False, False])

    def isWin(self):
        return self.win

    def isLose(self):
        return self.loss

    def getNumAgents(self):
        return 2

    def getNumFood(self):
        return 0 if self.win else 3

    def getScore(self):
        return 100 if self.win else -500 if self.loss else -self.turn

    def getLegalActions(self, index):
        if self.win or self.loss:
            raise AssertionError("Terminal state must not be expanded")
        return ["East", "West", "North"] if index == 0 else ["North", "South"]

    def generateSuccessor(self, index, action):
        self.explored.add(self)
        state = deepcopy(self)
        if index == 0:
            state.turn += 1
            state.data._eaten = [False, action == "West"]
            if state.turn == 1:
                state.first = action
                state.win = action == "North"
        elif state.turn == 2 and state.first == "East" and action == "North":
            state.loss = True
        return state


class RolloutTests(unittest.TestCase):
    def estimate(self, state, horizon=2):
        return estimate_rollouts(
            state, game_id="fixture", version=3, horizon_turns=horizon,
            samples_per_action=64, seed=3,
        )

    @patch("gamefoundry.rollout.continuation_action", return_value="East")
    def test_future_deaths_and_terminal_win(self, _):
        state = FixtureState()
        short = self.estimate(state, horizon=1)
        long = self.estimate(state)
        first = {c.action: c for c in short.candidates}
        future = {c.action: c for c in long.candidates}
        self.assertEqual(first[Action.EAST].deaths, 0)
        self.assertGreater(future[Action.EAST].deaths, 0)
        self.assertLess(future[Action.EAST].deaths, 64)
        self.assertEqual(future[Action.WEST].deaths, 0)
        self.assertEqual(future[Action.NORTH].wins, 64)
        self.assertEqual(future[Action.NORTH].mean_food_collected, 3)
        self.assertEqual(future[Action.WEST].samples_with_ghost_capture, 64)
        self.assertEqual(future[Action.WEST].mean_ghosts_eaten, 1)
        self.assertEqual(future[Action.WEST].samples_with_surviving_capture, 64)
        self.assertEqual(future[Action.EAST].samples_with_ghost_capture, 0)

    @patch("gamefoundry.rollout.continuation_action", return_value="East")
    def test_capture_followed_by_death_is_not_surviving_capture(self, _):
        class CaptureThenLoss(FixtureState):
            def generateSuccessor(self, index, action):
                state = super().generateSuccessor(index, action)
                if index == 0 and state.turn == 1 and action == "East":
                    state.data._eaten = [False, True]
                return state

        result = self.estimate(CaptureThenLoss())
        east = next(c for c in result.candidates if c.action == Action.EAST)
        self.assertEqual(east.samples_with_ghost_capture, 64)
        self.assertGreater(east.deaths, 0)
        self.assertEqual(east.samples_with_surviving_capture, 64 - east.deaths)

    @patch("gamefoundry.rollout.continuation_action", return_value="East")
    def test_reproducibility_and_no_live_mutation(self, _):
        state = FixtureState()
        explored = FixtureState.explored
        rng = random.getstate()
        first = self.estimate(state)
        self.assertEqual(first, self.estimate(state))
        self.assertEqual(state.turn, 0)
        self.assertIsNone(state.first)
        self.assertIs(FixtureState.explored, explored)
        self.assertEqual(explored, {"original"})
        self.assertEqual(random.getstate(), rng)

    def test_explored_restored_after_exception(self):
        explored = FixtureState.explored
        with patch("gamefoundry.rollout.continuation_action", side_effect=RuntimeError("boom")):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                self.estimate(FixtureState())
        self.assertIs(FixtureState.explored, explored)

    def test_invalid_budget_and_terminal_snapshot(self):
        with self.assertRaises(ValueError):
            self.estimate(FixtureState(), horizon=9)
        state = FixtureState()
        state.win = True
        with self.assertRaises(ValueError):
            self.estimate(state)

    def test_contract_rejects_impossible_counts_and_duplicate_actions(self):
        candidate = RolloutCandidate(action=Action.EAST, deaths=65, wins=0,
                                     mean_food_collected=0, mean_score_delta=0,
                                     samples_with_ghost_capture=0, samples_with_surviving_capture=0, mean_ghosts_eaten=0)
        kwargs = dict(game_id="fixture", observed_version=0, horizon_turns=5,
                      samples_per_action=64, seed=0)
        with self.assertRaises(ValidationError):
            RolloutAssessment(**kwargs, candidates=[candidate])
        valid = candidate.model_copy(update={"deaths": 0})
        with self.assertRaises(ValidationError):
            RolloutAssessment(**kwargs, candidates=[
                valid.model_copy(update={"samples_with_ghost_capture": 65})
            ])
        with self.assertRaises(ValidationError):
            RolloutAssessment(**kwargs, candidates=[
                valid.model_copy(update={"samples_with_surviving_capture": 1})
            ])
        with self.assertRaises(ValidationError):
            RolloutAssessment(**kwargs, candidates=[
                valid.model_copy(update={"samples_with_ghost_capture": 1})
            ])
        with self.assertRaises(ValidationError):
            RolloutAssessment(**kwargs, candidates=[valid, valid])
