"""
Calibration Panel — shown inside the main page content area for existing users.
New users go through CalibrationScreen instead.
"""

import threading
import tkinter as tk
from typing import Callable, Optional

import numpy as np
import pyautogui

from eyeremote.core.gaze import GazeEstimator
from eyeremote.core.calibration.common import run_accuracy_test

from eyeremote import config, notification
from eyeremote.database import save_calibration, save_accuracy, has_calibration, get_calibration
from eyeremote.gaze_controller import controller
from eyeremote.ui.widgets import AccentButton, GhostButton
from eyeremote.ui.calibration import _load_train_data, _save_train_data


def _format_date(iso: Optional[str]) -> str:
    if not iso:
        return "Never tested"
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(iso)
        return f"Last tested: {dt.strftime('%d %b %Y  %H:%M')}"
    except Exception:
        return "Never tested"


def _accuracy_label(deg: Optional[float]) -> str:
    if deg is None:
        return "Not tested yet"
    if deg < 1.0:
        return f"Good  ({deg:.2f}° avg error)"
    if deg < 2.0:
        return f"Fair  ({deg:.2f}° avg error)"
    return f"Poor  ({deg:.2f}° avg error)"


def _accuracy_colour(deg: Optional[float]) -> str:
    if deg is None:
        return config.FG2
    if deg < 1.0:
        return "#4caf50"
    if deg < 2.0:
        return "#ff9800"
    return "#f44336"


