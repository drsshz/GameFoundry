import unittest
from pydantic import ValidationError
from gamefoundry.contracts import BoardMap


class BoardMapTests(unittest.TestCase):
    def test_is_deeply_immutable_and_hashable(self) -> None:
        board = BoardMap(
            layout_id="fixture", width=3, height=3,
            wall_positions=((1, 2),),
        )
        self.assertIsInstance(board.wall_positions, tuple)
        self.assertIsInstance(board.wall_positions[0], tuple)
        self.assertIsInstance(hash(board), int)
        with self.assertRaises(ValidationError):
            setattr(board, "wall_positions", ())
        self.assertFalse(hasattr(board.wall_positions, "append"))

    def test_json_roundtrip_preserves_array_contract(self) -> None:
        board = BoardMap.model_validate({
            "layout_id": "fixture", "width": 3, "height": 3,
            "wall_positions": [[1, 2]],
        })
        self.assertEqual(board.wall_positions, ((1, 2),))
        self.assertEqual(board.model_dump(mode="json")["wall_positions"], [[1, 2]])
        self.assertEqual(BoardMap.model_validate_json(board.model_dump_json()), board)


if __name__ == "__main__":
    unittest.main()
