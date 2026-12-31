import sys
import unittest
from threading import current_thread, main_thread
from types import SimpleNamespace
from unittest.mock import patch

from gamefoundry.native_gui import (
    DisplayFrames, interpolated_positions, make_animated_display, run_native_gui,
)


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
            "graphicsUtils": SimpleNamespace(_root_window=root, sleep=lambda _: check_gui_thread()),
            "graphicsDisplay": SimpleNamespace(PacmanGraphics=FakeDisplay),
        }):
            run_native_gui("initial", frames, serve)

        self.assertEqual(rendered, ["initial", "player", "ghost"])
        self.assertIsNot(server_threads[0], main_thread())


class AnimationTests(unittest.TestCase):
    def test_adjacent_move_has_twelve_samples_and_exact_destination(self):
        points = interpolated_positions((1, 2), (2, 2), 0.4)
        self.assertEqual(len(points), 12)
        self.assertEqual(points[-1], (2, 2))
        self.assertTrue(all(y == 2 for _, y in points))
        self.assertTrue(all(a[0] < b[0] for a, b in zip(points, points[1:])))

    def test_instant_stationary_and_teleport_do_not_interpolate(self):
        self.assertEqual(interpolated_positions((1, 2), (2, 2), 0), ((2, 2),))
        self.assertEqual(interpolated_positions((1, 2), (1, 2), 0.4), ((1, 2),))
        self.assertEqual(interpolated_positions((1, 2), (8, 2), 0.4), ((8, 2),))

    def test_existing_render_methods_receive_zoom_and_ordered_samples(self):
        calls, waits = [], []

        class FakeDisplay:
            def __init__(self, *, zoom, frameTime):
                self.zoom, self.frameTime = zoom, frameTime

            def getPosition(self, agent):
                return agent.position

            def getDirection(self, agent):
                return agent.direction

            def movePacman(self, position, direction, image):
                calls.append((position, direction, image))

        display = make_animated_display(FakeDisplay, waits.append, zoom=1.5, frame_time=0.4)
        previous = SimpleNamespace(position=(1, 2), direction="East")
        current = SimpleNamespace(position=(2, 2), direction="East")
        display.animatePacman(current, previous, "existing-image")
        self.assertEqual(display.zoom, 1.5)
        self.assertEqual(display.frameTime, 0.4)
        self.assertEqual(len(calls), 12)
        self.assertEqual(calls[-1], ((2, 2), "East", "existing-image"))
        self.assertAlmostEqual(sum(waits), 0.4)
        # Interpolation cannot mutate either engine state.
        self.assertEqual(previous.position, (1, 2))
        self.assertEqual(current.position, (2, 2))


if __name__ == "__main__":
    unittest.main()
