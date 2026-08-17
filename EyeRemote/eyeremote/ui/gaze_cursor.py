"""
GazeCursor — transparent always-on-top overlay with a dwell progress ring.

The inner dot shows gaze position. The arc ring around it fills clockwise
as the dwell timer counts down, giving the user real-time click feedback.
"""

import tkinter as tk

_SIZE     = 54       # canvas size in px
_DOT_R    = 12       # inner dot radius
_RING_PAD = 0        # no gap between dot edge and ring
_RING_W   = 5        # ring stroke width
_CX       = _SIZE // 2

_BG           = "#010101"   # transparent key colour
_DOT_COLOR    = "#FF0000"   # red dot
_DOT_OUTLINE  = "#FF0000"
_DOT_DRAG     = "#FF9800"   # orange dot during drag
_RING_COLOR   = "#4FC3F7"   # blue progress arc
_RING_DONE    = "#00E676"   # green flash on fire

# Arc bounding box: dot edge → ring centre (no gap)
_ARC_PAD = _DOT_R + _RING_PAD + _RING_W // 2
_ARC_X0  = _CX - _ARC_PAD - _RING_W // 2
_ARC_Y0  = _CX - _ARC_PAD - _RING_W // 2
_ARC_X1  = _CX + _ARC_PAD + _RING_W // 2
_ARC_Y1  = _CX + _ARC_PAD + _RING_W // 2


class GazeCursor:
    def __init__(self, master: tk.Tk):
        self._win = tk.Toplevel(master)
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.attributes("-transparentcolor", _BG)
        self._win.configure(bg=_BG)
        self._win.resizable(False, False)

        self._canvas = tk.Canvas(
            self._win,
            width=_SIZE, height=_SIZE,
            bg=_BG, highlightthickness=0,
        )
        self._canvas.pack()

        # Inner dot
        self._canvas.create_oval(
            _CX - _DOT_R, _CX - _DOT_R,
            _CX + _DOT_R, _CX + _DOT_R,
            fill=_DOT_COLOR, outline=_DOT_OUTLINE, width=1,
            tags="dot",
        )

        self._visible = False
        self._win.withdraw()

    # ── Public API ─────────────────────────────────────────────────────────

    def show(self) -> None:
        self._win.deiconify()
        self._visible = True

    def hide(self) -> None:
        self._win.withdraw()
        self._visible = False
        self._clear_ring()

    def move_to(self, x: int, y: int) -> None:
        self._win.geometry(f"+{x - _CX}+{y - _CX}")

    def set_drag(self, active: bool) -> None:
        color = _DOT_DRAG if active else _DOT_COLOR
        self._canvas.itemconfig("dot", fill=color)

    def set_progress(self, progress: float) -> None:
        self._canvas.delete("ring")
        if progress <= 0.01:
            return
        extent = -360.0 * min(progress, 1.0)
        color  = _RING_DONE if progress >= 1.0 else _RING_COLOR
        self._canvas.create_arc(
            _ARC_X0, _ARC_Y0, _ARC_X1, _ARC_Y1,
            start=90, extent=extent,
            style=tk.ARC, outline=color, width=_RING_W,
            tags="ring",
        )

    @property
    def visible(self) -> bool:
        return self._visible

    # ── Internal ───────────────────────────────────────────────────────────

    def _clear_ring(self) -> None:
        self._canvas.delete("ring")
