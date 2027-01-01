import unittest
from pydantic import ValidationError
from gamefoundry.contracts import (
    Action, ActionReceipt, BoardItems, GameObservation, GameRules,
    GameStatus, GhostObservation, PlayerObservation,
)


def make_observation() -> GameObservation:
    return GameObservation(
        game_id="fixture", version=1,
        player=PlayerObservation(
            position=(1, 1), direction=Action.EAST,
            legal_actions=(Action.EAST, Action.STOP),
        ),
        ghosts=(GhostObservation(
            position=(2, 2), start_position=(3, 3),
            direction=Action.NORTH, scared_timer=0,
        ),),
        items=BoardItems(food_positions=((3, 1),), capsule_positions=()),
        rules=GameRules(ghost_policy="RandomGhost", scared_time_duration=40, collision_tolerance=0.7),
        score=0, status=GameStatus.ONGOING,
    )


class GameObservationTests(unittest.TestCase):
    def test_nested_snapshot_is_immutable(self) -> None:
        observation = make_observation()
        self.assertIsInstance(hash(observation), int)
        with self.assertRaises(ValidationError):
            setattr(observation.ghosts[0], "scared_timer", 5)
        self.assertIsInstance(observation.player.legal_actions, tuple)
        self.assertIsInstance(observation.items.food_positions, tuple)

    def test_derived_count_and_status_are_not_duplicate_wire_fields(self) -> None:
        observation = make_observation()
        self.assertEqual(observation.items.food_remaining, 1)
        self.assertFalse(observation.done)
        data = observation.model_dump(mode="json")
        self.assertNotIn("done", data)
        self.assertNotIn("food_remaining", data["items"])
        self.assertEqual(data["status"], "ongoing")

    def test_status_flags_are_consistent(self) -> None:
        self.assertEqual(GameStatus.from_flags(won=True, lost=False), GameStatus.WIN)
        self.assertEqual(GameStatus.from_flags(won=False, lost=True), GameStatus.LOSS)
        with self.assertRaises(ValueError):
            GameStatus.from_flags(won=True, lost=True)
        self.assertTrue(make_observation().model_copy(update={"status": GameStatus.WIN}).done)

    def test_nested_receipt_roundtrips(self) -> None:
        observation = make_observation()
        receipt = ActionReceipt(
            command_id="fixture-command", game_id=observation.game_id,
            previous_version=0, new_version=1,
            action=Action.EAST, observation=observation,
        )
        self.assertEqual(
            ActionReceipt.model_validate_json(receipt.model_dump_json()), receipt
        )


if __name__ == "__main__":
    unittest.main()
