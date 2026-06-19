"""
Screen 10 — Floating Mode Toolbar.
Gaze-friendly: all buttons use DwellButton.
Always-on-top, draggable, snaps to screen edges.
"""

import json
import tkinter as tk
from typing import Callable, Optional

import pyautogui

from eyeremote import config, notification
from eyeremote.database import get_toolbox
from eyeremote.gaze_controller import controller
from eyeremote.ui.widgets import DwellButton


_TOOL_META = {
    "default":     ("🖱",  "Default"),
    "right_click": ("👆",  "R-Click"),
    "left_click":  ("🖱",  "L-Click"),
    "scroll":      ("↕",   "Scroll"),
    "drag_drop":   ("✋",  "Drag & Drop"),
    "keyboard":    ("⌨",   "Keyboard"),
}


class FloatingToolbar(tk.Toplevel):
    def __init__(self, master, on_restore: Optional[Callable] = None,
                 on_keyboard: Optional[Callable] = None, **kwargs):
        super().__init__(master, **kwargs)
        self._on_restore = on_restore
        self._on_keyboard = on_keyboard
        self._drag_x = 0
        self._drag_y = 0
        self._arrow_pad = None
        self._scroll_dir = False
        self._current_tool: str = "default"
        self._tool_btns: dict[str, DwellButton] = {}   # key → button widget

        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=config.BG2)

        self._build()
        self._position_default()
        self._subscribe_events()
        # Mirror whatever tool the controller currently has selected
        self._current_tool = controller.active_tool
        self._refresh_highlight()

    # ── Tool order from DB ─────────────────────────────────────────────────

    def _tool_order(self) -> list[str]:
        uid = getattr(self.master, "current_user_id", None)
        if uid:
            try:
                tb = get_toolbox(uid)
                raw = tb["toolbar_order"] if tb else None
                order = json.loads(raw) if raw else []
                if order:
                    return order
            except Exception:
                pass
        return ["default", "right_click", "left_click", "scroll", "drag_drop", "keyboard"]

    # ── Build ──────────────────────────────────────────────────────────────

    def _build(self):
        # ── Drag handle ────────────────────────────────────────────────────
        handle = tk.Frame(self, bg=config.BG, pady=6, padx=8)
        handle.pack(fill="x")
        tk.Label(handle, text="⠿", bg=config.BG, fg=config.FG2,
                 font=("Segoe UI", 14), cursor="fleur").pack(side="left")
        tk.Label(handle, text="EyeRemote", bg=config.BG, fg=config.ACCENT,
                 font=("Segoe UI", config._s(10), "bold")).pack(side="left", padx=6)
        for widget in (handle, *handle.winfo_children()):
            widget.bind("<Button-1>",        self._drag_start)
            widget.bind("<B1-Motion>",       self._drag_move)
            widget.bind("<ButtonRelease-1>", self._snap)

        tk.Frame(self, bg=config.ACCENT, height=2).pack(fill="x")

        # ── Tool buttons ───────────────────────────────────────────────────
        btn_frame = tk.Frame(self, bg=config.BG2, pady=6)
        btn_frame.pack(fill="x")

        for key in self._tool_order():
            icon, name = _TOOL_META.get(key, ("?", key))
            label = f"  {icon}  {name}  "
            btn = DwellButton(btn_frame, text=label,
                              padx=14, pady=10,
                              command=lambda k=key: self._select_tool(k),
                              bg=config.BTN_BG, fg=config.FG,
                              font=("Segoe UI", config._s(10)),
                              grow=False)
            btn.pack(fill="x", padx=8, pady=3)
            self._tool_btns[key] = btn

        tk.Frame(self, bg=config.BTN_BG, height=1).pack(fill="x")

        # ── Restore ────────────────────────────────────────────────────────
        DwellButton(self, text="  ↑  Restore  ",
                    padx=14, pady=10, command=self._restore,
                    bg=config.BG, fg=config.ACCENT,
                    font=("Segoe UI", config._s(10), "bold"),
                    grow=False).pack(fill="x", padx=8, pady=8)

    # ── Dragging ───────────────────────────────────────────────────────────

    def _drag_start(self, event):
        self._drag_x = event.x_root - self.winfo_x()
        self._drag_y = event.y_root - self.winfo_y()

    def _drag_move(self, event):
        self.geometry(f"+{event.x_root - self._drag_x}+{event.y_root - self._drag_y}")

    def _snap(self, _=None):
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x, y = self.winfo_x(), self.winfo_y()
        w, h = self.winfo_width(), self.winfo_height()
        snap = 60
        if x < snap:             x = 0
        elif x + w > sw - snap:  x = sw - w
        if y < snap:              y = 0
        elif y + h > sh - snap:  y = sh - h
        self.geometry(f"+{x}+{y}")

    def _position_default(self):
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        w = self.winfo_reqwidth()
        self.geometry(f"+{sw - w - 16}+{80}")

    # ── Tool selection & highlight ─────────────────────────────────────────

    def _select_tool(self, key: str):
        """Select a tool, update visual highlight, and wire to controller behaviour."""
        if self._current_tool == key:
            # Clicking active tool again — for scroll, toggle arrow pad
            if key == "scroll":
                self._scroll_toggle()
            return

        self._current_tool = key
        self._refresh_highlight()

        if key == "keyboard":
            # Open keyboard panel in main window
            if self._on_keyboard:
                self._on_keyboard()
            return

        # Wire mode + action executor to selected tool
        controller.set_tool(key)

        # For scroll in arrows mode open the pad immediately on select
        if key == "scroll":
            uid = getattr(self.master, "current_user_id", None)
            scroll_mode = "edge"
            if uid:
                try:
                    tb = get_toolbox(uid)
                    scroll_mode = (tb["tool_scroll"] if tb else "edge") or "edge"
                except Exception:
                    pass
            if scroll_mode == "arrows":
                self._open_arrow_pad()

    def _refresh_highlight(self):
        """Update button colours to reflect the current tool."""
        for key, btn in self._tool_btns.items():
            if key == self._current_tool:
                btn.configure(bg=config.ACCENT, fg="#0D1B2A")
            else:
                btn.configure(bg=config.BTN_BG, fg=config.FG)

    # ── Actions ────────────────────────────────────────────────────────────

    def _scroll_toggle(self):
        uid = getattr(self.master, "current_user_id", None)
        scroll_mode = "edge"
        if uid:
            try:
                tb = get_toolbox(uid)
                scroll_mode = (tb["tool_scroll"] if tb else "edge") or "edge"
            except Exception:
                pass

        if scroll_mode == "arrows":
            self._open_arrow_pad()
        else:
            self._scroll_dir = not self._scroll_dir
            pyautogui.scroll(3 if self._scroll_dir else -3)

    def _open_arrow_pad(self):
        if self._arrow_pad and self._arrow_pad.winfo_exists():
            self._arrow_pad.destroy()
            self._arrow_pad = None
            return

        pad = tk.Toplevel(self, bg=config.BG2)
        pad.overrideredirect(True)
        pad.attributes("-topmost", True)
        self._arrow_pad = pad

        # Position to the left of the toolbar
        self.update_idletasks()
        pad_w, pad_h = 220, 240
        tx = self.winfo_x()
        ty = self.winfo_y()
        pad.geometry(f"{pad_w}x{pad_h}+{tx - pad_w - 10}+{ty}")

        tk.Label(pad, text="↕  Scroll", bg=config.BG2, fg=config.ACCENT,
                 font=("Segoe UI", config._s(11), "bold")).pack(pady=(10, 6))
        tk.Frame(pad, bg=config.BTN_BG, height=1).pack(fill="x", padx=10)

        # Arrow grid
        grid = tk.Frame(pad, bg=config.BG2)
        grid.pack(expand=True, pady=8)

        def _abtn(parent, text, cmd, row, col):
            DwellButton(parent, text=text, padx=16, pady=12, command=cmd,
                        bg=config.BTN_BG, fg=config.FG,
                        font=("Segoe UI", config._s(16), "bold"),
                        grow=False).grid(row=row, column=col, padx=4, pady=4)

        _abtn(grid, "↑", lambda: pyautogui.scroll(3),      0, 1)
        _abtn(grid, "←", lambda: pyautogui.press("left"),  1, 0)
        _abtn(grid, "→", lambda: pyautogui.press("right"), 1, 2)
        _abtn(grid, "↓", lambda: pyautogui.scroll(-3),     2, 1)

        # centre placeholder
        tk.Frame(grid, bg=config.BG2, width=52, height=52).grid(row=1, column=1)

        tk.Frame(pad, bg=config.BTN_BG, height=1).pack(fill="x", padx=10)
        DwellButton(pad, text="  ✕  Close  ", padx=12, pady=8,
                    command=lambda: pad.destroy(),
                    bg=config.BG, fg=config.FG2,
                    font=config.FONT_SMALL,
                    grow=False).pack(pady=8)

    @staticmethod
    def _drag_drop():
        notification.toast("Drag & Drop: dwell on source, move, dwell on target.", "info")

    @staticmethod
    def _open_kb():
        notification.toast("Open the Keyboard panel in the main window.", "info")

    def _restore(self):
        self._unsubscribe_events()
        if self._arrow_pad and self._arrow_pad.winfo_exists():
            self._arrow_pad.destroy()
        if self._on_restore:
            self._on_restore()
        self.destroy()

    # ── Event subscriptions ────────────────────────────────────────────────

    def _subscribe_events(self):
        bus = controller.bus
        bus.on("face_detected",    self._on_face_detected, threadsafe=True)
        bus.on("face_lost",        self._on_face_lost_ev,  threadsafe=True)
        bus.on("pipeline_started", self._on_started,       threadsafe=True)
        bus.on("pipeline_stopped", self._on_stopped,       threadsafe=True)

    def _unsubscribe_events(self):
        bus = controller.bus
        bus.off("face_detected",    self._on_face_detected)
        bus.off("face_lost",        self._on_face_lost_ev)
        bus.off("pipeline_started", self._on_started)
        bus.off("pipeline_stopped", self._on_stopped)

    def _alive(self) -> bool:
        try:
            return self.winfo_exists()
        except Exception:
            return False

    def _on_face_detected(self) -> None:  pass
    def _on_face_lost_ev(self)  -> None:  pass
    def _on_started(self)       -> None:  pass
    def _on_stopped(self)       -> None:  pass
