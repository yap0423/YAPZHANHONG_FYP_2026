"""
GazeCursor — a transparent always-on-top overlay that draws a gaze cursor.

Usage:
    cursor = GazeCursor(root)
    cursor.show()
    cursor.move_to(x, y)   # move cursor to screen position
    cursor.hide()
"""

import tkinter as tk


_SIZE   = 40   # total diameter
_RING   = 3    # ring line width
_DOT    = 13   # solid inner circle diameter
_COLOR  = "#00FFFF"   # cyan
_BG     = "#010101"   # near-black used as transparent key


class GazeCursor:
    def __init__(self, master: tk.Tk):
        self._win = tk.Toplevel(master)
        self._win.overrideredirect(True)          # no title bar / border
        self._win.attributes("-topmost", True)    # always on top
        self._win.attributes("-transparentcolor", _BG)
        self._win.configure(bg=_BG)
        self._win.resizable(False, False)

        half = _SIZE // 2
        self._canvas = tk.Canvas(
            self._win,
            width=_SIZE, height=_SIZE,
            bg=_BG, highlightthickness=0,
        )
        self._canvas.pack()

        # Outer ring
        self._canvas.create_oval(
            _RING, _RING,
            _SIZE - _RING, _SIZE - _RING,
            outline=_COLOR, width=_RING, fill="",
        )

        # Solid inner circle
        d = _DOT // 2
        self._canvas.create_oval(
            half - d, half - d,
            half + d, half + d,
            fill=_COLOR, outline="",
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

    def move_to(self, x: int, y: int) -> None:
        half = _SIZE // 2
        self._win.geometry(f"+{x - half}+{y - half}")

    @property
    def visible(self) -> bool:
        return self._visible
