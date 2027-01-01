import io
import json
import unittest
from collections import Counter
from unittest.mock import AsyncMock, patch

from gamefoundry.contracts import (
    Action, ActionReceipt, BoardItems, BoardMap, GameObservation,
    GameRules, GameStatus, GhostObservation, PlayerObservation,
    RolloutAssessment, RolloutCandidate,
)
from gamefoundry.llm_agent import MoveChoice, _ollama_choice, build_evidence, main, play_game


BOARD = BoardMap(layout_id="synthetic", width=5, height=5, wall_positions=())


def observation(version: int = 0, terminal: bool = False) -> GameObservation:
    return GameObservation(
        game_id="fixture",
        version=version,
        player=PlayerObservation(
            position=(1, 1 + version),
            direction=Action.NORTH if version else Action.STOP,
            legal_actions=(Action.EAST, Action.NORTH, Action.STOP) if not terminal else (),
        ),
        ghosts=(),
        items=BoardItems(
            food_positions=() if terminal else ((2, 1),),
            capsule_positions=(),
        ),
        rules=GameRules(
            ghost_policy="RandomGhost", scared_time_duration=40, collision_tolerance=0.7
        ),
        score=float(version),
        status=GameStatus.WIN if terminal else GameStatus.ONGOING,
    )


class FakeGame:
    def __init__(self) -> None:
        self.state = observation()
        self.calls = []
        self.failure = None
        self.bad_receipt = False

    async def call(self, name, args):
        self.calls.append((name, args))
        if name == "get_game_state":
            return self.state.model_dump(mode="json")
        if name == "get_board_map":
            return BOARD.model_dump(mode="json")
        if name == "apply_action":
            if self.failure:
                raise self.failure
            before = self.state.version
            self.state = observation(before + 1, terminal=before == 1)
            receipt = ActionReceipt(
                command_id="wrong" if self.bad_receipt else args["command_id"],
                game_id="fixture",
                previous_version=before,
                new_version=before + 1,
                action=args["action"],
                observation=self.state,
            )
            return receipt.model_dump(mode="json")
        raise AssertionError(name)


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_controls_moves_and_fresh_receipts_feed_next_decision(self):
        game = FakeGame()
        evidence_seen = []

        async def choose(evidence):
            evidence_seen.append(evidence)
            # Deliberately choose North instead of the shortest East route.
            return MoveChoice(action=Action.NORTH, reason="Explore another route.")

        result = await play_game(game.call, choose, lookahead_turns=0, objective="Explore", max_turns=10)
        self.assertEqual(result.status, GameStatus.WIN)
        self.assertEqual(
            [name for name, _ in game.calls],
            ["get_game_state", "get_board_map", "apply_action", "apply_action"],
        )
        self.assertEqual([x["observation"]["version"] for x in evidence_seen], [0, 1])
        self.assertEqual(evidence_seen[1]["recent_moves"][0]["action"], "North")
        self.assertEqual(evidence_seen[0]["objective"], "Explore")
        self.assertEqual(evidence_seen[0]["candidates"][0]["nearest_food_distance"], 1)
        self.assertEqual(game.calls[2][1]["action"], "North")
        self.assertEqual(game.calls[3][1]["expected_version"], 1)
        self.assertNotEqual(game.calls[2][1]["command_id"], game.calls[3][1]["command_id"])

    async def test_illegal_choice_never_mutates(self):
        game = FakeGame()

        async def choose(_):
            return MoveChoice(action=Action.WEST, reason="Invalid move.")

        with self.assertRaisesRegex(ValueError, "illegal action"):
            await play_game(game.call, choose, lookahead_turns=0, objective="Win")
        self.assertEqual(len(game.calls), 2)

    async def test_model_failure_never_mutates(self):
        game = FakeGame()

        async def choose(_):
            raise RuntimeError("model unavailable")

        with self.assertRaisesRegex(RuntimeError, "model unavailable"):
            await play_game(game.call, choose, lookahead_turns=0, objective="Win")
        self.assertEqual(len(game.calls), 2)

    async def test_ambiguous_action_is_not_retried(self):
        game = FakeGame()
        game.failure = TimeoutError()

        async def choose(_):
            return MoveChoice(action=Action.NORTH, reason="Explore.")

        with self.assertRaisesRegex(RuntimeError, "No automatic retry"):
            await play_game(game.call, choose, lookahead_turns=0, objective="Win")
        self.assertEqual([name for name, _ in game.calls].count("apply_action"), 1)

    async def test_wrong_receipt_stops(self):
        game = FakeGame()
        game.bad_receipt = True

        async def choose(_):
            return MoveChoice(action=Action.NORTH, reason="Explore.")

        with self.assertRaisesRegex(RuntimeError, "outcome unconfirmed"):
            await play_game(game.call, choose, lookahead_turns=0, objective="Win")
        self.assertEqual(len(game.calls), 3)

    async def test_turn_limit(self):
        game = FakeGame()

        async def choose(_):
            return MoveChoice(action=Action.NORTH, reason="Explore.")

        result = await play_game(game.call, choose, lookahead_turns=0, objective="Win", max_turns=1)
        self.assertEqual(result.version, 1)
        self.assertEqual(result.status, GameStatus.ONGOING)

    async def test_terminal_state_never_calls_model_or_action(self):
        game = FakeGame()
        game.state = observation(2, terminal=True)

        async def choose(_):
            self.fail("Model called for terminal state")

        result = await play_game(game.call, choose, lookahead_turns=0, objective="Win")
        self.assertEqual(result.status, GameStatus.WIN)
        self.assertEqual(len(game.calls), 1)


