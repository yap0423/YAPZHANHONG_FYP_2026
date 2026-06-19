"""
Loading screen shown after login while heavy resources initialize in background.
Displays a spinning arc, then transitions to MainScreen when ready.
"""

import math
import threading
import tkinter as tk

from eyeremote import config


class LoadingScreen(tk.Frame):
    def __init__(self, master, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)

        self._angle   = 0
        self._anim_id = None
        self._done    = False

        self._build_ui()
        self._start_init()

    def _build_ui(self):
        # Centre everything vertically
        tk.Frame(self, bg=config.BG).pack(expand=True, fill="both")

        mid = tk.Frame(self, bg=config.BG)
        mid.pack()

        # Spinner canvas
        size = 80
        self._canvas = tk.Canvas(mid, width=size, height=size,
                                 bg=config.BG, highlightthickness=0)
        self._canvas.pack(pady=(0, 20))
        self._arc = self._canvas.create_arc(
            8, 8, size - 8, size - 8,
            start=90, extent=270,
            outline=config.ACCENT, width=5, style="arc",
        )

        self._lbl = tk.Label(mid, text="Loading…",
                             bg=config.BG, fg=config.FG2,
                             font=config.FONT_BODY)
        self._lbl.pack()

        tk.Frame(self, bg=config.BG).pack(expand=True, fill="both")

        self._animate()

    # ── Spinner animation ──────────────────────────────────────────────────

    def _animate(self):
        if self._done:
            return
        self._angle = (self._angle - 8) % 360
        self._canvas.itemconfig(self._arc, start=self._angle)
        self._anim_id = self.after(30, self._animate)

    # ── Background init ────────────────────────────────────────────────────

    def _start_init(self):
        def _worker():
            try:
                # Import keyboard module — triggers _build_predictor (heavy)
                import eyeremote.ui.panels.keyboard  # noqa: F401
            except Exception:
                pass
            # Back to main thread to finish
            self.after(0, self._on_ready)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_ready(self):
        self._done = True
        if self._anim_id:
            self.after_cancel(self._anim_id)
        self.master.navigate("_main_ready")
