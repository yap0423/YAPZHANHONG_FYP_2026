"""
Screen 6 — Tool Box Panel.
Fully gaze-friendly: all controls use DwellButton (no checkboxes, radios, or sliders).
"""

import json
import tkinter as tk
from pathlib import Path

from PIL import Image, ImageTk

from eyeremote import config, notification
from eyeremote.database import get_toolbox, update_toolbox
from eyeremote.gaze_controller import controller
from eyeremote.ui.widgets import DwellButton, AccentButton, GhostButton

_ASSETS = Path(__file__).parent.parent.parent.parent / "assets"
_TOOL_IMAGES = {
    "default":     _ASSETS / "left_click.png",
    "right_click": _ASSETS / "right_click.png",
    "drag_drop":   _ASSETS / "drag_drop.png",
}
_icon_cache: dict = {}

def _load_icon(key: str, size: int) -> "ImageTk.PhotoImage | None":
    path = _TOOL_IMAGES.get(key)
    if path is None or not path.exists():
        return None
    cache_key = (key, size)
    if cache_key in _icon_cache:
        return _icon_cache[cache_key]
    r = int(config.FG[1:3], 16)
    g = int(config.FG[3:5], 16)
    b = int(config.FG[5:7], 16)
    img = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
    data = img.load()
    for y in range(img.height):
        for x in range(img.width):
            pr, pg, pb, pa = data[x, y]
            if pa > 0:
                brightness = (pr + pg + pb) / 3
                new_a = int(pa * (1.0 - brightness / 255))
                data[x, y] = (r, g, b, new_a)
    photo = ImageTk.PhotoImage(img)
    _icon_cache[cache_key] = photo
    return photo

_TOOL_DEFS = [
    {
        "key": "default",
        "icon": "👆",
        "name": "Left Click",
        "desc": "Move cursor via gaze and left-click. "
                "Core function — always active, cannot be removed.",
        "locked": True,
    },
    {
        "key": "right_click",
        "icon": "☰",
        "name": "Right Click",
        "desc": "Perform a right-click using gaze. Useful for context menus.",
        "locked": False,
    },
    {
        "key": "double_click",
        "icon": "⧉",
        "name": "Double Click",
        "desc": "Double-click using gaze. Use for opening files and folders.",
        "locked": False,
    },
    {
        "key": "drag_drop",
        "icon": "✋",
        "name": "Drag & Drop",
        "desc": "Hold gaze to grab an item, move to destination, then release.",
        "locked": False,
    },
    {
        "key": "keyboard",
        "icon": "⌨",
        "name": "Keyboard",
        "desc": "Open the on-screen gaze keyboard for hands-free text input.",
        "locked": False,
    },
]

_DEFAULT_ORDER = [t["key"] for t in _TOOL_DEFS]
_TOOL_MAP = {t["key"]: t for t in _TOOL_DEFS}


