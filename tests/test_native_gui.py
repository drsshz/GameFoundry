import sys
import unittest
from threading import current_thread, main_thread
from types import SimpleNamespace
from unittest.mock import patch

from gamefoundry.native_gui import DisplayFrames, run_native_gui


class DisplayFrameTests(unittest.TestCase):
    def test_committed_frames_are_copied_and_rendered_in_order(self):
        frames = DisplayFrames()
        state = {"agent": 0, "position": [1, 2]}
        first = frames.capture(state)
        state["agent"] = 1
        state["position"][0] = 3
        second = frames.capture(state)
        self.assertFalse(frames.render_next(SimpleNamespace(update=lambda _: None)))
        frames.publish([first, second])
        rendered = []
        self.assertTrue(frames.render_next(SimpleNamespace(update=rendered.append)))
        self.assertEqual(rendered, [
            {"agent": 0, "position": [1, 2]},
            {"agent": 1, "position": [3, 2]},
        ])
        self.assertFalse(frames.render_next(SimpleNamespace(update=rendered.append)))

    def test_tk_calls_stay_on_main_thread(self):
        frames = DisplayFrames()
        rendered = []
        server_threads = []

        def check_gui_thread():
            self.assertIs(current_thread(), main_thread())

        class FakeDisplay:
            def __init__(self, **kwargs):
                check_gui_thread()

            def initialize(self, state):
                check_gui_thread()
                rendered.append(state)

            def update(self, state):
                check_gui_thread()
                rendered.append(state)

            def finish(self):
                check_gui_thread()

        root = SimpleNamespace(
            protocol=lambda *_: check_gui_thread(),
            update=check_gui_thread,
        )

        def serve():
            server_threads.append(current_thread())
            frames.publish(["player", "ghost"])

        with patch.dict(sys.modules, {
            "graphicsUtils": SimpleNamespace(_root_window=root),
            "graphicsDisplay": SimpleNamespace(PacmanGraphics=FakeDisplay),
        }):
            run_native_gui("initial", frames, serve)

        self.assertEqual(rendered, ["initial", "player", "ghost"])
        self.assertIsNot(server_threads[0], main_thread())


if __name__ == "__main__":
    unittest.main()
