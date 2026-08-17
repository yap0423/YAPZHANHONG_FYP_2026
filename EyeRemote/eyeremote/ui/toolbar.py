"""
Screen 10 — Floating Mode Toolbar.
Gaze-friendly: all buttons use DwellButton.
Always-on-top, draggable, snaps to screen edges.
"""

import json
import tkinter as tk
from pathlib import Path
from typing import Callable, Optional

import pyautogui
from PIL import Image, ImageTk

from eyeremote import config, notification
from eyeremote.database import get_toolbox
from eyeremote.gaze_controller import controller
from eyeremote.ui.widgets import DwellButton


_ASSETS = Path(__file__).parent.parent.parent / "assets"

_TOOL_META = {
    "default":      ("👆",  "Left Click",   _ASSETS / "left_click.png"),
    "right_click":  ("☰",   "R-Click",      _ASSETS / "right_click.png"),
    "double_click": ("⧉",   "Dbl-Click",    None),
    "drag_drop":    ("✋",  "Drag & Drop",  _ASSETS / "drag_drop.png"),
    "keyboard":     ("⌨",   "Keyboard",     None),
}

_icon_cache: dict = {}

def _load_icon(path, size: int, tint: str | None = None) -> "ImageTk.PhotoImage | None":
    if path is None or not path.exists():
        return None
    key = (str(path), size, tint)
    if key in _icon_cache:
        return _icon_cache[key]
    img = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
    if tint:
        r = int(tint[1:3], 16)
        g = int(tint[3:5], 16)
        b = int(tint[5:7], 16)
        # Recolor every opaque pixel to the tint color (flat silhouette)
        # Use the source pixel's darkness as the new alpha so outlines stay sharp
        data = img.load()
        for y in range(img.height):
            for x in range(img.width):
                pr, pg, pb, pa = data[x, y]
                if pa > 0:
                    brightness = (pr + pg + pb) / 3
                    # Dark pixels → fully opaque tint; light pixels → transparent
                    new_a = int(pa * (1.0 - brightness / 255))
                    data[x, y] = (r, g, b, new_a)
    photo = ImageTk.PhotoImage(img)
    _icon_cache[key] = photo
    return photo



