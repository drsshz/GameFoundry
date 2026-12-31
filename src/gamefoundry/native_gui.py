"""Adapter for the user's existing Berkeley CS188 graphics display."""
from collections.abc import Callable
from copy import deepcopy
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


def run_native_gui(initial_state: Any, frames: DisplayFrames, serve: Callable[[], None]) -> None:
    """Initialize Tk on the main thread and run blocking MCP in a daemon thread."""
    if current_thread() is not main_thread():
        raise RuntimeError("The native GUI must run on the main thread.")

    # These are the existing local engine's modules, not redistributed assets.
    import graphicsUtils
    from graphicsDisplay import PacmanGraphics

    display = PacmanGraphics(frameTime=0.0)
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
        # A regular main-thread update loop avoids nesting the Tk mainloop
        # inside the MCP event loop; frameTime=0 avoids animation callbacks.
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
