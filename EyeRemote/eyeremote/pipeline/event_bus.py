"""
Thread-safe EventBus — the central nervous system of EyeRemote.

Usage:
    bus = EventBus()

    # Subscribe (background thread → direct call)
    bus.on("gaze_smoothed", my_handler)

    # Subscribe (background thread → tkinter-safe via root.after)
    bus.on("face_lost", ui_handler, threadsafe=True)

    # Emit from any thread
    bus.emit("gaze_smoothed", x=120, y=340)

    # Unsubscribe
    bus.off("gaze_smoothed", my_handler)

Event catalogue
---------------
face_detected           — face visible in frame (no kwargs)
face_lost               — face disappeared        (no kwargs)
blink_raw               — blink state change      (is_blink: bool)
gaze_smoothed           — smoothed cursor coords  (x: int, y: int)
fps_update              — current FPS             (fps: float)
dwell_triggered         — dwell click fired       (x: int, y: int)
blink_single            — single blink → L-click  (no kwargs)
blink_double            — double blink → R-click  (no kwargs)
blink_long              — long blink  → R-click   (duration: float)
edge_scroll_up          — gaze at top edge        (no kwargs)
edge_scroll_down        — gaze at bottom edge     (no kwargs)
auto_tool               — tool auto-selected         (no kwargs)
blink_hold_progress     — hold progress hint text    (text: str)
left_blink_state        — left eye blink state       (is_blinking: bool)
right_blink_state       — right eye blink state      (is_blinking: bool)
pipeline_started        — runner thread started      (no kwargs)
pipeline_stopped        — runner thread stopped      (no kwargs)
head_pose               — head orientation        (yaw: float, pitch: float, roll: float) degrees
head_distance           — head-to-camera distance (cm: float) centimetres
lighting                — frame brightness        (brightness: float, 0-255)
"""

import threading
from collections import defaultdict
from typing import Any, Callable, Optional


class EventBus:
    def __init__(self):
        self._lock = threading.Lock()
        # {event_name: [(callback, threadsafe_bool), ...]}
        self._handlers: dict[str, list] = defaultdict(list)
        self._tk_root: Optional[Any] = None  # tkinter root for threadsafe dispatch

    def set_tk_root(self, root) -> None:
        """Call once after the Tk root is created so threadsafe handlers work."""
        self._tk_root = root

    # ── Subscribe / Unsubscribe ────────────────────────────────────────────

    def on(self, event: str, callback: Callable, threadsafe: bool = False) -> None:
        """
        Register *callback* to be called when *event* is emitted.

        threadsafe=True  — dispatch via root.after(0, ...) so the callback
                           runs on the tkinter main thread. Requires set_tk_root().
        threadsafe=False — callback is invoked directly in the emitting thread
                           (fine for ActionExecutor, audio, etc.)
        """
        with self._lock:
            entry = (callback, threadsafe)
            if entry not in self._handlers[event]:
                self._handlers[event].append(entry)

    def off(self, event: str, callback: Callable) -> None:
        """Unregister a previously registered callback."""
        with self._lock:
            self._handlers[event] = [
                (cb, ts) for cb, ts in self._handlers[event] if cb is not callback
            ]

    def clear(self, event: Optional[str] = None) -> None:
        """Remove all handlers for *event*, or all handlers if event is None."""
        with self._lock:
            if event:
                self._handlers[event].clear()
            else:
                self._handlers.clear()

    # ── Emit ───────────────────────────────────────────────────────────────

    def emit(self, event: str, **kwargs) -> None:
        """
        Fire *event* with keyword arguments.
        Direct handlers are called synchronously in this thread.
        Threadsafe handlers are scheduled on the tkinter main thread.
        """
        with self._lock:
            handlers = list(self._handlers.get(event, []))

        for callback, threadsafe in handlers:
            try:
                if threadsafe and self._tk_root is not None:
                    # Capture kwargs in closure
                    _cb, _kw = callback, dict(kwargs)
                    self._tk_root.after(0, lambda c=_cb, k=_kw: c(**k))
                else:
                    callback(**kwargs)
            except Exception as exc:
                print(f"[EventBus] Error in handler for '{event}': {exc}")