class LookaheadTests(unittest.IsolatedAsyncioTestCase):
    def assessment(self, game, version=None):
        return RolloutAssessment(
            game_id=game.state.game_id,
            observed_version=game.state.version if version is None else version,
            horizon_turns=5, samples_per_action=64, seed=0,
            candidates=[
                RolloutCandidate(
                    action=action, deaths=16 if action == Action.EAST else 0,
                    wins=0, mean_food_collected=1, mean_score_delta=9,
                    samples_with_ghost_capture=16 if action == Action.NORTH else 0,
                    samples_with_surviving_capture=16 if action == Action.NORTH else 0,
                    mean_ghosts_eaten=0.25 if action == Action.NORTH else 0,
                )
                for action in game.state.player.legal_actions
            ],
        ).model_dump(mode="json")

    async def test_default_passes_versioned_rollout_evidence_to_llm(self):
        game = FakeGame()

        async def call(name, args):
            if name == "evaluate_actions":
                game.calls.append((name, args))
                self.assertEqual(args, {
                    "expected_game_id": "fixture", "expected_version": 0,
                    "horizon_turns": 5, "samples_per_action": 64,
                })
                return self.assessment(game)
            return await game.call(name, args)

        async def choose(evidence):
            self.assertEqual(evidence["rollout"]["horizon_turns"], 5)
            east = next(c for c in evidence["candidates"] if c["action"] == "East")
            self.assertEqual(east["rollout_death_probability"], 0.25)
            self.assertEqual(east["rollout_deaths"], 16)
            north = next(c for c in evidence["candidates"] if c["action"] == "North")
            self.assertEqual(north["rollout_capture_probability"], 0.25)
            self.assertEqual(north["rollout_surviving_capture_probability"], 0.25)
            self.assertEqual(north["rollout_mean_ghosts_eaten"], 0.25)
            return MoveChoice(action=Action.NORTH, reason="Lower simulated risk.")

        final = await play_game(call, choose, objective="Win", max_turns=1)
        self.assertEqual(final.version, 1)
        self.assertEqual([name for name, _ in game.calls],
                         ["get_game_state", "get_board_map", "evaluate_actions", "apply_action"])

    async def test_stale_rollout_fails_before_model_or_mutation(self):
        game = FakeGame()

        async def call(name, args):
            if name == "evaluate_actions":
                return self.assessment(game, version=1)
            return await game.call(name, args)

        choose = AsyncMock()
        with self.assertRaisesRegex(ValueError, "does not match"):
            await play_game(call, choose, objective="Win", max_turns=1)
        choose.assert_not_awaited()
        self.assertEqual(game.state.version, 0)


class UncappedGameplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_runs_past_old_limit_until_win(self):
        target = 30
        board = BoardMap(layout_id="long-fixture", width=target + 2, height=3, wall_positions=())
        version = 0

        def current():
            return observation().model_copy(update={
                "version": version,
                "player": PlayerObservation(
                    position=(1 + version, 1),
                    direction=Action.EAST,
                    legal_actions=(Action.EAST,) if version < target else (),
                ),
                "items": BoardItems(
                    food_positions=tuple((x, 1) for x in range(version + 2, target + 2)),
                    capsule_positions=(),
                ),
                "status": GameStatus.WIN if version == target else GameStatus.ONGOING,
            })

        async def call(name, args):
            nonlocal version
            if name == "get_game_state":
                return current().model_dump(mode="json")
            if name == "get_board_map":
                return board.model_dump(mode="json")
            self.assertEqual(name, "apply_action")
            self.assertEqual(args["expected_version"], version)
            old_version = version
            version += 1
            return ActionReceipt(
                command_id=args["command_id"],
                game_id="fixture",
                previous_version=old_version,
                new_version=version,
                action=Action.EAST,
                observation=current(),
            ).model_dump(mode="json")

        async def choose(evidence):
            self.assertEqual(evidence["allowed_actions"], ["East"])
            return MoveChoice(action=Action.EAST, reason="Collect food.")

        with patch("builtins.print"):
            final = await play_game(call, choose, lookahead_turns=0, objective="Win")
        self.assertEqual(final.version, 30)
        self.assertEqual(final.status, GameStatus.WIN)
        self.assertEqual(final.items.food_remaining, 0)

    async def test_default_stops_on_loss_without_another_model_call(self):
        game = FakeGame()
        original_call = game.call
        model_calls = 0

        async def call(name, args):
            result = await original_call(name, args)
            if name == "apply_action":
                result["observation"]["status"] = "loss"
            return result

        async def choose(_):
            nonlocal model_calls
            model_calls += 1
            return MoveChoice(action=Action.NORTH, reason="Explore.")

        final = await play_game(call, choose, lookahead_turns=0, objective="Win")
        self.assertEqual(final.status, GameStatus.LOSS)
        self.assertEqual(model_calls, 1)


class AgentCliTests(unittest.TestCase):
    def test_default_has_no_turn_cap_or_mission_deadline(self):
        with patch("sys.argv", ["llm_agent", "--model", "qwen3:4b"]), patch(
            "gamefoundry.llm_agent.run", new_callable=AsyncMock
        ) as run:
            main()
        run.assert_awaited_once_with(
            "qwen3:4b", "Win the game by collecting food while surviving.", None, None, 5, 64
        )


class GuardrailTests(unittest.IsolatedAsyncioTestCase):
    def test_repeated_cell_excluded_when_stalled_and_safe_alternative_exists(self):
        obs = observation().model_copy(update={
            "items": BoardItems(food_positions=((3, 1),), capsule_positions=()),
        })
        evidence = build_evidence(
            obs, BOARD, "Win", [], Counter({(1, 1): 3, (2, 1): 3}), 2
        )
        self.assertEqual(evidence["allowed_actions"], ["North"])
        by_action = {c["action"]: c for c in evidence["candidates"]}
        self.assertEqual(by_action["East"]["next_position"], (2, 1))
        self.assertEqual(by_action["East"]["visits_since_food"], 3)
        self.assertFalse(by_action["East"]["collects_food_now"])

    def test_necessary_backtrack_is_not_banned(self):
        obs = observation().model_copy(update={
            "player": PlayerObservation(
                position=(1, 1), direction=Action.WEST, legal_actions=(Action.EAST,)
            ),
        })
        evidence = build_evidence(
            obs, BOARD, "Win", [], Counter({(1, 1): 2, (2, 1): 5}), 4
        )
        self.assertEqual(evidence["allowed_actions"], ["East"])

    async def test_risky_choice_is_blocked_before_mutation(self):
        game = FakeGame()
        game.state = game.state.model_copy(update={
            "ghosts": (GhostObservation(
                position=(2, 1), start_position=(2, 1),
                direction=Action.WEST, scared_timer=0,
            ),),
            "items": BoardItems(food_positions=((3, 1),), capsule_positions=()),
        })

        async def choose(evidence):
            self.assertNotIn("East", evidence["allowed_actions"])
            self.assertFalse(evidence["observation"]["ghosts"][0]["is_scared"])
            return MoveChoice(action=Action.EAST, reason="Risky move.")

        with self.assertRaisesRegex(ValueError, "guardrail-blocked"):
            await play_game(game.call, choose, lookahead_turns=0, objective="Win")
        self.assertEqual([name for name, _ in game.calls], ["get_game_state", "get_board_map"])

    def test_does_not_remove_every_action_when_all_have_risk(self):
        obs = observation()
        with patch("gamefoundry.llm_agent.assess_risk") as risk:
            from types import SimpleNamespace
            risk.return_value.candidates = [
                SimpleNamespace(action=action, death_probability=0.5)
                for action in obs.player.legal_actions
            ]
            evidence = build_evidence(obs, BOARD, "Win", [], Counter({(1, 1): 9}), 5)
        self.assertEqual(evidence["allowed_actions"], ["East", "North", "Stop"])


