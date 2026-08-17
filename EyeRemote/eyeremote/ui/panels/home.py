"""
Screen 5 — Home Panel (dashboard inside Main Page content area).
Shows live camera feed, user info, calibration data, live stats, settings summary.
"""

import threading
import tkinter as tk
from typing import Optional, Callable

from PIL import Image, ImageTk

from eyeremote import config, notification
from eyeremote.camera_utils import get_camera_name
from eyeremote.database import get_user, get_calibration, get_settings, get_toolbox, has_calibration, get_all_users
from eyeremote.gaze_controller import controller
from eyeremote.ui.widgets import AccentButton

_DEFAULT_FACE_TIMEOUT = 60  # seconds


def _fmt_date(iso: Optional[str], fallback="—") -> str:
    if not iso:
        return fallback
    try:
        from datetime import datetime
        return datetime.fromisoformat(iso).strftime("%d %b %Y  %H:%M")
    except Exception:
        return fallback


def _accuracy_text(px) -> tuple:
    """Returns (text, colour) for accuracy_px stored as degrees."""
    if px is None:
        return "Not tested", config.FG2
    try:
        deg = float(px)
    except Exception:
        return "Not tested", config.FG2
    if deg < 1.0:
        return f"✓ Good  ({deg:.2f}°)", "#4caf50"
    if deg < 2.0:
        return f"⚠ Fair  ({deg:.2f}°)", "#ff9800"
    return f"✗ Poor  ({deg:.2f}°)", "#f44336"