class FloatingToolbar(tk.Toplevel):
    def __init__(self, master, on_restore: Optional[Callable] = None,
                 on_keyboard: Optional[Callable] = None, **kwargs):
        super().__init__(master, **kwargs)
        self._on_restore = on_restore
        self._on_keyboard = on_keyboard
        self._drag_x = 0
        self._drag_y = 0
        self._scroll_dir = False
        self._current_tool: str = "default"
        self._tool_btns: dict[str, DwellButton] = {}   # key → button widget
        self._float_kb = None
        self._kb_active = False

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
        return ["default", "right_click", "double_click", "drag_drop", "keyboard"]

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

        icon_frame = tk.Frame(btn_frame, bg=config.BG2)
        icon_frame.pack(padx=8, pady=4)

        _SQ = config._s(80)  # square size in px

        _ICON_SZ = config._s(40)  # icon image size within the square button

        col = 0
        for key in self._tool_order():
            meta = _TOOL_META.get(key, ("?", key, None))
            icon, name, img_path = meta if len(meta) == 3 else (meta[0], meta[1], None)
            photo = _load_icon(img_path, _ICON_SZ, tint=config.FG)
            cell = tk.Frame(icon_frame, bg=config.BTN_BG,
                            width=_SQ, height=_SQ)
            cell.grid(row=col // 2, column=col % 2, padx=4, pady=4)
            cell.pack_propagate(False)

            btn = DwellButton(cell, text=icon,
                              padx=0, pady=0,
                              command=lambda k=key: self._select_tool(k),
                              bg=config.BTN_BG, fg=config.FG,
                              font=("Segoe UI", config._s(24)),
                              grow=False,
                              image=photo)
            btn.pack(fill="both", expand=True)
            self._tool_btns[key] = btn
            col += 1

        tk.Frame(self, bg=config.BTN_BG, height=1).pack(fill="x")

        # ── Blink hold hint ────────────────────────────────────────────────
        self._hold_hint_var = tk.StringVar(value="")
        tk.Label(self, textvariable=self._hold_hint_var,
                 bg=config.BG2, fg=config.ACCENT,
                 font=("Segoe UI", config._s(9))).pack(fill="x", padx=6, pady=(4, 0))

        # ── Lock + Restore (square row) ─────────────────────────────────────
        self._lock_active = False
        bottom_frame = tk.Frame(self, bg=config.BG2)
        bottom_frame.pack(padx=8, pady=(4, 8))

        self._lock_cell = tk.Frame(bottom_frame, bg=config.BTN_BG,
                                   width=_SQ, height=_SQ)
        self._lock_cell.grid(row=0, column=0, padx=4, pady=4)
        self._lock_cell.pack_propagate(False)
        self._lock_btn = DwellButton(self._lock_cell, text="🔓",
                                     padx=0, pady=0,
                                     command=self._toggle_lock,
                                     bg=config.BTN_BG, fg=config.FG,
                                     font=("Segoe UI", config._s(24)),
                                     grow=False)
        self._lock_btn.pack(fill="both", expand=True)

        restore_cell = tk.Frame(bottom_frame, bg=config.BG,
                                width=_SQ, height=_SQ)
        restore_cell.grid(row=0, column=1, padx=4, pady=4)
        restore_cell.pack_propagate(False)
        self._restore_btn = DwellButton(restore_cell, text="↑",
                                        padx=0, pady=0,
                                        command=self._restore,
                                        bg=config.BG, fg=config.ACCENT,
                                        font=("Segoe UI", config._s(24), "bold"),
                                        grow=False)
        self._restore_btn.pack(fill="both", expand=True)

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
        if key == "keyboard":
            if self._float_kb is None:
                from eyeremote.ui.system_keyboard import SystemKeyboard
                self._float_kb = SystemKeyboard(self.master)
            if self._float_kb._visible:
                # Toggle off — return to left click
                self._float_kb.hide()
                self._kb_active = False
                self._current_tool = "default"
                self._set_tools_enabled(True)
                controller.set_input_blocked(False)
                controller.set_dwell_blocked(False)
                controller.bus.emit("cursor_lift")
            else:
                self._kb_active = True
                self._current_tool = "keyboard"
                self._ask_keyboard_position()
                controller.set_input_blocked(True)
                controller.set_dwell_blocked(True)
                
                self._set_tools_enabled(False)
            self._refresh_highlight()
            return

        # Close keyboard when switching to another tool
        if self._kb_active and self._float_kb and self._float_kb._visible:
            self._float_kb.hide()
            self._kb_active = False
            self._set_tools_enabled(True)
            controller.set_input_blocked(False)
            controller.set_dwell_blocked(False)
            controller.bus.emit("cursor_lift")

        if self._current_tool == key:
            if key == "scroll":
                self._scroll_toggle()
            return

        self._current_tool = key
        self._refresh_highlight()

        # Wire mode + action executor to selected tool
        controller.set_tool(key)


    def _ask_keyboard_position(self):
        """Fullscreen overlay: track gaze position, dwell top/bottom half to place keyboard."""
        import time as _time

        sw, sh = pyautogui.size()   # physical pixels — matches pyautogui.position()
        tk_sw = self.winfo_screenwidth()
        tk_sh = self.winfo_screenheight()
        dwell_s = getattr(
            __import__("eyeremote.gaze_controller", fromlist=["controller"]).controller,
            "dwell_time", 0.8)

        overlay = tk.Toplevel(self.master)
        overlay.overrideredirect(True)
        overlay.attributes("-topmost", True)
        overlay.attributes("-alpha", 0.80)
        overlay.geometry(f"{tk_sw}x{tk_sh}+0+0")
        overlay.configure(bg="#000000")

        # ── Two label zones (top / bottom) ────────────────────────────────────
        bar_refs = {}
        for pos, text, rely in [
            ("top",    "▲  Place keyboard at TOP",    0.22),
            ("bottom", "▼  Place keyboard at BOTTOM", 0.72),
        ]:
            card = tk.Frame(overlay, bg=config.BG2)
            card.place(relx=0.5, rely=rely, anchor="center", relwidth=0.46, relheight=0.28)
            tk.Label(card, text=text, bg=config.BG2, fg=config.ACCENT,
                     font=("Segoe UI", 20, "bold")).place(relx=0.5, rely=0.42, anchor="center")
            tk.Label(card, text="Hold gaze here", bg=config.BG2, fg=config.FG2,
                     font=("Segoe UI", 11)).place(relx=0.5, rely=0.70, anchor="center")
            # progress bar track
            tk.Frame(card, bg=config.BTN_BG, height=6).place(
                relx=0.05, rely=0.88, relwidth=0.90, height=6)
            bar = tk.Frame(card, bg=config.ACCENT, height=6)
            bar.place(relx=0.05, rely=0.88, relwidth=0.0, height=6)
            bar_refs[pos] = bar

        tk.Label(overlay,
                 text="Move away to cancel",
                 bg="#000000", fg=config.FG2,
                 font=("Segoe UI", 11)).place(relx=0.5, rely=0.96, anchor="center")

        # ── Gaze-event dwell tracking ─────────────────────────────────────────
        state = {"zone": None, "start": None}

        def _pick(pos):
            controller.bus.off("gaze_smoothed", _on_gaze)
            try:
                overlay.destroy()
            except Exception:
                pass
            self._float_kb.show(pos)
            controller.bus.emit("cursor_lift")

        def _on_gaze(x: int, y: int):
            if not overlay.winfo_exists():
                controller.bus.off("gaze_smoothed", _on_gaze)
                return
            new_zone = "top" if y < sh // 2 else "bottom"
            if new_zone != state["zone"]:
                state["zone"]  = new_zone
                state["start"] = _time.perf_counter()
                overlay.after(0, lambda: [
                    b.place(relx=0.05, rely=0.88, relwidth=0.0, height=6)
                    for b in bar_refs.values()
                ])
                return
            elapsed = _time.perf_counter() - state["start"]
            pct = min(elapsed / dwell_s, 1.0)
            overlay.after(0, lambda p=pct, z=new_zone: (
                bar_refs[z].place(relx=0.05, rely=0.88,
                                   relwidth=0.90 * p, height=6),
                _pick(z) if p >= 1.0 else None,
            ))

        controller.bus.on("gaze_smoothed", _on_gaze, threadsafe=True)
        overlay.bind("<Button-1>", lambda e: (
            controller.bus.off("gaze_smoothed", _on_gaze),
            overlay.destroy(),
            self._cancel_keyboard(),
        ))

    def _cancel_keyboard(self):
        self._kb_active = False
        self._current_tool = "default"
        self._set_tools_enabled(True)
        controller.set_input_blocked(False)
        controller.set_dwell_blocked(False)
        controller.bus.emit("cursor_lift")
        self._refresh_highlight()

    def _set_tools_enabled(self, enabled: bool):
        """Enable or disable all tool buttons except keyboard."""
        state = "normal" if enabled else "disabled"
        for key, btn in self._tool_btns.items():
            if key != "keyboard":
                btn.configure(state=state)

    def _refresh_highlight(self):
        """Highlight active tool; keyboard button independently toggled."""
        _ICON_SZ = config._s(40)
        for key, btn in self._tool_btns.items():
            active = (key == self._current_tool)
            bg = config.ACCENT if active else config.BTN_BG
            fg = "#0D1B2A"     if active else config.FG
            meta = _TOOL_META.get(key, ("?", key, None))
            img_path = meta[2] if len(meta) == 3 else None
            tint = "#0D1B2A" if active else config.FG
            photo = _load_icon(img_path, _ICON_SZ, tint=tint)
            btn._image = photo
            btn.configure(bg=bg, fg=fg)
            # also update the parent cell frame colour
            try:
                btn.master.configure(bg=bg)
            except Exception:
                pass

    # ── Actions ────────────────────────────────────────────────────────────

    def _toggle_lock(self):
        self._lock_active = not self._lock_active
        controller.lock_active = self._lock_active
        controller.set_input_blocked(self._lock_active)
        state = "disabled" if self._lock_active else "normal"
        for btn in self._tool_btns.values():
            btn.configure(state=state)
        self._restore_btn.configure(state=state)
        if self._lock_active:
            bg, fg, label = "#f44336", "#ffffff", "🔒"
        else:
            bg, fg, label = config.BTN_BG, config.FG, "🔓"
        self._lock_btn.configure(bg=bg, fg=fg)
        self._lock_cell.configure(bg=bg)
        self._lock_btn._text = label
        self._lock_btn._draw()

    def _scroll_toggle(self):
        self._scroll_dir = not self._scroll_dir
        pyautogui.scroll(3 if self._scroll_dir else -3)

    @staticmethod
    def _drag_drop():
        notification.toast("Drag & Drop: dwell on source, move, dwell on target.", "info")

    @staticmethod
    def _open_kb():
        notification.toast("Open the Keyboard panel in the main window.", "info")

    def _restore(self):
        if self._lock_active:
            controller.lock_active = False
            controller.set_input_blocked(False)
        self._unsubscribe_events()
        if self._float_kb:
            self._float_kb.hide()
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
        bus.on("auto_tool",          self._on_auto_tool,       threadsafe=True)
        bus.on("blink_hold_progress", self._on_blink_hold_progress, threadsafe=True)

    def _unsubscribe_events(self):
        bus = controller.bus
        bus.off("face_detected",    self._on_face_detected)
        bus.off("face_lost",        self._on_face_lost_ev)
        bus.off("pipeline_started", self._on_started)
        bus.off("pipeline_stopped", self._on_stopped)
        bus.off("auto_tool",        self._on_auto_tool)
        bus.off("blink_hold_progress", self._on_blink_hold_progress)

    def _alive(self) -> bool:
        try:
            return self.winfo_exists()
        except Exception:
            return False

    def _on_auto_tool(self, tool: str) -> None:
        if not self._alive(): return
        self._current_tool = tool

    def _on_blink_hold_progress(self, text: str) -> None:
        if not self._alive(): return
        self._hold_hint_var.set(text)

    def _on_face_detected(self) -> None:  pass
    def _on_face_lost_ev(self)  -> None:  pass
    def _on_started(self)       -> None:  pass
    def _on_stopped(self)       -> None:  pass