class MissionPriorityTests(unittest.IsolatedAsyncioTestCase):
    def ghost_observation(self, timer=20, immediate=False):
        return observation().model_copy(update={
            "ghosts": (GhostObservation(
                position=(2, 1) if immediate else (3, 1),
                start_position=(4, 4), direction=Action.WEST, scared_timer=timer,
            ),),
            "items": BoardItems(food_positions=((1, 2), (2, 3)), capsule_positions=()),
        })

    def rollout(self, obs, *, risky=False, distant=False):
        return RolloutAssessment(
            game_id=obs.game_id, observed_version=obs.version, horizon_turns=5,
            samples_per_action=64, seed=0, candidates=[
                RolloutCandidate(action=action, deaths=10 if risky and action != Action.NORTH else 0,
                                 wins=0, mean_food_collected=3 if action == Action.NORTH else 0,
                                 mean_score_delta=200 if action == Action.EAST else 20,
                                 samples_with_ghost_capture=0 if distant or action != Action.EAST else 32,
                                 samples_with_surviving_capture=0 if distant or action != Action.EAST else (22 if risky else 32),
                                 mean_ghosts_eaten=0 if distant or action != Action.EAST else 0.5)
                for action in obs.player.legal_actions
            ],
        )

    def test_food_progress_remains_available_after_capsule(self):
        obs = self.ghost_observation()
        evidence = build_evidence(obs, BOARD, "Win", [], rollout=self.rollout(obs))
        self.assertIn("North", evidence["allowed_actions"])
        self.assertIn("East", evidence["allowed_actions"])
        self.assertNotIn("strategy_mode", evidence)
        east = next(c for c in evidence["candidates"] if c["action"] == "East")
        self.assertEqual(east["scared_ghost_target"]["distance_after_move"], 1)
        self.assertEqual(east["rollout_capture_probability"], 0.5)
        self.assertEqual(east["rollout_surviving_capture_probability"], 0.5)

    def test_winning_move_exposed_without_chase_override(self):
        obs = self.ghost_observation().model_copy(update={
            "items": BoardItems(food_positions=((1, 2),), capsule_positions=()),
        })
        evidence = build_evidence(obs, BOARD, "Win", [])
        self.assertIn("North", evidence["allowed_actions"])
        north = next(c for c in evidence["candidates"] if c["action"] == "North")
        self.assertTrue(north["wins_now"])

    def test_expiring_timer_removes_distant_capture_evidence(self):
        evidence = build_evidence(self.ghost_observation(timer=1), BOARD, "Win", [])
        self.assertTrue(all("scared_ghost_target" not in c for c in evidence["candidates"]))

    def test_immediate_capture_does_not_hide_food_move(self):
        evidence = build_evidence(self.ghost_observation(immediate=True), BOARD, "Win", [])
        self.assertIn("East", evidence["allowed_actions"])
        self.assertIn("North", evidence["allowed_actions"])
        east = next(c for c in evidence["candidates"] if c["action"] == "East")
        self.assertTrue(east["scared_ghost_target"]["capture_now"])

    def test_stall_filter_does_not_force_riskier_unvisited_chase(self):
        obs = self.ghost_observation()
        evidence = build_evidence(
            obs, BOARD, "Win", [], Counter({(1, 2): 5}), 5,
            rollout=self.rollout(obs, risky=True),
        )
        self.assertIn("North", evidence["allowed_actions"])
        east = next(c for c in evidence["candidates"] if c["action"] == "East")
        self.assertGreater(east["rollout_death_probability"], 0)

    def test_active_ghost_blocks_immediately_risky_chase(self):
        obs = self.ghost_observation().model_copy(update={
            "ghosts": self.ghost_observation().ghosts + (GhostObservation(
                position=(2, 1), start_position=(4, 4),
                direction=Action.WEST, scared_timer=0,
            ),),
        })
        evidence = build_evidence(obs, BOARD, "Win", [])
        self.assertNotIn("East", evidence["allowed_actions"])

    async def test_model_can_choose_food_over_unsupported_distant_chase(self):
        game = FakeGame()
        game.state = self.ghost_observation().model_copy(update={
            "ghosts": (GhostObservation(
                position=(20, 1), start_position=(20, 1),
                direction=Action.WEST, scared_timer=39,
            ),),
        })
        board = BoardMap(layout_id="large-fixture", width=25, height=5, wall_positions=())

        async def call(name, args):
            if name == "get_board_map":
                return board.model_dump(mode="json")
            if name == "evaluate_actions":
                return self.rollout(game.state, distant=True).model_dump(mode="json")
            return await game.call(name, args)

        async def choose(evidence):
            self.assertIn("North", evidence["allowed_actions"])
            east = next(c for c in evidence["candidates"] if c["action"] == "East")
            self.assertGreater(east["scared_ghost_target"]["distance_after_move"], 5)
            self.assertEqual(east["rollout_surviving_capture_probability"], 0)
            return MoveChoice(action=Action.NORTH, reason="Collect food instead of a distant chase.")

        final = await play_game(call, choose, objective="Win", max_turns=1)
        self.assertEqual(final.version, 1)
        self.assertEqual(game.calls[-1][1]["action"], "North")