class ToolBoxPanel(tk.Frame):
    def __init__(self, master, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._uid = self._get_root_uid()
        s = get_toolbox(self._uid) if self._uid else None
        self._settings = s

        try:
            raw = s["toolbar_order"] if s else None
            loaded = json.loads(raw) if raw else list(_DEFAULT_ORDER)
        except Exception:
            loaded = list(_DEFAULT_ORDER)
        self._toolbar_order = loaded

        self._tool_vars: dict[str, dict] = {}   # key → {toggle_var, trigger_var, ...}
        self._seg_registry: list = []            # [(var, [(btn, val)], refresh_fn)]
        self._build_ui()

    def _get_root_uid(self):
        w = self.master
        while w and not hasattr(w, "current_user_id"):
            w = getattr(w, "master", None)
        return w.current_user_id if w else None

    # ── Build ──────────────────────────────────────────────────────────────

    def _build_ui(self):
        tk.Label(self, text="Tool Box", bg=config.BG, fg=config.ACCENT,
                 font=config.FONT_HEADER).pack(anchor="w", padx=16, pady=(10, 4))

        canvas = tk.Canvas(self, bg=config.BG, highlightthickness=0)
        sb = tk.Scrollbar(self, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True)
        inner = tk.Frame(canvas, bg=config.BG)
        wid = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(wid, width=e.width))
        self._scroll_canvas = canvas
        self._subscribe_scroll()

        s = self._settings

        # ── Universal Settings ─────────────────────────────────────────────
        self._sec(inner, "UNIVERSAL SETTINGS")
        univ = self._card(inner)

        # Dwell Threshold stepper
        self._dwell_var = tk.DoubleVar(value=self._load(s, "dwell_threshold", 0.8))
        self._field(univ, "Dwell Threshold",
                    "How long gaze must hold on a target before triggering.")
        self._stepper(univ, self._dwell_var, 0.3, 2.0, 0.1, " s")

        self._divider(univ)

        # Edge Scroll Zone
        self._field(univ, "Edge Scroll Zone",
                    "Top/bottom % of screen that triggers edge scroll.")
        self._scroll_zone_var = tk.IntVar(value=self._load(s, "tool_scroll_zone", 10))
        self._tool_vars.setdefault("scroll", {})["zone_var"] = self._scroll_zone_var
        self._stepper(univ, self._scroll_zone_var, 1, 10, 1, "%", is_int=True)

        self._divider(univ)

        # Edge Scroll Speed
        self._field(univ, "Edge Scroll Speed", "")
        _speed_map = {"Slow": 500, "Normal": 200, "Fast": 50}
        saved_ms = self._load(s, "tool_scroll_speed", 200)
        saved_label = min(_speed_map, key=lambda k: abs(_speed_map[k] - saved_ms))
        self._scroll_speed_var = tk.StringVar(value=saved_label)
        self._tool_vars["scroll"]["speed_var"] = self._scroll_speed_var
        self._tool_vars["scroll"]["speed_map"] = _speed_map
        self._seg_row(univ, [("Slow", "Slow"), ("Normal", "Normal"), ("Fast", "Fast")], self._scroll_speed_var)


        # ── Toolbar Order ──────────────────────────────────────────────────
        self._sec(inner, "TOOLBAR ORDER")
        order_card = self._card(inner)
        tk.Label(order_card,
                 text="Enabled tools shown here in order.  Use ← → to reorder.",
                 bg=config.BG2, fg=config.FG2, font=config.FONT_SMALL).pack(anchor="w", pady=(0, 10))
        self._order_frame = tk.Frame(order_card, bg=config.BG2)
        self._order_frame.pack(fill="x")
        self._refresh_order_chips()

        # ── Tool Cards ─────────────────────────────────────────────────────
        self._sec(inner, "TOOLS")
        for tdef in _TOOL_DEFS:
            self._build_tool_card(inner, tdef, s)

        # ── Blink Gestures ─────────────────────────────────────────────────
        self._sec(inner, "BLINK GESTURES")
        blink_card = self._card(inner)
        tk.Label(blink_card,
                 text="Eye-blink system shortcuts.",
                 bg=config.BG2, fg=config.FG2, font=config.FONT_SMALL).pack(anchor="w", pady=(0, 8))

        self._field(blink_card, "👁👁 Triple Blink  —  Hide / Show Toolbar",
                    "Blink three times quickly to hide or show the floating toolbar.")
        self._divider(blink_card)

        self._left_hold_var = tk.DoubleVar(value=self._load(s, "left_blink_hold", 2.0))
        self._field(blink_card, "Left Eye Hold  —  Start / Pause Gaze",
                    "Hold left eye closed for this long to toggle gaze control.")
        self._stepper(blink_card, self._left_hold_var, 0.5, 5.0, 0.5, " s")

        self._divider(blink_card)

        self._right_hold_var = tk.DoubleVar(value=self._load(s, "right_blink_hold", 2.0))
        self._field(blink_card, "Right Eye Hold  —  Collapse / Restore",
                    "Hold right eye closed for this long to collapse or restore the window.")
        self._stepper(blink_card, self._right_hold_var, 0.5, 5.0, 0.5, " s")

        # ── Save / Reset ───────────────────────────────────────────────────
        btn_row = tk.Frame(inner, bg=config.BG)
        btn_row.pack(pady=18)
        AccentButton(btn_row, text="  Save  ", command=self._save,
                     padx=24, pady=10).pack(side="left", padx=8)
        GhostButton(btn_row, text="  Reset to Defaults  ", command=self._reset,
                    padx=24, pady=10).pack(side="left", padx=8)

    # ── Tool card ──────────────────────────────────────────────────────────

    def _build_tool_card(self, parent, tdef: dict, s):
        key = tdef["key"]
        card = self._card(parent, pady=(0, 10))
        tv = self._tool_vars.setdefault(key, {})

        # Header row
        hdr = tk.Frame(card, bg=config.BG2)
        hdr.pack(fill="x", pady=(0, 6))
        photo = _load_icon(key, config._s(20))
        if photo:
            lbl = tk.Label(hdr, image=photo, bg=config.BG2)
            lbl.image = photo  # prevent GC
            lbl.pack(side="left", padx=(0, 6))
            header_text = tdef['name']
        else:
            header_text = f"{tdef['icon']}  {tdef['name']}"
        tk.Label(hdr, text=header_text,
                 bg=config.BG2, fg=config.FG,
                 font=("Segoe UI", config._s(13), "bold")).pack(side="left")
        if tdef["locked"]:
            tk.Label(hdr, text="Always ON  🔒", bg=config.BG2, fg=config.FG2,
                     font=config.FONT_SMALL).pack(side="right")

        # Description
        tk.Label(card, text=tdef["desc"], bg=config.BG2, fg=config.FG2,
                 font=config.FONT_SMALL, wraplength=500, justify="left").pack(
            anchor="w", pady=(0, 10))
        self._divider(card)

        # Toolbar toggle — locked tools always ON, others show ON/OFF
        tk.Label(card, text="Toolbar", bg=config.BG2, fg=config.FG2,
                 font=config.FONT_SMALL).pack(anchor="w", pady=(6, 2))
        if tdef["locked"]:
            tk.Label(card, text="✓  Always ON", bg=config.BG2, fg=config.ACCENT,
                     font=config.FONT_BODY).pack(anchor="w", pady=(0, 4))
        else:
            in_toolbar = key in self._toolbar_order
            toggle_var = tk.BooleanVar(value=in_toolbar)
            tv["toggle_var"] = toggle_var
            self._bool_row(card, toggle_var,
                           on_label="✓  ON", off_label="✗  OFF",
                           on_change=lambda k=key, v=toggle_var: self._on_toggle(k, v))
        self._divider(card)

        # Trigger options
        if key == "default":
            tk.Label(card, text="Triggers (fixed)", bg=config.BG2, fg=config.FG2,
                     font=config.FONT_SMALL).pack(anchor="w", pady=(6, 4))
            tr = tk.Frame(card, bg=config.BG2)
            tr.pack(anchor="w")
            for lbl in ["✓  Dwell"]:
                tk.Label(tr, text=lbl, bg=config.BG2, fg=config.FG,
                         font=config.FONT_BODY).pack(side="left", padx=(0, 24))

        else:
            tk.Label(card, text="Trigger: Dwell", bg=config.BG2, fg=config.FG2,
                     font=config.FONT_SMALL).pack(anchor="w", pady=(6, 2))

    # ── Toolbar order chips ────────────────────────────────────────────────

    def _refresh_order_chips(self):
        for w in self._order_frame.winfo_children():
            w.destroy()
        for key in self._toolbar_order:
            tdef = _TOOL_MAP.get(key)
            if not tdef:
                continue
            chip = tk.Frame(self._order_frame, bg=config.BTN_BG, padx=10, pady=8)
            chip.pack(side="left", padx=(0, 8), pady=2)
            chip_hdr = tk.Frame(chip, bg=config.BTN_BG)
            chip_hdr.pack(pady=(0, 6))
            chip_photo = _load_icon(key, config._s(18))
            if chip_photo:
                chip_lbl = tk.Label(chip_hdr, image=chip_photo, bg=config.BTN_BG)
                chip_lbl.image = chip_photo
                chip_lbl.pack(side="left", padx=(0, 4))
                chip_name = tdef['name']
            else:
                chip_name = f"{tdef['icon']}  {tdef['name']}"
            tk.Label(chip_hdr, text=chip_name,
                     bg=config.BTN_BG, fg=config.FG,
                     font=("Segoe UI", config._s(11), "bold")).pack(side="left")
            arrow_row = tk.Frame(chip, bg=config.BTN_BG)
            arrow_row.pack()
            DwellButton(arrow_row, text="  ←  ", padx=10, pady=6,
                        command=lambda k=key: self._move(k, -1)).pack(side="left", padx=(0, 4))
            DwellButton(arrow_row, text="  →  ", padx=10, pady=6,
                        command=lambda k=key: self._move(k, 1)).pack(side="left")

    def _move(self, key: str, direction: int):
        if key not in self._toolbar_order:
            return
        idx = self._toolbar_order.index(key)
        new_idx = idx + direction
        if new_idx < 0 or new_idx >= len(self._toolbar_order):
            return
        self._toolbar_order[idx], self._toolbar_order[new_idx] = \
            self._toolbar_order[new_idx], self._toolbar_order[idx]
        self._refresh_order_chips()

    def _on_toggle(self, key: str, var: tk.BooleanVar):
        if var.get():
            if key not in self._toolbar_order:
                self._toolbar_order.append(key)
        else:
            self._toolbar_order = [k for k in self._toolbar_order if k != key]
        self._refresh_order_chips()

    # ── Gaze-friendly control helpers ─────────────────────────────────────

    def _seg_row(self, parent, options: list, var: tk.StringVar,
                 on_change=None) -> tk.Frame:
        """Row of large DwellButtons acting as a segmented selector."""
        frame = tk.Frame(parent, bg=config.BG2)
        frame.pack(anchor="w", pady=(0, 4))
        btns: list[tuple[DwellButton, str]] = []

        def _refresh():
            cur = var.get()
            for b, v in btns:
                if v == cur:
                    b.configure(bg=config.ACCENT, fg="#0D1B2A")
                else:
                    b.configure(bg=config.BTN_BG, fg=config.FG)
            if on_change:
                on_change()

        def _make_cmd(val):
            def _cmd():
                var.set(val)
                _refresh()
            return _cmd

        for label, val in options:
            b = DwellButton(frame, text=f"  {label}  ", padx=18, pady=10,
                            command=_make_cmd(val))
            b.pack(side="left", padx=(0, 8))
            btns.append((b, val))

        _refresh()
        self._seg_registry.append((var, btns, _refresh))
        return frame

    def _bool_row(self, parent, var: tk.BooleanVar,
                  on_label="ON", off_label="OFF", on_change=None) -> tk.Frame:
        """ON / OFF DwellButton pair for a boolean variable."""
        frame = tk.Frame(parent, bg=config.BG2)
        frame.pack(anchor="w", pady=(0, 4))
        btns: list[tuple[DwellButton, bool]] = []

        def _refresh():
            cur = var.get()
            for b, v in btns:
                if v == cur:
                    b.configure(bg=config.ACCENT, fg="#0D1B2A")
                else:
                    b.configure(bg=config.BTN_BG, fg=config.FG)
            if on_change:
                on_change()

        def _make_cmd(val):
            def _cmd():
                var.set(val)
                _refresh()
            return _cmd

        for label, val in [(on_label, True), (off_label, False)]:
            b = DwellButton(frame, text=f"  {label}  ", padx=18, pady=10,
                            command=_make_cmd(val))
            b.pack(side="left", padx=(0, 8))
            btns.append((b, val))

        _refresh()
        return frame

    def _stepper(self, parent, var, min_val, max_val, step,
                 suffix="", is_int=False) -> tk.Frame:
        """[ − ]  value  [ + ] stepper using DwellButtons."""
        frame = tk.Frame(parent, bg=config.BG2)
        frame.pack(anchor="w", pady=(4, 0))

        def _dec():
            v = round(var.get() - step, 10)
            if v >= min_val:
                var.set(int(round(v)) if is_int else round(v, 1))

        def _inc():
            v = round(var.get() + step, 10)
            if v <= max_val:
                var.set(int(round(v)) if is_int else round(v, 1))

        disp = tk.StringVar()

        def _update(*_):
            v = var.get()
            disp.set(f"{int(v) if is_int else f'{v:.1f}'}{suffix}")

        var.trace_add("write", _update)
        _update()

        DwellButton(frame, text="  −  ", padx=14, pady=10,
                    command=_dec).pack(side="left")
        tk.Label(frame, textvariable=disp, bg=config.BG2, fg=config.ACCENT,
                 font=("Segoe UI", config._s(14), "bold"),
                 width=7, anchor="center").pack(side="left", padx=10)
        DwellButton(frame, text="  +  ", padx=14, pady=10,
                    command=_inc).pack(side="left")
        return frame

    # ── Layout helpers ─────────────────────────────────────────────────────

    def _card(self, parent, pady=(0, 6)) -> tk.Frame:
        f = tk.Frame(parent, bg=config.BG2, padx=16, pady=12)
        f.pack(fill="x", padx=16, pady=pady)
        return f

    def _divider(self, parent):
        tk.Frame(parent, bg=config.BTN_BG, height=1).pack(fill="x", pady=(6, 6))

    def _field(self, parent, title: str, subtitle: str = "") -> tk.Label:
        lbl = tk.Label(parent, text=title, bg=config.BG2, fg=config.FG,
                       font=config.FONT_BODY)
        lbl.pack(anchor="w")
        if subtitle:
            tk.Label(parent, text=subtitle, bg=config.BG2, fg=config.FG2,
                     font=config.FONT_SMALL).pack(anchor="w", pady=(0, 2))
        return lbl

    @staticmethod
    def _sec(parent, title: str):
        tk.Label(parent, text=title, bg=config.BG, fg=config.ACCENT,
                 font=("Segoe UI", config._s(9), "bold")).pack(
            anchor="w", padx=16, pady=(14, 4))

    @staticmethod
    def _load(s, key: str, default):
        try:
            v = s[key] if s else None
            return default if v is None else v
        except Exception:
            return default

    # ── Save / Reset ───────────────────────────────────────────────────────

    def _save(self):
        if self._uid:
            tv = self._tool_vars
            kwargs = dict(
                dwell_threshold=round(float(self._dwell_var.get()), 1),
                toolbar_order=json.dumps(self._toolbar_order),
                left_blink_hold=round(float(self._left_hold_var.get()), 1),
                right_blink_hold=round(float(self._right_hold_var.get()), 1),
            )
            if "scroll" in tv:
                if "zone_var" in tv["scroll"]:
                    kwargs["tool_scroll_zone"] = int(tv["scroll"]["zone_var"].get())
                if "speed_var" in tv["scroll"]:
                    _sm = tv["scroll"].get("speed_map", {"Slow": 500, "Normal": 200, "Fast": 50})
                    kwargs["tool_scroll_speed"] = _sm.get(tv["scroll"]["speed_var"].get(), 200)
            update_toolbox(self._uid, **kwargs)

        controller.dwell_time = round(float(self._dwell_var.get()), 1)

        # Push scroll settings to live controller
        if "scroll" in self._tool_vars:
            tv_scroll = self._tool_vars["scroll"]
            if "zone_var" in tv_scroll:
                import pyautogui
                sh = pyautogui.size()[1]
                controller.edge_scroll_zone = int(sh * int(tv_scroll["zone_var"].get()) / 100)
            if "speed_var" in tv_scroll:
                _sm = tv_scroll.get("speed_map", {"Slow": 500, "Normal": 200, "Fast": 50})
                controller.scroll_cooldown = _sm.get(tv_scroll["speed_var"].get(), 200) / 1000.0
        controller.apply_settings()

        # Push blink hold times to MainScreen
        w = self.master
        while w and not hasattr(w, "current_frame"):
            w = getattr(w, "master", None)
        ms = getattr(w, "current_frame", None) if w else None
        if ms:
            ms._LEFT_BLINK_HOLD  = round(float(self._left_hold_var.get()), 1)
            ms._RIGHT_BLINK_HOLD = round(float(self._right_hold_var.get()), 1)
        controller.apply_settings()

        notification.toast("Tool Box settings saved.", "success")

    def _reset(self):
        self._dwell_var.set(0.8)
        # Refresh all segmented button highlights
        for var, btns, refresh in self._seg_registry:
            refresh()
        # Reset tool toggles
        self._toolbar_order = list(_DEFAULT_ORDER)
        for tdef in _TOOL_DEFS:
            tv = self._tool_vars.get(tdef["key"], {})
            if "toggle_var" in tv:
                tv["toggle_var"].set(True)
        self._refresh_order_chips()
        notification.toast("Reset to defaults.", "info")

    def _subscribe_scroll(self):
        controller.bus.on("edge_scroll_up",   self._gaze_scroll_up,   threadsafe=True)
        controller.bus.on("edge_scroll_down", self._gaze_scroll_down, threadsafe=True)

    def _gaze_scroll_up(self):
        try:
            self._scroll_canvas.yview_scroll(-3, "units")
        except Exception:
            pass

    def _gaze_scroll_down(self):
        try:
            self._scroll_canvas.yview_scroll(3, "units")
        except Exception:
            pass

    def destroy(self):
        controller.bus.off("edge_scroll_up",   self._gaze_scroll_up)
        controller.bus.off("edge_scroll_down", self._gaze_scroll_down)
        super().destroy()
