import json
import unittest
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from gamefoundry.spectator import Snapshot, make_server, read_tool, refresh_snapshot
from test_llm_agent import BOARD, observation


class FakeReader:
    def __init__(self):
        self.calls = []
        self.state = observation()
        self.fail = False

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        if self.fail:
            return SimpleNamespace(is_error=True, structured_content=None)
        if name == "get_game_state":
            content = self.state.model_dump(mode="json")
        elif name == "get_board_map":
            content = BOARD.model_dump(mode="json")
        else:
            raise AssertionError("Unexpected mutation")
        return SimpleNamespace(is_error=False, structured_content=content)


class SpectatorReadTests(unittest.IsolatedAsyncioTestCase):
    async def test_updates_version_with_one_topology_read(self):
        reader, snapshot = FakeReader(), Snapshot()
        board, game_id = await refresh_snapshot(reader, snapshot, None, None)
        reader.state = observation(1)
        await refresh_snapshot(reader, snapshot, board, game_id)
        self.assertEqual([name for name, _ in reader.calls],
                         ["get_game_state", "get_board_map", "get_game_state"])
        data = json.loads(snapshot.json_bytes())
        self.assertTrue(data["connected"])
        self.assertEqual(data["observation"]["version"], 1)
        self.assertEqual(data["board"]["layout_id"], BOARD.layout_id)

    async def test_new_game_fetches_board_again(self):
        reader, snapshot = FakeReader(), Snapshot()
        board, game_id = await refresh_snapshot(reader, snapshot, None, None)
        reader.state = observation().model_copy(update={"game_id": "new-game"})
        _, new_id = await refresh_snapshot(reader, snapshot, board, game_id)
        self.assertEqual(new_id, "new-game")
        self.assertEqual([name for name, _ in reader.calls].count("get_board_map"), 2)

    async def test_rejects_mutation_and_failed_read(self):
        reader = FakeReader()
        with self.assertRaises(ValueError):
            await read_tool(reader, "apply_action")
        self.assertEqual(reader.calls, [])
        reader.fail = True
        with self.assertRaises(RuntimeError):
            await read_tool(reader, "get_game_state")

    def test_disconnect_preserves_last_state(self):
        snapshot = Snapshot()
        snapshot.publish(BOARD, observation(1))
        snapshot.disconnect()
        data = json.loads(snapshot.json_bytes())
        self.assertFalse(data["connected"])
        self.assertEqual(data["observation"]["version"], 1)


class SpectatorHttpTests(unittest.TestCase):
    def test_http_serves_page_and_state_but_not_actions(self):
        snapshot = Snapshot()
        snapshot.publish(BOARD, observation(1))
        server = make_server(snapshot, 0)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/", timeout=2) as response:
                self.assertIn(b"GameFoundry Live", response.read())
            with urlopen(base + "/state", timeout=2) as response:
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(json.load(response)["observation"]["version"], 1)
            with self.assertRaises(HTTPError) as err:
                urlopen(Request(base + "/apply_action", data=b"{}"), timeout=2)
            self.assertEqual(err.exception.code, 501)
            with self.assertRaises(HTTPError) as err:
                urlopen(base + "/apply_action", timeout=2)
            self.assertEqual(err.exception.code, 404)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
