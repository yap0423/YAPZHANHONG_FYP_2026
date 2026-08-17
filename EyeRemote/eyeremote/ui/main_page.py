"""
Module C — User Interface and Control Panel.
Main Page: 3-column layout — left nav | centre content | right actions.
Left and right panels run full height; title sits at top of centre column.
"""

import tkinter as tk
from typing import Optional

from eyeremote import config
from eyeremote.database import get_user, get_calibration, get_settings, get_toolbox, has_calibration
from eyeremote.gaze_controller import controller
from eyeremote import notification
from eyeremote.ui.gaze_cursor import GazeCursor
from eyeremote.ui.widgets import DwellButton

_NAV_FRAC = 0.09   # left panel = 9% of screen width
_ACT_FRAC = 0.08   # right panel = 8% of screen width


class MainScreen(tk.Frame):
    def __init__(self, master, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._content: Optional[tk.Frame] = None
        self._active_nav: Optional[str] = None
        self._nav_btns: dict[str, DwellButton] = {}

        self._cam_after_id = None
        self._cam_running  = False
        self._home_panel_ref = None
        self._toolbar_hidden = False
        self._face_lost_count = 0
        self._FACE_LOST_THRESHOLD = 5  # consecutive bad frames before triggering face lost

        # Left-eye long blink toggle (≥2s) — start/pause gaze
        self._left_blink_start: float = 0.0
        self._LEFT_BLINK_HOLD  = 2.0   # seconds
        self._blink_thread_busy = False  # serialise UI blink-detection threads

        # Right-eye hold — collapse/restore (configurable duration)
        self._right_blink_start: float = 0.0
        self._RIGHT_BLINK_HOLD = 2.0

        # Both-eyes state — suppresses individual holds
        self._both_eyes_closed: bool = False
        self._right_is_blinking: bool = False
        self._left_is_blinking: bool = False

        # Double blink — toggle collapse/restore
        self._dbl_blink_in: bool = False
        self._dbl_blink_times: list = []

        self._keyboard_panel = None   # pre-warmed below

        self._init_controller()
        self._build_ui()
        self._start_camera()
        self._load_panel("home")
        self._gaze_cursor = GazeCursor(master)

        self._subscribe_events()

        # Keyboard panel pre-warmed by LoadingScreen before we got here;
        # schedule widget creation on next idle tick
        self.after(0, self._prewarm_keyboard_ui)

    # ── Controller init ────────────────────────────────────────────────────

    def _init_controller(self):
        uid = self.master.current_user_id
        if uid is None:
            return
        settings = get_settings(uid)
        if settings:
            controller.camera_index  = settings["camera_index"]
            controller.audio_enabled = bool(settings["audio_feedback"])

            controller.model_type    = settings["model_type"] or "ridge"
            controller.ui_hover_ms   = int(settings["ui_hover_ms"]) if settings["ui_hover_ms"] else 1200
        toolbox = get_toolbox(uid)
        if toolbox:
            controller.dwell_time = float(toolbox["dwell_threshold"]) if toolbox["dwell_threshold"] else 0.8
            if toolbox["left_blink_hold"]:
                self._LEFT_BLINK_HOLD  = float(toolbox["left_blink_hold"])
            if toolbox["right_blink_hold"]:
                self._RIGHT_BLINK_HOLD = float(toolbox["right_blink_hold"])
            sh = self.master.winfo_screenheight()
            zone_pct = int(toolbox["tool_scroll_zone"]) if toolbox["tool_scroll_zone"] else 10
            controller.edge_scroll_zone = int(sh * zone_pct / 100)
            if toolbox["tool_scroll_speed"]:
                controller.scroll_cooldown = int(toolbox["tool_scroll_speed"]) / 1000.0

        if not has_calibration(uid):
            notification.toast("No calibration found. Please calibrate first.", "warning")
            return
        calib = get_calibration(uid)
        try:
            controller.load_model(calib["model_path"])
        except Exception as e:
            notification.toast(f"Model load error: {e}", "error")

    # ── UI skeleton ────────────────────────────────────────────────────────

    def _build_ui(self):
        uid  = self.master.current_user_id
        user = get_user(uid) if uid else None
        name = user["name"] if user else "Guest"

        # ── 3-column body (fills entire frame) ────────────────────────────
        body = tk.Frame(self, bg=config.BG)
        body.pack(fill="both", expand=True)

        sw = self.master.winfo_screenwidth()
        nav_w = max(90,  int(sw * _NAV_FRAC))
        act_w = max(80,  int(sw * _ACT_FRAC))

        # ── Left nav panel ─────────────────────────────────────────────────
        nav = tk.Frame(body, bg=config.BG2, width=nav_w)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)

        nav_items = [
            ("🏠\nHome",       "home"),
            ("🛠\nTool Box",   "toolbox"),
            ("⬡\nCalibrate",  "calibration"),
            ("⌨\nKeyboard",   "keyboard"),
            ("⚙\nSettings",   "settings"),
        ]
        n = len(nav_items)
        self._nav_btns_list = []
        for label, key in nav_items:
            btn = DwellButton(
                nav, text=label, command=lambda k=key: self._load_panel(k),
                bg=config.BG2, fg=config.FG,
                font=config.FONT_SMALL, padx=10, pady=14,
                grow=False,
            )
            self._nav_btns[key] = btn
            self._nav_btns_list.append(btn)

        # Position buttons equally after nav frame gets its size
        def _place_nav(event=None):
            h = nav.winfo_height()
            w = nav.winfo_width()
            if h < 10:
                return
            bh = h // n
            for i, btn in enumerate(self._nav_btns_list):
                btn.place(x=0, y=i * bh, width=w, height=bh)
                btn._base_w = w
                btn._base_h = bh
                btn._cw     = w
                btn._ch     = bh
                btn._draw()

        nav.bind("<Configure>", _place_nav)

        # Right border of left panel
        tk.Frame(body, bg=config.ACCENT, width=2).pack(side="left", fill="y")

        # ── Right action panel ─────────────────────────────────────────────
        act = tk.Frame(body, bg=config.BG2, width=act_w)
        act.pack(side="right", fill="y")
        act.pack_propagate(False)

        # Left border of right panel
        tk.Frame(body, bg=config.ACCENT, width=2).pack(side="right", fill="y")

        self._lock_btn = DwellButton(
            act, text="🔒\nLock", command=self._toggle_lock,
            bg=config.BG2, fg=config.FG2,
            font=config.FONT_SMALL, padx=10, pady=14,
            grow=False,
        )
        action_items = [
            ("✕\nClose",    self._close),
            ("⇲\nCollapse", self._collapse),
            self._lock_btn,
            ("🚪\nLogout",  self._logout),
        ]
        act_btns = []
        self._lockable_btns = []   # buttons disabled during lock
        for item in action_items:
            if isinstance(item, DwellButton):
                act_btns.append(item)
            else:
                label, cmd = item
                btn = DwellButton(
                    act, text=label, command=cmd,
                    bg=config.BG2, fg=config.FG2,
                    font=config.FONT_SMALL, padx=10, pady=14,
                    grow=False,
                )
                act_btns.append(btn)
                self._lockable_btns.append(btn)   # non-lock action buttons

        def _place_act(event=None):
            h = act.winfo_height()
            w = act.winfo_width()
            if h < 10:
                return
            bh = h // len(act_btns)
            for i, btn in enumerate(act_btns):
                btn.place(x=0, y=i * bh, width=w, height=bh)
                btn._base_w = w
                btn._base_h = bh
                btn._cw     = w
                btn._ch     = bh
                btn._draw()

        act.bind("<Configure>", _place_act)

        # ── Centre column ──────────────────────────────────────────────────
        centre = tk.Frame(body, bg=config.BG)
        centre.pack(side="left", fill="both", expand=True)

        # Title bar (top of centre)
        title_bar = tk.Frame(centre, bg=config.BG2, pady=6)
        title_bar.pack(fill="x")
        tk.Label(
            title_bar,
            text=f"👁  EyeRemote   ·   {name}",
            bg=config.BG2, fg=config.ACCENT,
            font=config.FONT_HEADER,
        ).pack()
        tk.Frame(centre, bg=config.ACCENT, height=2).pack(fill="x")

        # Status bar (bottom of centre)
        status_bar = tk.Frame(centre, bg=config.BG2, pady=3)
        status_bar.pack(fill="x", side="bottom")
        tk.Frame(centre, bg=config.BG2, height=1).pack(fill="x", side="bottom")

        self._fps_var  = tk.StringVar(value="FPS: —")
        self._face_var = tk.StringVar(value="Face: —")
        self._ctrl_var = tk.StringVar(value="Gaze: Off")
        for var in (self._fps_var, self._face_var, self._ctrl_var):
            tk.Label(status_bar, textvariable=var, bg=config.BG2, fg=config.FG2,
                     font=config.FONT_SMALL).pack(side="left", padx=10)

        self._hold_hint_var = tk.StringVar(value="")
        self._hold_hint_lbl = tk.Label(status_bar, textvariable=self._hold_hint_var,
                                       bg=config.BG2, fg=config.ACCENT,
                                       font=config.FONT_SMALL)
        self._hold_hint_lbl.pack(side="right", padx=10)



        # Content frame (fills remaining centre space)
        self._content_frame = tk.Frame(centre, bg=config.BG)
        self._content_frame.pack(fill="both", expand=True)

    # ── Camera poll (reads from shared singleton) ───────────────────────────

    def _start_camera(self):
        self._cam_running = True
        if self._cam_after_id:
            self.after_cancel(self._cam_after_id)
            self._cam_after_id = None
        self._poll_camera()

    def _poll_camera(self):
        if not self._cam_running:
            return
        from eyeremote.shared_camera import shared_camera
        frame = shared_camera.get_frame()
        if frame is not None:
            self._push_frame(frame)
        self._cam_after_id = self.after(60, self._poll_camera)

    def _push_frame(self, frame) -> None:
        if self._home_panel_ref is not None:
            self._home_panel_ref.on_camera_frame(frame)
        # Blink/face detection from UI camera (when gaze pipeline is NOT running)
        # Runs in a background thread so detection doesn't block tkinter
        if not controller.is_running() and not self._blink_thread_busy and not controller.estimator_locked:
            import threading
            self._blink_thread_busy = True
            def _detect(f):
                try:
                    if controller.is_loaded():
                        features, _b, left_blink, right_blink = controller._estimator.extract_features(f)
                        face_found = features is not None
                        self.after(0, lambda: self._on_left_blink_state(bool(left_blink)))
                        self.after(0, lambda: self._on_right_blink_state(bool(right_blink)))
                        if face_found:
                            self._face_lost_count = 0
                            self.after(0, lambda: self._on_ui_face(True))
                        else:
                            self._face_lost_count += 1
                            if self._face_lost_count >= self._FACE_LOST_THRESHOLD:
                                self.after(0, lambda: self._on_ui_face(False))
                except Exception:
                    pass
                finally:
                    self._blink_thread_busy = False
            threading.Thread(target=_detect, args=(frame,), daemon=True).start()

    def _stop_camera(self):
        self._cam_running = False
        if self._cam_after_id:
            self.after_cancel(self._cam_after_id)
            self._cam_after_id = None

    # ── Panel loader ───────────────────────────────────────────────────────

    def _load_panel(self, key: str):
        if self._content:
            if self._content is self._keyboard_panel:
                self._content.pack_forget()
            else:
                self._content.destroy()

        for k, btn in self._nav_btns.items():
            btn.config(bg=config.BG2 if k != key else config.BTN_BG,
                       fg=config.FG  if k != key else config.ACCENT)
        self._active_nav = key

        self._home_panel_ref = None
        if controller.is_running():
            self._ctrl_var.set("Gaze: ON")
        else:
            self._ctrl_var.set("Gaze: Off")
            self._fps_var.set("FPS: —")

        if key == "home":
            from eyeremote.ui.panels.home import HomePanel
            self._content = HomePanel(self._content_frame, toggle_gaze=self._toggle_gaze)
            self._home_panel_ref = self._content
        elif key == "toolbox":
            from eyeremote.ui.panels.toolbox import ToolBoxPanel
            self._content = ToolBoxPanel(self._content_frame)
        elif key == "calibration":
            from eyeremote.ui.panels.calibration_panel import CalibrationPanel
            self._content = CalibrationPanel(self._content_frame,
                                             on_done=lambda: self._init_controller())
        elif key == "keyboard":
            if self._keyboard_panel is None:
                from eyeremote.ui.panels.keyboard import KeyboardPanel
                self._keyboard_panel = KeyboardPanel(self._content_frame)
            self._content = self._keyboard_panel
        elif key == "settings":
            from eyeremote.ui.panels.settings_panel import SettingsPanelInner
            self._content = SettingsPanelInner(self._content_frame,
                                               user_id=self.master.current_user_id)
        elif key == "users":
            from eyeremote.ui.users import UsersScreen
            self._content = UsersScreen(self._content_frame)
        else:
            return

        self._content.pack(fill="both", expand=True)

    def _prewarm_keyboard_ui(self):
        if self._keyboard_panel is None:
            from eyeremote.ui.panels.keyboard import KeyboardPanel
            self._keyboard_panel = KeyboardPanel(self._content_frame)
            self._keyboard_panel.pack_forget()

    # ── Event subscriptions ────────────────────────────────────────────────

    def _subscribe_events(self):
        bus = controller.bus
        bus.on("fps_update",       self._on_fps,            threadsafe=True)
        bus.on("face_detected",    self._on_face_detected,  threadsafe=True)
        bus.on("face_lost",        self._on_face_lost,      threadsafe=True)
        bus.on("pipeline_started", self._on_started,        threadsafe=True)
        bus.on("pipeline_stopped", self._on_stopped,        threadsafe=True)
        bus.on("gaze_smoothed",    self._on_gaze_smoothed,  threadsafe=True)
        bus.on("dwell_progress",   self._on_dwell_progress, threadsafe=True)
        bus.on("hide_cursor",      self._on_hide_cursor,    threadsafe=True)
        bus.on("cursor_lift",      self._on_cursor_lift,    threadsafe=True)
        bus.on("drag_state",       self._on_drag_state,     threadsafe=True)
        bus.on("camera_frame",     self._on_pipeline_frame, threadsafe=True)
        bus.on("left_blink_state",  self._on_left_blink_state,  threadsafe=True)
        bus.on("right_blink_state", self._on_right_blink_state, threadsafe=True)
        bus.on("blink_raw",         self._on_double_blink,      threadsafe=True)

    def _unsubscribe_events(self):
        bus = controller.bus
        bus.off("fps_update",       self._on_fps)
        bus.off("face_detected",    self._on_face_detected)
        bus.off("face_lost",        self._on_face_lost)
        bus.off("pipeline_started", self._on_started)
        bus.off("pipeline_stopped", self._on_stopped)
        bus.off("gaze_smoothed",    self._on_gaze_smoothed)
        bus.off("dwell_progress",   self._on_dwell_progress)
        bus.off("hide_cursor",      self._on_hide_cursor)
        bus.off("cursor_lift",      self._on_cursor_lift)
        bus.off("drag_state",       self._on_drag_state)
        bus.off("camera_frame",     self._on_pipeline_frame)
        bus.off("left_blink_state",  self._on_left_blink_state)
        bus.off("right_blink_state", self._on_right_blink_state)
        bus.off("blink_raw",         self._on_double_blink)

    def _on_right_blink_state(self, is_blinking: bool) -> None:
        import time
        now = time.time()
        self._right_is_blinking = is_blinking
        self._update_both_eyes_hold(now)
        if is_blinking:
            if self._right_blink_start == 0.0:
                self._right_blink_start = now
            elif not self._both_eyes_closed:
                held = now - self._right_blink_start
                pct = min(int(held / self._RIGHT_BLINK_HOLD * 100), 99)
                hint = f"👁L  Collapse / Restore  {pct}%"
                self._hold_hint_var.set(hint)
                controller.bus.emit("blink_hold_progress", text=hint)
        else:
            if self._right_blink_start > 0.0:
                held = now - self._right_blink_start
                self._right_blink_start = 0.0
                was_both = self._both_eyes_closed
                self._hold_hint_var.set("")
                controller.bus.emit("blink_hold_progress", text="")
                if not was_both and held >= self._RIGHT_BLINK_HOLD:
                    if self.master.winfo_viewable():
                        self._collapse()
                    else:
                        self._restore()

    def _on_left_blink_state(self, is_blinking: bool) -> None:
        import time
        now = time.time()
        self._left_is_blinking = is_blinking
        self._update_both_eyes_hold(now)
        if is_blinking:
            if self._left_blink_start == 0.0:
                self._left_blink_start = now
            elif not self._both_eyes_closed:
                held = now - self._left_blink_start
                pct = min(int(held / self._LEFT_BLINK_HOLD * 100), 99)
                hint = f"👁R  Start / Pause Gaze  {pct}%"
                self._hold_hint_var.set(hint)
                controller.bus.emit("blink_hold_progress", text=hint)
        else:
            if self._left_blink_start > 0.0:
                held = now - self._left_blink_start
                self._left_blink_start = 0.0
                self._hold_hint_var.set("")
                controller.bus.emit("blink_hold_progress", text="")
                if not self._both_eyes_closed and held >= self._LEFT_BLINK_HOLD:
                    self._toggle_gaze()

    def _update_both_eyes_hold(self, now: float) -> None:
        both = self._right_is_blinking and self._left_is_blinking
        self._both_eyes_closed = both

    def _on_fps(self, fps: float) -> None:
        self._fps_var.set(f"FPS: {fps:.0f}")

    def _on_ui_face(self, detected: bool) -> None:
        """Update face status from UI camera blink thread (gaze not running)."""
        if controller.is_running():
            return  # pipeline handles it when gaze is active
        self._face_var.set("✓ Face OK" if detected else "✗ Face lost")
        if detected:
            # Mirror what the pipeline's face_detected event does in HomePanel
            if self._home_panel_ref is not None:
                self._home_panel_ref._on_face_detected()
        else:
            if self._active_nav != "home":
                self._load_panel("home")
            if self._home_panel_ref is not None:
                self._home_panel_ref._on_face_lost_ev()
                self._home_panel_ref._start_countdown()

    def _on_face_detected(self) -> None:
        self._face_var.set("✓ Face OK")

    def _on_face_lost(self) -> None:
        self._face_var.set("✗ Face lost")
        if self._active_nav != "home":
            self._load_panel("home")
        if self._home_panel_ref is not None:
            self._home_panel_ref._start_countdown()

    def _on_dwell_progress(self, progress: float) -> None:
        self._gaze_cursor.set_progress(progress)

    def _on_hide_cursor(self) -> None:
        self._gaze_cursor.hide()

    def _on_cursor_lift(self) -> None:
        try:
            self._gaze_cursor._win.lift()
            self._gaze_cursor._win.attributes("-topmost", True)
        except Exception:
            pass

    def _on_drag_state(self, active: bool) -> None:
        self._gaze_cursor.set_drag(active)

    def _on_gaze_smoothed(self, x: int, y: int) -> None:
        self._gaze_cursor.move_to(x, y)
        if not self._gaze_cursor.visible:
            self._gaze_cursor.show()

        self._update_gaze_hover(x, y)
        if not controller.lock_active:
            controller.set_input_blocked(self._gaze_over_app(x, y))

    def _gaze_over_app(self, x: int, y: int) -> bool:
        """Return True if gaze is inside the EyeRemote main window or floating toolbar."""
        def _in_window(win) -> bool:
            try:
                if not win.winfo_viewable():
                    return False
                wx = win.winfo_rootx()
                wy = win.winfo_rooty()
                ww = win.winfo_width()
                wh = win.winfo_height()
                return wx <= x <= wx + ww and wy <= y <= wy + wh
            except Exception:
                return False
        if _in_window(self.master):
            return True
        tb = getattr(self, "_floating_toolbar", None)
        if tb is not None:
            try:
                if tb.winfo_exists() and _in_window(tb):
                    return True
            except Exception:
                pass
        return False

    def _update_gaze_hover(self, x: int, y: int) -> None:
        import math
        r = 22
        candidates = [(x, y)]
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            candidates.append((int(x + r * math.cos(rad)), int(y + r * math.sin(rad))))

        # Search in main window, floating toolbar, and floating keyboard
        search_roots = [self.master]
        tb = getattr(self, "_floating_toolbar", None)
        if tb is not None:
            try:
                if tb.winfo_exists():
                    search_roots.append(tb)
                    kb = getattr(tb, "_float_kb", None)
                    if kb is not None and getattr(kb, "_win", None) and kb._win.winfo_exists():
                        search_roots.append(kb._win)
            except Exception:
                pass

        found = None
        for cx, cy in candidates:
            for root in search_roots:
                try:
                    w = root.winfo_containing(cx, cy)
                except Exception:
                    w = None
                while w is not None:
                    if hasattr(w, "gaze_enter") and hasattr(w, "gaze_leave"):
                        found = w
                        break
                    w = getattr(w, "master", None)
                if found:
                    break
            if found:
                break

        prev = getattr(self, "_gaze_hovered_btn", None)
        if found is prev:
            return
        if prev is not None:
            try:
                prev.gaze_leave()
            except Exception:
                pass
        self._gaze_hovered_btn = found
        if found is not None:
            try:
                found.gaze_enter()
            except Exception:
                pass

    def _on_pipeline_frame(self, frame) -> None:
        self._push_frame(frame)

    def _on_started(self) -> None:
        self._ctrl_var.set("Gaze: ON")
        self._face_var.set("Face: —")
        self._gaze_cursor.show()

    def _on_stopped(self) -> None:
        self._ctrl_var.set("Gaze: Off")
        self._fps_var.set("FPS: —")
        self._face_var.set("Face: —")
        self._gaze_cursor.hide()
        prev = getattr(self, "_gaze_hovered_btn", None)
        if prev is not None:
            try:
                prev.gaze_leave()
            except Exception:
                pass
            self._gaze_hovered_btn = None
        # Camera restart is handled by _toggle_gaze's _stop_and_restart thread

    # ── Actions ────────────────────────────────────────────────────────────

    def _toggle_gaze(self):
        if controller.is_running():
            import threading
            def _stop_and_restart():
                controller.stop()   # blocks until pipeline thread exits + camera released
                self.after(0, self._start_camera)
            threading.Thread(target=_stop_and_restart, daemon=True).start()
            notification.toast("Gaze control paused", "info")
        else:
            if not controller.is_loaded():
                notification.toast("No model loaded. Run calibration first.", "warning")
                return
            self._stop_camera()
            controller.start()
            notification.toast("Gaze control started", "success")

    def _gaze_locked(self) -> bool:
        return getattr(self, "_lock_active", False)

    def _toggle_lock(self):
        if self._gaze_locked():
            self._lock_active = False
            controller.lock_active = False
            self._lock_btn.configure(text="🔒\nLock", fg=config.FG2)
            controller.set_input_blocked(False)
            for btn in list(self._nav_btns.values()) + self._lockable_btns:
                btn.configure(state="normal")
            notification.toast("Gaze input unlocked", "info")
        else:
            self._lock_active = True
            controller.lock_active = True
            self._lock_btn.configure(text="🔓\nUnlock", fg=config.ACCENT)
            controller.set_input_blocked(True)
            for btn in list(self._nav_btns.values()) + self._lockable_btns:
                btn.configure(state="disabled")
            notification.toast("Gaze input locked — dwell Unlock to resume", "info")

    def _logout(self):
        self._cleanup()
        self.master.current_user_id = None
        self.master.navigate("entry")

    def _collapse(self):
        from eyeremote.ui.toolbar import FloatingToolbar
        self.master.withdraw()
        self._floating_toolbar = FloatingToolbar(
            self.master,
            on_restore=self._restore,
            on_keyboard=self._restore_to_keyboard,
        )
        # Re-lift gaze cursor above the newly created toolbar
        try:
            self._gaze_cursor._win.lift()
        except Exception:
            pass

    def _restore_to_keyboard(self):
        self._restore()
        self._load_panel("keyboard")

    def _restore(self):
        if getattr(self, "_floating_toolbar", None):
            try:
                self._floating_toolbar.destroy()
            except Exception:
                pass
            self._floating_toolbar = None

        # Reset stale gaze hover state before restoring window
        prev = getattr(self, "_gaze_hovered_btn", None)
        if prev is not None:
            try:
                prev.gaze_leave()
            except Exception:
                pass
            self._gaze_hovered_btn = None

        self.master.deiconify()
        self.master.update_idletasks()  # flush geometry so winfo_containing works immediately
        # Re-raise gaze cursor so it stays on top after window restores
        try:
            self._gaze_cursor._win.lift()
        except Exception:
            pass

    def _on_double_blink(self, is_blink: bool) -> None:
        import time
        now = time.time()
        if is_blink and not self._dbl_blink_in:
            self._dbl_blink_in = True
            self._dbl_blink_times.append(now)
            self._dbl_blink_times = [t for t in self._dbl_blink_times if now - t < 3.0]
            if len(self._dbl_blink_times) >= 3:
                self._dbl_blink_times.clear()
                self.after(0, self._corner_bl_action)
        elif not is_blink:
            self._dbl_blink_in = False


    def _corner_bl_action(self) -> None:
        # Only works in toolbar mode
        if not getattr(self, "_floating_toolbar", None):
            return
        if not self._toolbar_hidden:
            try:
                self._floating_toolbar.withdraw()
            except Exception:
                pass
            self._toolbar_hidden = True
            notification.toast("Toolbar hidden — triple blink to show", "info")
        else:
            try:
                self._floating_toolbar.deiconify()
            except Exception:
                pass
            self._toolbar_hidden = False
            notification.toast("Toolbar visible", "info")

    def _close(self):
        controller.stop()
        self.master.destroy()

    def _cleanup(self):
        controller.stop()
        self._gaze_cursor.hide()
        self._stop_camera()
        self._unsubscribe_events()


    def destroy(self):
        self._cleanup()
        super().destroy()