class CalibrationPanel(tk.Frame):
    def __init__(self, master, on_done: Optional[Callable] = None, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._on_done = on_done
        self._running = False
        self._build_ui()

    def _get_root(self):
        w = self.master
        while w and not hasattr(w, "current_user_id"):
            w = getattr(w, "master", None)
        return w

    def _build_ui(self):
        uid = self._get_root().current_user_id if self._get_root() else None
        already = has_calibration(uid) if uid else False
        has_data = (config.TRAIN_DATA_DIR / f"user_{uid}.npz").exists() if uid else False

        last_accuracy = None
        last_accuracy_date = None
        if already and uid:
            row = get_calibration(uid)
            if row:
                last_accuracy = row["accuracy_px"]
                last_accuracy_date = row["accuracy_date"]

        # ── Scrollable centre container ────────────────────────────────────
        centre = tk.Frame(self, bg=config.BG)
        centre.place(relx=0.5, rely=0.5, anchor="center")
        self.bind("<Configure>",
                  lambda e: centre.place(relx=0.5, rely=0.5, anchor="center"))

        # ── Page title ─────────────────────────────────────────────────────
        tk.Label(centre, text="Calibration",
                 bg=config.BG, fg=config.ACCENT,
                 font=("Segoe UI", 20, "bold")).pack(pady=(0, 4))

        tk.Label(centre,
                 text="Boost edge/corner accuracy, or fully recalibrate if accuracy is poor.",
                 bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(pady=(0, 20))

        # ── Status label ───────────────────────────────────────────────────
        self._status_var = tk.StringVar(value="")
        tk.Label(centre, textvariable=self._status_var,
                 bg=config.BG, fg=config.ACCENT,
                 font=config.FONT_SMALL).pack(pady=(0, 8))

        if already and has_data:
            self._build_boost_ui(centre)
        else:
            self._build_new_user_ui(centre)

        # ── Accuracy section ───────────────────────────────────────────────
        if already:
            tk.Frame(centre, bg=config.BTN_BG, height=1).pack(fill="x", pady=(24, 16))
            self._build_accuracy_ui(centre, last_accuracy, last_accuracy_date)

    def _build_new_user_ui(self, parent):
        info_frame = tk.Frame(parent, bg=config.BG2, padx=20, pady=16)
        info_frame.pack(fill="x", pady=(0, 20))

        tk.Label(info_frame, text="First-Time Setup",
                 bg=config.BG2, fg=config.ACCENT,
                 font=config.FONT_BODY).pack(anchor="w", pady=(0, 8))

        for step in ("49 calibration points across a 7×7 grid",
                     "Model trains automatically when done",
                     "Keep your head still — follow each dot"):
            row = tk.Frame(info_frame, bg=config.BG2)
            row.pack(anchor="w", pady=2)
            tk.Label(row, text="›", bg=config.BG2, fg=config.ACCENT,
                     font=config.FONT_BODY).pack(side="left", padx=(0, 8))
            tk.Label(row, text=step, bg=config.BG2, fg=config.FG,
                     font=config.FONT_BODY).pack(side="left")

        tk.Label(parent,
                 text="Sit 30–40 cm from the screen  ·  Press Esc to cancel",
                 bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(pady=(0, 16))

        AccentButton(parent, text="Start Calibration",
                     command=self._start,
                     padx=40, pady=16).pack()

    def _build_boost_ui(self, parent):
        tk.Label(parent, text="Boost Sessions",
                 bg=config.BG, fg=config.FG,
                 font=config.FONT_BODY).pack(pady=(0, 4))

        tk.Label(parent,
                 text="Adds focused training points to your existing model.\n"
                      "Sit 30–40 cm from the screen  ·  Press Esc to cancel",
                 bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL, justify="center").pack(pady=(0, 16))

        boost_row = tk.Frame(parent, bg=config.BG)
        boost_row.pack(pady=(0, 20))

        GhostButton(boost_row, text="Edge",
                    command=lambda: self._start_boost("edge"),
                    padx=28, pady=12).pack(side="left", padx=6)
        GhostButton(boost_row, text="Corner",
                    command=lambda: self._start_boost("corner"),
                    padx=28, pady=12).pack(side="left", padx=6)

        tk.Frame(parent, bg=config.BTN_BG, height=1).pack(fill="x", pady=(0, 16))

        tk.Label(parent, text="Full Recalibration",
                 bg=config.BG, fg=config.FG,
                 font=config.FONT_BODY).pack(pady=(0, 4))

        tk.Label(parent,
                 text="Wipes the existing model and runs a fresh 7×7 grid.\n"
                      "Use this if accuracy is still poor after boosting.",
                 bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL, justify="center").pack(pady=(0, 12))

        AccentButton(parent, text="Recalibrate",
                     command=self._start,
                     padx=32, pady=14).pack()

    def _build_accuracy_ui(self, parent, last_accuracy, last_accuracy_date):
        tk.Label(parent, text="Accuracy Test",
                 bg=config.BG, fg=config.FG,
                 font=config.FONT_BODY).pack(pady=(0, 8))

        # Score badge
        score_frame = tk.Frame(parent, bg=config.BG2, padx=20, pady=12)
        score_frame.pack(fill="x", pady=(0, 8))

        self._accuracy_var = tk.StringVar(value=_accuracy_label(last_accuracy))
        self._accuracy_lbl = tk.Label(
            score_frame, textvariable=self._accuracy_var,
            bg=config.BG2, fg=_accuracy_colour(last_accuracy),
            font=("Segoe UI", 14, "bold"))
        self._accuracy_lbl.pack()

        date_str = _format_date(last_accuracy_date)
        self._acc_date_var = tk.StringVar(value=date_str)
        tk.Label(score_frame, textvariable=self._acc_date_var,
                 bg=config.BG2, fg=config.FG2,
                 font=config.FONT_SMALL).pack(pady=(4, 0))

        GhostButton(parent, text="Run Accuracy Test",
                    command=self._test_accuracy,
                    padx=32, pady=14).pack()

    # ── Actions ────────────────────────────────────────────────────────────

    def _start(self):
        if self._running:
            return
        root = self._get_root()
        uid = root.current_user_id if root else None
        if uid is None:
            return
        controller.stop()
        ms = getattr(root, "current_frame", None)
        if ms and hasattr(ms, "_stop_camera"):
            ms._stop_camera()
        if ms and hasattr(ms, "_home_panel_ref") and ms._home_panel_ref:
            ms._home_panel_ref._cancel_countdown()
        self._status_var.set("Preparing calibration…")
        self.update()
        root.withdraw()
        self._running = True
        threading.Thread(target=self._run_calib, args=(uid,), daemon=True).start()

    def _run_calib(self, user_id: int):
        try:
            if controller._estimator is None:
                controller._estimator = GazeEstimator(model_name=controller.model_type)
            gaze = controller._estimator
            controller.estimator_locked = True

            from eyeremote.core.calibration.grid_calibration import run_grid_calibration
            feats, targs = run_grid_calibration(gaze, camera_index=config.CAMERA_INDEX)
            X, y, dots_shown = feats, targs, 49

            if len(X) == 0:
                controller.estimator_locked = False
                self._running = False
                self.after(0, lambda: self._done(False))
                return

            model_path = config.MODELS_DIR / f"user_{user_id}.pkl"
            gaze.save_model(str(model_path))
            _save_train_data(user_id, X, y)

            sw, sh = pyautogui.size()
            save_calibration(user_id, str(model_path), sw, sh, points_used=dots_shown)
            ok = True
        except Exception as e:
            print(f"[calibration_panel] {e}")
            ok = False
        controller.estimator_locked = False
        self._running = False
        self.after(0, lambda: self._done(ok))

    def _done(self, ok: bool):
        root = self._get_root()
        if root:
            root.deiconify()
            ms = getattr(root, "current_frame", None)
            if ms and hasattr(ms, "_start_camera"):
                root.after(300, ms._start_camera)
        if ok:
            self._status_var.set("Calibration complete ✓")
            notification.toast("Model updated successfully.", "success")
            if self._on_done:
                self._on_done()
        else:
            self._status_var.set("Calibration cancelled or failed.")
            notification.toast("Calibration did not complete.", "warning")

    def _test_accuracy(self):
        if self._running:
            return
        root = self._get_root()
        uid = root.current_user_id if root else None
        if uid is None or not has_calibration(uid):
            return
        controller.stop()
        ms = getattr(root, "current_frame", None)
        if ms and hasattr(ms, "_stop_camera"):
            ms._stop_camera()
        if ms and hasattr(ms, "_home_panel_ref") and ms._home_panel_ref:
            ms._home_panel_ref._cancel_countdown()
        self._accuracy_var.set("Running test…")
        self._accuracy_lbl.config(fg=config.FG2)
        self.update()
        root.withdraw()
        self._running = True
        threading.Thread(target=self._run_test, args=(uid,), daemon=True).start()

    def _run_test(self, user_id: int):
        try:
            if controller._estimator is None:
                controller._estimator = GazeEstimator(model_name=controller.model_type)
            gaze = controller._estimator
            controller.estimator_locked = True
            row = get_calibration(user_id)
            gaze.load_model(row["model_path"])
            accuracy = run_accuracy_test(gaze, camera_index=config.CAMERA_INDEX)
            if accuracy is not None:
                save_accuracy(user_id, accuracy)
        except Exception as e:
            print(f"[calibration_panel] test_accuracy: {e}")
            accuracy = None
        controller.estimator_locked = False
        self._running = False
        self.after(0, lambda: self._test_done(accuracy))

    def _test_done(self, accuracy: Optional[float]):
        root = self._get_root()
        if root:
            root.deiconify()
            ms = getattr(root, "current_frame", None)
            if ms and hasattr(ms, "_start_camera"):
                root.after(300, ms._start_camera)
        if accuracy is not None:
            self._accuracy_var.set(_accuracy_label(accuracy))
            self._accuracy_lbl.config(fg=_accuracy_colour(accuracy))
            from datetime import datetime
            self._acc_date_var.set(f"Last tested: {datetime.now().strftime('%d %b %Y  %H:%M')}")
            notification.toast(f"Accuracy test done — {accuracy:.2f}° avg error", "success")
        else:
            self._accuracy_var.set("Test cancelled or failed.")
            self._accuracy_lbl.config(fg=config.FG2)
            notification.toast("Accuracy test did not complete.", "warning")

    def _start_boost(self, zone: str):
        if self._running:
            return
        root = self._get_root()
        uid = root.current_user_id if root else None
        if uid is None or not has_calibration(uid):
            return
        controller.stop()
        ms = getattr(root, "current_frame", None)
        if ms and hasattr(ms, "_stop_camera"):
            ms._stop_camera()
        if ms and hasattr(ms, "_home_panel_ref") and ms._home_panel_ref:
            ms._home_panel_ref._cancel_countdown()
        self._status_var.set(f"Preparing {zone} boost…")
        self.update()
        root.withdraw()
        self._running = True
        threading.Thread(target=self._run_boost, args=(uid, zone), daemon=True).start()

    def _run_boost(self, user_id: int, zone: str):
        from eyeremote.core.calibration.boost_calibration import run_boost_calibration
        try:
            if controller._estimator is None:
                controller._estimator = GazeEstimator(model_name=controller.model_type)
            gaze = controller._estimator
            controller.estimator_locked = True
            row = get_calibration(user_id)
            gaze.load_model(row["model_path"])
            existing_X, existing_y = _load_train_data(user_id)

            from eyeremote.shared_camera import shared_camera
            all_X, all_y = run_boost_calibration(
                gaze, zone, existing_X, existing_y,
                get_frame=shared_camera.get_frame,
            )

            if all_X is None:
                controller.estimator_locked = False
                self._running = False
                self.after(0, lambda: self._done(False))
                return

            sw, sh = pyautogui.size()
            model_path = config.MODELS_DIR / f"user_{user_id}.pkl"
            gaze.save_model(str(model_path))
            _save_train_data(user_id, all_X, all_y)
            save_calibration(user_id, str(model_path), sw, sh, points_used=len(all_X))
            ok = True
        except Exception as e:
            print(f"[calibration_panel] boost {zone}: {e}")
            ok = False
        controller.estimator_locked = False
        self._running = False
        self.after(0, lambda: self._done(ok))

    def _skip(self):
        if self._on_done:
            self._on_done()