class OllamaTests(unittest.TestCase):
    @patch("gamefoundry.llm_agent.build_opener")
    def test_structured_local_request(self, build_opener):
        build_opener.return_value.open.return_value = io.BytesIO(
            json.dumps({
                "done": True,
                "message": {"content": '{"action":"North","reason":"Explore"}'},
            }).encode()
        )
        choice = _ollama_choice("local-model", {"candidates": [{"action": "North"}]})
        request = build_opener.return_value.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        self.assertEqual(payload["format"]["properties"]["action"]["enum"], ["North"])
        self.assertFalse(payload["stream"])
        self.assertEqual(choice.action, Action.NORTH)

    @patch("gamefoundry.llm_agent.build_opener")
    def test_qwen_schema_uses_allowed_actions_and_disables_thinking(self, build_opener):
        build_opener.return_value.open.return_value = io.BytesIO(
            json.dumps({
                "done": True,
                "message": {"content": '{"action":"North","reason":"Explore"}'},
            }).encode()
        )
        _ollama_choice("qwen3:4b", {
            "candidates": [{"action": "North"}, {"action": "East"}],
            "allowed_actions": ["North"],
        })
        payload = json.loads(build_opener.return_value.open.call_args.args[0].data)
        self.assertEqual(payload["format"]["properties"]["action"]["enum"], ["North"])
        self.assertIs(payload["think"], False)
        prompt = payload["messages"][0]["content"]
        self.assertIn("Do not replace the objective", prompt)
        self.assertIn("does not", prompt)
        self.assertNotIn("Follow strategy_mode", prompt)

    @patch("gamefoundry.llm_agent.build_opener")
    def test_invalid_model_output_rejected(self, build_opener):
        build_opener.return_value.open.return_value = io.BytesIO(
            json.dumps({"done": True, "message": {"content": '{"action":"Teleport"}'}}).encode()
        )
        with self.assertRaises(ValueError):
            _ollama_choice("local-model", {"candidates": [{"action": "North"}]})

    @patch("gamefoundry.llm_agent.build_opener")
    def test_incomplete_response_rejected(self, build_opener):
        build_opener.return_value.open.return_value = io.BytesIO(
            json.dumps({"done": False, "message": {"content": ""}}).encode()
        )
        with self.assertRaisesRegex(ValueError, "did not complete"):
            _ollama_choice("local-model", {"candidates": [{"action": "North"}]})


if __name__ == "__main__":
    unittest.main()