class HomePanel(tk.Frame):
    def __init__(self, master, toggle_gaze: Optional[Callable] = None, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._toggle_gaze = toggle_gaze
        self._countdown_id = None
        self._countdown_remaining = 0
        self._last_frame = None
        self._verifying = False
        self._build_ui()
        self._build_countdown_overlay()
        self._subscribe_events()
        self.after(100, self._sync_initial_status)

    # ── Build ──────────────────────────────────────────────────────────────

    def _build_ui(self):
        root = self._get_root()
        uid = root.current_user_id if root else None
        user = get_user(uid) if uid else None
        calib = get_calibration(uid) if uid else None
        sett  = get_settings(uid)  if uid else None
        tbx   = get_toolbox(uid)   if uid else None
        calibrated = uid and has_calibration(uid)

        # ── Outer scroll canvas ───────────────────────────────────────────
        inner = tk.Frame(self, bg=config.BG)
        inner.pack(fill="both", expand=True)

        # ── TOP: Camera + User Data side by side ──────────────────────────
        top = tk.Frame(inner, bg=config.BG)
        top.pack(fill="x", padx=12, pady=(8, 4))

        # Camera feed — bigger
        cam_wrap = tk.Frame(top, bg="#000", bd=2, relief="flat")
        cam_wrap.pack(side="left", anchor="nw")

        tk.Label(cam_wrap, text="LIVE CAMERA", bg="#000", fg=config.FG2,
                 font=("Segoe UI", config._s(9), "bold")).pack(pady=(4, 0))

        self._cam_label = tk.Label(cam_wrap, bg="#000",
                                   width=config._s(240), height=config._s(180))
        self._cam_label.pack(padx=4, pady=4)

        # User data card
        user_card = self._make_section(top, "USER", side="left", padx=(14, 0))

        name_txt = user["name"] if user else "—"
        tk.Label(user_card, text=name_txt, bg=config.BG2, fg=config.FG,
                 font=config.FONT_HEADER).pack(anchor="w", pady=(0, 6))

        joined = _fmt_date(user["created_date"]) if user else "—"
        last = _fmt_date(user["last_used"], "—") if user else "—"
        self._row(user_card, "Joined", joined)
        self._row(user_card, "Last login", last)

        calib_txt = "Calibrated ✓" if calibrated else "Not calibrated ✗"
        calib_col = config.GREEN if calibrated else config.RED
        tk.Label(user_card, text=calib_txt, bg=config.BG2, fg=calib_col,
                 font=("Segoe UI", config._s(12), "bold")).pack(anchor="w", pady=(8, 4))

        # Gaze Readiness inside user card
        tk.Frame(user_card, bg=config.BTN_BG, height=1).pack(fill="x", pady=(4, 6))
        gr_row = tk.Frame(user_card, bg=config.BG2)
        gr_row.pack(anchor="w")
        tk.Label(gr_row, text="Gaze Readiness:", bg=config.BG2, fg=config.FG2,
                 font=("Segoe UI", config._s(10), "bold")).pack(side="left", padx=(0, 6))
        self._status_oval_canvas = tk.Canvas(gr_row, width=28, height=16,
                                             bg=config.BG2, highlightthickness=0)
        self._status_oval_canvas.pack(side="left", padx=(0, 4))
        self._status_oval = self._status_oval_canvas.create_oval(2, 2, 26, 14,
                                                                  fill="#555555", outline="")
        self._status_val = tk.Label(gr_row, text="—", bg=config.BG2,
                                    fg=config.FG2, font=("Segoe UI", config._s(10), "bold"))
        self._status_val.pack(side="left")

        # ── DIVIDER ───────────────────────────────────────────────────────
        self._divider(inner)

        # ── BOTTOM ROW: Live Data | Calibration Data | Settings ───────────
        bottom = tk.Frame(inner, bg=config.BG)
        bottom.pack(fill="x", padx=12, pady=(0, 4))

        # Live Data
        live_card = self._make_section(bottom, "LIVE DATA", side="left")

        # Face — oval indicator
        self._face_val, self._face_oval, self._face_canvas = self._oval_kv(live_card, "Face")

        self._fps_val = self._kv(live_card, "FPS")
        self._eye_val = self._kv(live_card, "Eyes")

        # Lighting — oval indicator
        self._light_label, self._light_oval, self._light_canvas = self._oval_kv(live_card, "Light")

        # Head pose
        self._yaw_val   = self._kv(live_card, "Yaw")
        self._pitch_val = self._kv(live_card, "Pitch")
        self._roll_val  = self._kv(live_card, "Roll")

        # Head distance
        self._dist_val = self._kv(live_card, "Distance")

        # Internal state for status computation
        self._st_face = False
        self._st_light = 0.0
        self._st_yaw = 0.0
        self._st_pitch = 0.0
        self._st_roll = 0.0
        self._st_fps = 0.0
        self._st_dist = 0.0

        # Calibration Data
        calib_card = self._make_section(bottom, "CALIBRATION DATA", side="left", padx=(10, 0))

        if calib:
            calib_date = _fmt_date(calib["calibrated_date"])
            try:
                acc_px = calib["accuracy_px"]
            except (IndexError, KeyError):
                acc_px = None
            try:
                acc_date_raw = calib["accuracy_date"]
            except (IndexError, KeyError):
                acc_date_raw = None
            acc_txt, acc_col = _accuracy_text(acc_px)
            acc_date = _fmt_date(acc_date_raw, "Never")
            self._row(calib_card, "Date",    calib_date)
            self._row(calib_card, "Dots",    str(calib["points_used"] or "—"))
            self._row(calib_card, "Screen",  f"{calib['screen_width']}×{calib['screen_height']}")
            lbl = tk.Label(calib_card, text=acc_txt, bg=config.BG2, fg=acc_col,
                           font=config.FONT_SMALL)
            lbl.pack(anchor="w", pady=2)
            self._row(calib_card, "Tested",  acc_date)
        else:
            tk.Label(calib_card, text="No calibration data", bg=config.BG2,
                     fg=config.FG2, font=config.FONT_SMALL).pack(anchor="w", pady=4)

        # Settings
        sett_card = self._make_section(bottom, "CURRENT SETTINGS", side="left", padx=(10, 0))

        if sett:
            def _sv(row, key, default="—"):
                try: return row[key]
                except Exception: return default
            self._row(sett_card, "Model",  "Ridge")
            self._row(sett_card, "Filter", "One Euro")
            dwell_val = float(tbx["dwell_threshold"]) if tbx and tbx["dwell_threshold"] else 0.8
            self._row(sett_card, "Dwell",  f"{dwell_val:.1f} s")
            audio = "On" if _sv(sett, "audio_feedback", 1) else "Off"
            self._row(sett_card, "Audio",  audio)
            cam_idx = int(_sv(sett, 'camera_index', 0))
            self._row(sett_card, "Camera", get_camera_name(cam_idx))
        else:
            tk.Label(sett_card, text="No settings found", bg=config.BG2,
                     fg=config.FG2, font=config.FONT_SMALL).pack(anchor="w", pady=4)

        # ── DIVIDER ───────────────────────────────────────────────────────
        self._divider(inner)

        # ── Gaze toggle button ─────────────────────────────────────────────
        btn_row = tk.Frame(inner, bg=config.BG)
        btn_row.pack(fill="x", padx=12, pady=(4, 2))

        gaze_label = "⏸  Pause Gaze Control" if controller.is_running() else "▶  Start Gaze Control"
        self._gaze_btn = AccentButton(btn_row, text=gaze_label,
                                      command=self._on_toggle, width=22)
        self._gaze_btn.pack(side="left")

        # Warning
        self._warn_var = tk.StringVar(value="")
        tk.Label(inner, textvariable=self._warn_var, bg=config.BG,
                 fg=config.YELLOW, font=config.FONT_SMALL,
                 wraplength=500).pack(padx=12, pady=(2, 4))

    # ── Countdown dialog ───────────────────────────────────────────────────

    def _build_countdown_overlay(self):
        self._cd_dialog = None
        self._cd_var = None
        self._cd_status_var = None
        self._cd_status_lbl = None
        self._cd_num_lbl = None

    def _start_countdown(self):
        if self._countdown_id is not None:
            return
        root = self._get_root()
        uid = root.current_user_id if root else None
        sett = get_settings(uid) if uid else None
        try:
            timeout = int(sett["face_timeout"]) if sett else _DEFAULT_FACE_TIMEOUT
        except Exception:
            timeout = _DEFAULT_FACE_TIMEOUT
        if timeout <= 0:
            return
        self._countdown_remaining = timeout
        self._verifying = False
        self._open_cd_dialog(root)
        self._tick_countdown()

    def _open_cd_dialog(self, root):
        if self._cd_dialog and self._cd_dialog.winfo_exists():
            return
        dlg = tk.Toplevel(root, bg=config.BG)
        dlg.title("Face Not Detected")
        dlg.resizable(False, False)
        dlg.attributes("-topmost", True)
        dlg.protocol("WM_DELETE_WINDOW", self._cancel_countdown)

        w, h = 560, 420
        sw = dlg.winfo_screenwidth()
        sh = dlg.winfo_screenheight()
        dlg.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")

        tk.Label(dlg, text="⚠  Face Not Detected",
                 bg=config.BG, fg=config.YELLOW,
                 font=("Segoe UI", config._s(22), "bold")).pack(pady=(36, 10))

        tk.Label(dlg,
                 text="Please return your face to the camera.",
                 bg=config.BG, fg=config.FG,
                 font=("Segoe UI", config._s(14)), justify="center").pack()

        # Status line — changes when face returns
        self._cd_status_var = tk.StringVar(value="Auto-logout in:")
        self._cd_status_lbl = tk.Label(dlg, textvariable=self._cd_status_var,
                                        bg=config.BG, fg=config.FG2,
                                        font=("Segoe UI", config._s(13)))
        self._cd_status_lbl.pack(pady=(8, 0))

        self._cd_var = tk.StringVar(value=str(self._countdown_remaining))
        self._cd_num_lbl = tk.Label(dlg, textvariable=self._cd_var,
                                     bg=config.BG, fg=config.RED,
                                     font=("Segoe UI", config._s(64), "bold"))
        self._cd_num_lbl.pack(pady=6)

        tk.Label(dlg, text="seconds",
                 bg=config.BG, fg=config.FG2,
                 font=("Segoe UI", config._s(14))).pack()

        from eyeremote.ui.widgets import AccentButton, GhostButton
        btn_row = tk.Frame(dlg, bg=config.BG)
        btn_row.pack(pady=(24, 0))
        AccentButton(btn_row, text="Stay Logged In", padx=24, pady=12,
                     command=self._cancel_countdown).pack(side="left", padx=10)
        GhostButton(btn_row, text="Logout Now", padx=24, pady=12,
                    command=self._do_logout).pack(side="left", padx=10)

        self._cd_dialog = dlg

    def _tick_countdown(self):
        if self._verifying:
            # Pause ticking while identity check runs
            self._countdown_id = self.after(500, self._tick_countdown)
            return
        if self._countdown_remaining <= 0:
            self._do_logout()
            return
        if self._cd_var is not None:
            self._cd_var.set(str(self._countdown_remaining))
        self._countdown_remaining -= 1
        self._countdown_id = self.after(1000, self._tick_countdown)

    def _cancel_countdown(self):
        if self._countdown_id is not None:
            self.after_cancel(self._countdown_id)
            self._countdown_id = None
        if self._cd_dialog and self._cd_dialog.winfo_exists():
            self._cd_dialog.destroy()
        self._cd_dialog = None
        self._cd_var = None
        self._cd_status_var = None
        self._cd_status_lbl = None
        self._cd_num_lbl = None
        self._verifying = False

    def _do_logout(self):
        self._cancel_countdown()
        root = self._get_root()
        if root:
            controller.stop()
            root.current_user_id = None
            root.navigate("entry")

    def _verify_returning_face(self):
        """Called when face_detected fires while countdown is active.
        Grabs a fresh camera frame and compares against the current user's
        stored face embedding in the database.
        """
        if self._verifying or self._countdown_id is None:
            return
        self._verifying = True
        if self._cd_status_var:
            self._cd_status_var.set("Verifying identity…")
        if self._cd_num_lbl:
            self._cd_num_lbl.config(fg=config.YELLOW)

        root = self._get_root()
        current_uid = root.current_user_id if root else None

        frame = self._last_frame
        if frame is None:
            self._verifying = False
            return

        def _run():
            matched_id = None
            face_found = False
            try:
                from eyeremote.face_auth import get_face_embedding, blob_to_embedding
                import numpy as np
                import time

                if current_uid is not None:
                    user_row = get_user(current_uid)
                    if user_row and user_row["face_embedding"]:
                        stored_emb = blob_to_embedding(user_row["face_embedding"])

                        # Retry up to 5 times (0.3s apart) to let dlib detect the face
                        for attempt in range(5):
                            f = self._last_frame
                            if f is not None:
                                query_emb = get_face_embedding(f)
                                if query_emb is not None:
                                    face_found = True
                                    dist = float(np.linalg.norm(query_emb - stored_emb))
                                    if dist <= config.FACE_DISTANCE_THRESHOLD:
                                        matched_id = current_uid
                                    break  # face detected — result is definitive
                            time.sleep(0.3)

                        # If dlib never found a face across all retries,
                        # don't logout — just cancel countdown (MediaPipe confirmed face)
                        if not face_found:
                            matched_id = current_uid  # trust MediaPipe
            except Exception as e:
                print(f"[home] verify face: {e}")
                matched_id = current_uid  # on error, trust pipeline
            self.after(0, lambda: self._on_verify_result(matched_id, current_uid))

        threading.Thread(target=_run, daemon=True).start()

    def _on_verify_result(self, matched_id, current_uid):
        if not self._alive():
            return
        self._verifying = False
        if matched_id is not None and matched_id == current_uid:
            # Same user — welcome back, cancel logout
            name = ""
            try:
                u = get_user(current_uid)
                name = f", {u['name']}" if u else ""
            except Exception:
                pass
            self._cancel_countdown()
            notification.toast(f"Welcome back{name}! 👋", "success")
        else:
            # Unknown or different user — logout immediately
            if self._cd_status_var:
                self._cd_status_var.set("Unknown user detected — logging out…")
            if self._cd_var:
                self._cd_var.set("")
            if self._cd_num_lbl:
                self._cd_num_lbl.config(fg=config.RED)
            self.after(1500, self._do_logout)

    # ── Helpers ────────────────────────────────────────────────────────────

    def _make_section(self, parent, title: str, side="top",
                      padx=(0, 0), pady=(0, 0)) -> tk.Frame:
        outer = tk.Frame(parent, bg=config.BG2, padx=10, pady=6)
        outer.pack(side=side, anchor="nw", fill="both", expand=True,
                   padx=padx, pady=pady)
        tk.Label(outer, text=title, bg=config.BG2, fg=config.ACCENT,
                 font=("Segoe UI", config._s(9), "bold")).pack(anchor="w", pady=(0, 6))
        return outer

    def _divider(self, parent):
        tk.Frame(parent, bg=config.BG2, height=1).pack(fill="x", padx=10, pady=4)

    def _row(self, parent, label: str, value: str):
        row = tk.Frame(parent, bg=config.BG2)
        row.pack(fill="x", pady=1)
        tk.Label(row, text=label + ":", bg=config.BG2, fg=config.FG2,
                 font=config.FONT_SMALL, width=9, anchor="w").pack(side="left")
        tk.Label(row, text=value, bg=config.BG2, fg=config.FG,
                 font=config.FONT_SMALL, anchor="w").pack(side="left")

    def _oval_kv(self, parent, label: str):
        """Row with a coloured oval indicator + text label. Returns (label_widget, oval_id, canvas)."""
        row = tk.Frame(parent, bg=config.BG2)
        row.pack(fill="x", pady=1)
        tk.Label(row, text=label + ":", bg=config.BG2, fg=config.FG2,
                 font=config.FONT_SMALL, width=9, anchor="w").pack(side="left")
        cv = tk.Canvas(row, width=28, height=16, bg=config.BG2, highlightthickness=0)
        cv.pack(side="left", padx=(0, 4))
        oval = cv.create_oval(2, 2, 26, 14, fill="#555555", outline="")
        lbl = tk.Label(row, text="—", bg=config.BG2, fg=config.FG2, font=config.FONT_SMALL)
        lbl.pack(side="left")
        return lbl, oval, cv

    def _kv(self, parent, label: str, init="—") -> tk.Label:
        row = tk.Frame(parent, bg=config.BG2)
        row.pack(fill="x", pady=1)
        tk.Label(row, text=label + ":", bg=config.BG2, fg=config.FG2,
                 font=config.FONT_SMALL, width=9, anchor="w").pack(side="left")
        val = tk.Label(row, text=init, bg=config.BG2, fg=config.ACCENT,
                       font=config.FONT_SMALL, anchor="w")
        val.pack(side="left")
        return val

    def _get_root(self):
        w = self.master
        while w and not hasattr(w, "current_user_id"):
            w = getattr(w, "master", None)
        return w

    # ── Camera frames ──────────────────────────────────────────────────────

    def on_camera_frame(self, frame) -> None:
        if not self._alive():
            return
        import cv2
        from eyeremote.ui.face_guide import apply_face_guide
        self._last_frame = frame
        try:
            guided, _, _ = apply_face_guide(frame, self._st_face)
            h, w = guided.shape[:2]
            tw, th = config._s(240), config._s(180)
            scale = min(tw / w, th / h)
            nw, nh = int(w * scale), int(h * scale)
            rgb = cv2.cvtColor(cv2.resize(guided, (nw, nh)), cv2.COLOR_BGR2RGB)
            img = ImageTk.PhotoImage(Image.fromarray(rgb))
            self._cam_label.configure(image=img, width=nw, height=nh)
            self._cam_label.image = img
        except Exception:
            pass

    # ── Event subscriptions ────────────────────────────────────────────────

    def _subscribe_events(self):
        bus = controller.bus
        bus.on("fps_update",       self._on_fps,           threadsafe=True)
        bus.on("face_detected",    self._on_face_detected, threadsafe=True)
        bus.on("face_lost",        self._on_face_lost_ev,  threadsafe=True)
        bus.on("blink_raw",        self._on_blink,         threadsafe=True)
        bus.on("pipeline_started", self._on_started,       threadsafe=True)
        bus.on("pipeline_stopped", self._on_stopped,       threadsafe=True)
        bus.on("head_pose",        self._on_head_pose,     threadsafe=True)
        bus.on("head_distance",    self._on_head_distance, threadsafe=True)
        bus.on("lighting",         self._on_lighting,      threadsafe=True)

    def _unsubscribe_events(self):
        bus = controller.bus
        bus.off("fps_update",       self._on_fps)
        bus.off("face_detected",    self._on_face_detected)
        bus.off("face_lost",        self._on_face_lost_ev)
        bus.off("blink_raw",        self._on_blink)
        bus.off("pipeline_started", self._on_started)
        bus.off("pipeline_stopped", self._on_stopped)
        bus.off("head_pose",        self._on_head_pose)
        bus.off("head_distance",    self._on_head_distance)
        bus.off("lighting",         self._on_lighting)

    def _alive(self) -> bool:
        try:
            return self.winfo_exists()
        except Exception:
            return False

    # ── Event handlers ─────────────────────────────────────────────────────

    def _on_fps(self, fps: float) -> None:
        if not self._alive(): return
        self._st_fps = fps
        colour = config.ACCENT if fps >= 15 else "#ff9800" if fps >= 8 else "#f44336"
        self._fps_val.config(text=f"{fps:.0f}", fg=colour)
        self._update_status()

    def _on_face_detected(self) -> None:
        if not self._alive(): return
        self._face_canvas.itemconfig(self._face_oval, fill=config.GREEN)
        self._face_val.config(text="Detected", fg=config.GREEN)
        self._st_face = True
        self._warn_var.set("")
        self._update_status()
        if self._countdown_id is not None:
            # Face returned while countdown was running — verify identity
            self._verify_returning_face()
        else:
            self._cancel_countdown()

    def _on_face_lost_ev(self) -> None:
        if not self._alive(): return
        self._face_canvas.itemconfig(self._face_oval, fill=config.RED)
        self._face_val.config(text="Not found", fg=config.RED)
        self._st_face = False
        self._warn_var.set("⚠ Face not detected — check lighting and camera angle.")
        self._update_status()
        # Countdown is started by MainScreen._on_face_lost (works from any panel)

    def _on_blink(self, is_blink: bool) -> None:
        if not self._alive(): return
        self._eye_val.config(
            text="Blinking" if is_blink else "Open",
            fg=config.YELLOW if is_blink else config.GREEN,
        )

    def _sync_initial_status(self) -> None:
        """Sync face/fps status from controller on panel load (pipeline may already be running)."""
        if not self._alive():
            return
        if controller.is_running():
            status = controller.get_status()
            if not status.get("face_lost", True):
                self._on_face_detected()
            self._gaze_btn.configure(text="⏸  Pause Gaze Control")
        else:
            self._gaze_btn.configure(text="▶  Start Gaze Control")

    def _on_started(self) -> None:
        if not self._alive(): return
        self._gaze_btn.configure(text="⏸  Pause Gaze Control")
        # Reset face status — pipeline will update it on first detection
        self._face_canvas.itemconfig(self._face_oval, fill="#555555")
        self._face_val.config(text="Detecting…", fg=config.FG2)
        self._st_face = False

    def _on_stopped(self) -> None:
        if not self._alive(): return
        self._face_canvas.itemconfig(self._face_oval, fill="#555555")
        self._face_val.config(text="—", fg=config.FG2)
        self._fps_val.config(text="—", fg=config.FG2)
        self._eye_val.config(text="—", fg=config.FG2)
        self._yaw_val.config(text="—", fg=config.FG2)
        self._pitch_val.config(text="—", fg=config.FG2)
        self._roll_val.config(text="—", fg=config.FG2)
        self._dist_val.config(text="—", fg=config.FG2)
        self._st_dist = 0.0
        self._st_roll = 0.0
        self._st_yaw = 0.0
        self._st_pitch = 0.0
        self._light_canvas.itemconfig(self._light_oval, fill="#555555")
        self._light_label.config(text="—", fg=config.FG2)
        self._status_oval_canvas.itemconfig(self._status_oval, fill="#555555")
        self._status_val.config(text="Not running", fg=config.FG2)
        self._st_face = False
        self._st_light = 0.0
        self._st_fps = 0.0
        self._cancel_countdown()
        self._gaze_btn.configure(text="▶  Start Gaze Control")
        self._warn_var.set("")

    def _on_head_pose(self, yaw: float, pitch: float, roll: float) -> None:
        if not self._alive(): return
        self._yaw_val.config(text=f"{yaw:+.1f}°",
                             fg=config.GREEN if abs(yaw)   <= 15 else config.RED)
        self._pitch_val.config(text=f"{pitch:+.1f}°",
                               fg=config.GREEN if abs(pitch) <= 15 else config.RED)
        self._roll_val.config(text=f"{roll:+.1f}°",
                              fg=config.GREEN if abs(roll)  <= 10 else config.RED)
        self._st_yaw = yaw
        self._st_pitch = pitch
        self._st_roll = roll
        self._update_status()

    def _on_head_distance(self, cm: float) -> None:
        if not self._alive(): return
        self._st_dist = cm
        if 30 <= cm <= 40:
            colour, hint = "#4caf50", f"{cm:.0f} cm"
        elif cm < 30:
            colour, hint = "#f44336", f"{cm:.0f} cm  (too close)"
        else:
            colour, hint = "#ff9800", f"{cm:.0f} cm  (too far)"
        self._dist_val.config(text=hint, fg=colour)
        self._update_status()

    def _on_lighting(self, brightness: float) -> None:
        if not self._alive(): return
        b = int(brightness)
        if b >= 160:
            colour, label = "#4caf50", "Good"
        elif b >= 80:
            colour, label = "#ff9800", "Dim"
        else:
            colour, label = "#f44336", "Dark"
        self._light_canvas.itemconfig(self._light_oval, fill=colour)
        self._light_label.config(text=label, fg=colour)
        self._st_light = float(b)
        self._update_status()

    def _update_status(self) -> None:
        if not self._alive(): return
        issues = []
        critical = []
        if not self._st_face:
            critical.append("no face")
        if self._st_light < 80:
            critical.append("too dark")
        elif self._st_light < 160:
            issues.append("dim light")
        if self._st_fps > 0 and self._st_fps < 8:
            critical.append("low FPS")
        elif self._st_fps > 0 and self._st_fps < 15:
            issues.append("slow FPS")
        if abs(self._st_yaw) > 15:
            issues.append("head turned")
        if abs(self._st_pitch) > 15:
            issues.append("head tilted")
        if abs(self._st_roll) > 10:
            issues.append("head rolled")
        if self._st_dist > 0 and self._st_dist < 30:
            issues.append("too close")
        elif self._st_dist > 40:
            issues.append("too far")

        all_issues = critical + issues
        if not controller.is_running():
            colour, text = "#555555", "Not running"
        elif critical:
            colour, text = "#f44336", "Poor — " + ", ".join(all_issues)
        elif issues:
            colour, text = "#ff9800", "Fair — " + ", ".join(issues)
        else:
            colour, text = "#4caf50", "Ready"

        self._status_oval_canvas.itemconfig(self._status_oval, fill=colour)
        self._status_val.config(text=text, fg=colour)

    def _on_toggle(self):
        if self._toggle_gaze:
            self._toggle_gaze()

    def destroy(self):
        self._cancel_countdown()
        self._unsubscribe_events()
        super().destroy()
