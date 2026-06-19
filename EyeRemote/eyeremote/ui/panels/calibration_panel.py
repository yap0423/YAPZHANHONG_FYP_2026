"""
Screen 7 — Calibration Panel (inside main page content area).
Adaptive calibration only — incremental retraining if model already exists.
"""

import threading
import tkinter as tk
from typing import Callable, Optional

import numpy as np
import pyautogui

from eyeremote.core.gaze import GazeEstimator
from eyeremote.core.calibration.adaptive import run_adaptive_calibration, run_accuracy_test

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
        return "Not tested"
    if deg < 1.0:
        return f"✓ Good  ({deg:.2f}° avg error)"
    if deg < 2.0:
        return f"⚠ Fair  ({deg:.2f}° avg error)"
    return f"✗ Poor  ({deg:.2f}° avg error) — try recalibrating"


def _accuracy_colour(deg: Optional[float]) -> str:
    if deg is None:
        return config.FG2
    if deg < 1.0:
        return "#4caf50"   # green
    if deg < 2.0:
        return "#ff9800"   # orange
    return "#f44336"       # red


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

        # Last saved accuracy + date from DB
        last_accuracy = None
        last_accuracy_date = None
        if already and uid:
            row = get_calibration(uid)
            if row:
                last_accuracy = row["accuracy_px"]
                last_accuracy_date = row["accuracy_date"]

        # ── Centre everything ──────────────────────────────────────────────
        centre = tk.Frame(self, bg=config.BG)
        centre.place(relx=0.5, rely=0.5, anchor="center")
        self.bind("<Configure>",
                  lambda e: centre.place(relx=0.5, rely=0.5, anchor="center"))

        tk.Label(centre, text="Calibration", bg=config.BG, fg=config.ACCENT,
                 font=config.FONT_HEADER).pack(pady=(0, 16))

        if already and has_data:
            btn_label = "Improve Model"
            steps = [
                "✓  Your existing model will be updated",
                "✓  30 new points collected across the screen",
                "✓  All previous data kept — accuracy improves over time",
            ]
        else:
            btn_label = "Start Calibration"
            steps = [
                "①  9 fixed anchor points  (bootstrap)",
                "②  30 random points across the screen",
                "③  Model trains automatically when done",
            ]

        for s in steps:
            tk.Label(centre, text=s, bg=config.BG, fg=config.FG,
                     font=config.FONT_BODY, justify="left").pack(anchor="w", pady=2)

        tk.Label(centre, text="Keep your head still and follow each dot with your eyes.",
                 bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(pady=(12, 4))

        tk.Label(centre, text="Sit 50–70 cm from the screen  ·  Press Esc to stop early",
                 bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(pady=(0, 16))

        self._status_var = tk.StringVar(value="")
        tk.Label(centre, textvariable=self._status_var, bg=config.BG,
                 fg=config.ACCENT, font=config.FONT_BODY).pack(pady=(0, 12))

        AccentButton(centre, text=btn_label, command=self._start,
                     padx=32, pady=14).pack()

        # ── Accuracy section (only if calibration exists) ──────────────────
        if already:
            tk.Frame(centre, bg=config.BTN_BG, height=1).pack(fill="x", pady=(20, 8))

            tk.Label(centre, text="Accuracy Test", bg=config.BG, fg=config.ACCENT,
                     font=config.FONT_BODY).pack()

            self._accuracy_var = tk.StringVar(value=_accuracy_label(last_accuracy))
            self._accuracy_lbl = tk.Label(
                centre, textvariable=self._accuracy_var,
                bg=config.BG, fg=_accuracy_colour(last_accuracy),
                font=config.FONT_SMALL,
            )
            self._accuracy_lbl.pack(pady=(4, 2))

            # Last tested date
            date_str = _format_date(last_accuracy_date)
            self._acc_date_var = tk.StringVar(value=date_str)
            tk.Label(centre, textvariable=self._acc_date_var,
                     bg=config.BG, fg=config.FG2,
                     font=config.FONT_SMALL).pack(pady=(0, 8))

            GhostButton(centre, text="🎯  Test Accuracy", command=self._test_accuracy,
                        padx=20, pady=8).pack()

    def _start(self):
        if self._running:
            return
        root = self._get_root()
        uid = root.current_user_id if root else None
        if uid is None:
            return
        controller.stop()
        ms = getattr(root, "current_frame", None)  # MainScreen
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

            existing_X, existing_y = None, None
            session_num = 0
            if has_calibration(user_id):
                row = get_calibration(user_id)
                try:
                    gaze.load_model(row["model_path"])
                except Exception:
                    pass
                existing_X, existing_y = _load_train_data(user_id)
                session_num = (row["points_used"] or 0) // 30

            # First session = 10 points, subsequent sessions = 50
            # New user: 10 adaptive points (bootstrap already provides 50)
            # Returning user: 50 adaptive points
            n_pts = 10 if existing_X is None or len(existing_X) == 0 else 50
            X, y, dots_shown = run_adaptive_calibration(
                gaze,
                num_random_points=n_pts,
                retrain_every=10,
                show_predictions=False,
                camera_index=config.CAMERA_INDEX,
                existing_X=existing_X,
                existing_y=existing_y,
            )

            if len(X) == 0:
                controller.estimator_locked = False
                self._running = False
                self.after(0, lambda: self._done(False))
                return

            model_path = config.MODELS_DIR / f"user_{user_id}.pkl"
            gaze.save_model(str(model_path))
            _save_train_data(user_id, X, y)

            sw, sh = pyautogui.size()
            save_calibration(user_id, str(model_path), sw, sh,
                             points_used=dots_shown)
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

    def _skip(self):
        if self._on_done:
            self._on_done()
