"""Adapter for the user's existing Berkeley CS188 graphics display."""
from collections.abc import Callable
from copy import deepcopy
from math import ceil, isfinite
from queue import Empty, SimpleQueue
from threading import Event, Thread, current_thread, main_thread
from time import sleep
from typing import Any


class DisplayFrames:
    """Only committed turn batches enter the queue; preserve submove order."""

    def __init__(self) -> None:
        self._queue: SimpleQueue[tuple[Any, ...]] = SimpleQueue()

    @staticmethod
    def capture(state_data: Any) -> Any:
        # Engine successors may share mutable internals with earlier frames.
        return deepcopy(state_data)

    def publish(self, frames: list[Any]) -> None:
        if frames:
            self._queue.put(tuple(frames))

    def render_next(self, display: Any) -> bool:
        try:
            frames = self._queue.get_nowait()
        except Empty:
            return False
        for frame in frames:
            display.update(frame)
        return True


def interpolated_positions(
    start: tuple[float, float],
    end: tuple[float, float],
    duration: float,
    fps: int = 30,
) -> tuple[tuple[float, float], ...]:
    """Display-only interpolation; never invent intermediate engine states."""
    distance = abs(end[0] - start[0]) + abs(end[1] - start[1])
    # Snap stationary moves and teleports instead of drawing through walls.
    if duration <= 0 or distance == 0 or distance > 1.001:
        return (end,)
    steps = max(1, ceil(duration * fps))
    return tuple(
        (
            start[0] + (end[0] - start[0]) * i / steps,
            start[1] + (end[1] - start[1]) * i / steps,
        )
        for i in range(1, steps + 1)
    )


def make_animated_display(
    display_type: type,
    wait: Callable[[float], None],
    *,
    zoom: float,
    frame_time: float,
) -> Any:
    """Reuse the bundled renderer, increasing only player animation samples."""
    class AnimatedDisplay(display_type):
        def animatePacman(self, pacman, previous, image):
            positions = interpolated_positions(
                self.getPosition(previous), self.getPosition(pacman), frame_time
            )
            direction = self.getDirection(pacman)
            for position in positions:
                self.movePacman(position, direction, image)
                if len(positions) > 1:
                    wait(frame_time / len(positions))

    return AnimatedDisplay(zoom=zoom, frameTime=frame_time)


def run_native_gui(
    initial_state: Any,
    frames: DisplayFrames,
    serve: Callable[[], None],
    *,
    zoom: float = 1.0,
    frame_time: float = 0.4,
) -> None:
    """Initialize Tk on the main thread and run blocking MCP in a daemon thread."""
    if current_thread() is not main_thread():
        raise RuntimeError("The native GUI must run on the main thread.")
    if not isfinite(zoom) or not 0.25 <= zoom <= 4:
        raise ValueError("GUI zoom must be between 0.25 and 4.")
    if not isfinite(frame_time) or not 0 <= frame_time <= 2:
        raise ValueError("GUI frame time must be between 0 and 2 seconds.")

    # These are the existing local engine's modules, not redistributed assets.
    import graphicsUtils
    from graphicsDisplay import PacmanGraphics

    display = make_animated_display(
        PacmanGraphics, graphicsUtils.sleep, zoom=zoom, frame_time=frame_time
    )
    display.initialize(frames.capture(initial_state))
    root = graphicsUtils._root_window
    closed = Event()
    root.protocol("WM_DELETE_WINDOW", closed.set)
    errors: SimpleQueue[BaseException] = SimpleQueue()

    def serve_in_background() -> None:
        try:
            serve()
        except BaseException as exc:
            errors.put(exc)

    worker = Thread(target=serve_in_background, name="mcp-server", daemon=True)
    worker.start()
    try:
        # Tk's animation waits and event processing stay on this main thread;
        # the MCP worker can continue serving independently.
        while worker.is_alive() and not closed.is_set():
            root.update()
            frames.render_next(display)
            sleep(0.01)
        if not closed.is_set():
            while frames.render_next(display):
                pass
            if not errors.empty():
                raise RuntimeError("MCP server stopped unexpectedly.") from errors.get_nowait()
    finally:
        display.finish()
        # The local SDK's blocking run() has no exposed shutdown handle here.
        # Exiting this process also terminates its daemon server thread.
