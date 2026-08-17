"""
ActionExecutor — subscribes to gesture events on the EventBus
and executes the corresponding OS-level actions (pyautogui).

This is the only place that calls pyautogui click/scroll/rightClick.
It is completely decoupled from the pipeline stages; adding a new
gesture only requires emitting the right event and registering a
handler here.
"""

from typing import Optional

import pyautogui

from eyeremote.pipeline.event_bus import EventBus

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0


class ActionExecutor:
    """
    Subscribes to gesture events and performs OS actions.
    All handlers run in the pipeline thread (threadsafe=False is correct
    because pyautogui is thread-safe on Windows).
    """

    def __init__(self, bus: EventBus, audio_enabled: bool = True):
        self._bus = bus
        self.audio_enabled = audio_enabled
        self.blocked = False
        self.active_tool: str = "default"  # mirrors toolbar selection
        self._drag_anchored: bool = False  # True while mouse button is held for drag
        self._last_gaze: Optional[tuple] = None
        self._register()

    def _register(self) -> None:
        b = self._bus
        b.on("dwell_triggered",  self._on_dwell)
        b.on("edge_scroll_up",   self._on_scroll_up)
        b.on("edge_scroll_down", self._on_scroll_down)
        b.on("gaze_smoothed",    self._on_gaze_smoothed)

    def unregister(self) -> None:
        b = self._bus
        b.off("dwell_triggered",  self._on_dwell)
        b.off("edge_scroll_up",   self._on_scroll_up)
        b.off("edge_scroll_down", self._on_scroll_down)
        b.off("gaze_smoothed",    self._on_gaze_smoothed)

    # ── Handlers ───────────────────────────────────────────────────────────

    def _on_dwell(self, x: int, y: int) -> None:
        if self.blocked:
            return
        tool = self.active_tool
        if tool == "right_click":
            self._bus.emit("hide_cursor")
            pyautogui.rightClick(x, y)
            self._bus.emit("auto_tool", tool="default")
        elif tool == "drag_drop":
            if not self._drag_anchored:
                self._bus.emit("hide_cursor")
                pyautogui.moveTo(x, y)
                pyautogui.mouseDown()
                self._drag_anchored = True
                self._bus.emit("drag_state", active=True)
                self._beep()
                return
            else:
                self._bus.emit("hide_cursor")
                pyautogui.moveTo(x, y)
                pyautogui.mouseUp()
                self._drag_anchored = False
                self._bus.emit("drag_state", active=False)
        elif tool == "double_click":
            self._double_click(x, y)
        else:  # default
            self._single_click(x, y)
        self._beep()

    def _on_scroll_up(self) -> None:
        if self.blocked: return
        x, y = self._last_gaze if self._last_gaze else (0, 0)
        pyautogui.scroll(10, x=x, y=y)
        self._beep(kind="scroll")

    def _on_scroll_down(self) -> None:
        if self.blocked: return
        x, y = self._last_gaze if self._last_gaze else (0, 0)
        pyautogui.scroll(-10, x=x, y=y)
        self._beep(kind="scroll")


    def _single_click(self, x: int, y: int) -> None:
        self._bus.emit("hide_cursor")
        pyautogui.click(x, y)

    def _double_click(self, x: int, y: int) -> None:
        self._bus.emit("hide_cursor")
        pyautogui.click(x, y, clicks=2, interval=0.2)

    def _on_gaze_smoothed(self, x: int, y: int) -> None:
        self._last_gaze = (x, y)
        if self._drag_anchored and not self.blocked:
            pyautogui.moveTo(x, y)

    # ── Audio ──────────────────────────────────────────────────────────────

    def _beep(self, kind: str = "click") -> None:
        from eyeremote import notification
        notification.beep(self.audio_enabled, kind=kind)
