"""
Calibration screen — adaptive calibration only.

First time  : 9-point bootstrap → 60 blue-noise random points.
Subsequent  : load existing model + training data, add 60 new random points,
              retrain on the full accumulated dataset (incremental).
"""

import threading
import tkinter as tk
from tkinter import messagebox
from pathlib import Path
from typing import Optional

import numpy as np
import pyautogui

from eyeremote.core.gaze import GazeEstimator
from eyeremote.core.calibration.adaptive import run_adaptive_calibration, run_accuracy_test
from eyeremote.core.filters import KalmanSmoother, make_kalman

from eyeremote import config
from eyeremote.database import save_calibration, save_accuracy, has_calibration, get_calibration, add_user
from eyeremote.ui.widgets import TitleBar, AccentButton, GhostButton
from eyeremote.gaze_controller import controller


def _train_data_path(user_id: int) -> Path:
    return config.TRAIN_DATA_DIR / f"user_{user_id}.npz"


def _load_train_data(user_id: int):
    """Return (X, y) arrays from disk, or (None, None) if not present."""
    p = _train_data_path(user_id)
    if p.exists():
        d = np.load(str(p))
        return d["X"], d["y"]
    return None, None


def _save_train_data(user_id: int, X: np.ndarray, y: np.ndarray) -> None:
    np.savez(str(_train_data_path(user_id)), X=X, y=y)


def _tune_path(user_id: int) -> Path:
    return config.TUNE_DIR / f"user_{user_id}.npz"


def save_tune_data(user_id: int, cov: np.ndarray) -> None:
    """Save tuned Kalman measurementNoiseCov to disk."""
    np.savez(str(_tune_path(user_id)), cov=cov)


def load_tune_data(user_id: int) -> Optional[np.ndarray]:
    """Load tuned Kalman measurementNoiseCov from disk, or None if not present."""
    p = _tune_path(user_id)
    if p.exists():
        return np.load(str(p))["cov"]
    return None


class CalibrationScreen(tk.Frame):
    def __init__(self, master, first_time: bool = False, on_done=None, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._first_time = first_time
        self._on_done_cb = on_done
        self._calib_running = False
        self._build_ui()

    # ── UI ─────────────────────────────────────────────────────────────────

    def _build_ui(self):
        TitleBar(self, title="Calibration").pack(fill="x")

        uid = self._get_uid()
        already = has_calibration(uid) if uid else False
        has_data = _train_data_path(uid).exists() if uid else False

        heading = (
            "Welcome! Let's calibrate the eye tracker."
            if self._first_time
            else "Recalibrate — Improve Your Model"
        )
        tk.Label(self, text=heading, bg=config.BG, fg=config.FG,
                 font=config.FONT_HEADER, wraplength=400).pack(pady=(20, 6))

        if already and has_data:
            info = (
                "Your existing model will be loaded and improved with new\n"
                "calibration data. All previous samples are kept.\n\n"
                "Follow the dots: keep still and focus on each one."
            )
        else:
            info = (
                "No model found. A full calibration will be run:\n"
                "  1. 9 fixed points (bootstrap)\n"
                "  2. 60 random points spread across the screen\n\n"
                "Follow the dots: keep still and focus on each one."
            )
        tk.Label(self, text=info, bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL, justify="left",
                 wraplength=400).pack(padx=30, pady=8)

        self._status_var = tk.StringVar(value="")
        tk.Label(self, textvariable=self._status_var,
                 bg=config.BG, fg=config.ACCENT,
                 font=config.FONT_SMALL).pack(pady=6)

        btn_frame = tk.Frame(self, bg=config.BG)
        btn_frame.pack(pady=16)

        lbl = "Improve Model" if (already and has_data) else "Start Calibration"
        AccentButton(btn_frame, text=lbl,
                     command=self._start_calibration).pack(side="left", padx=8)

        if not self._first_time:
            GhostButton(btn_frame, text="Back",
                        command=lambda: self.master.navigate("main")).pack(
                side="left", padx=8)

        tk.Label(
            self,
            text="Tip: Sit ~50–70 cm from the camera.\n"
                 "Press Esc during calibration to stop early.",
            bg=config.BG, fg=config.FG2, font=config.FONT_SMALL,
            justify="center",
        ).pack(pady=(12, 0))

    # ── Calibration flow ───────────────────────────────────────────────────

    def _get_uid(self):
        return getattr(self.master, "current_user_id", None)

    def _start_calibration(self):
        if self._calib_running:
            return

        uid = self._get_uid()
        pending = getattr(self.master, "pending_user", None)

        # Must have either an existing user or a pending new user
        if uid is None and not pending:
            messagebox.showerror("Error", "No user selected.", parent=self.master)
            return

        self._status_var.set("Hiding window — calibration starting…")
        self.update()

        controller.stop()
        self.master.withdraw()

        self._calib_running = True
        threading.Thread(
            target=self._run_calibration,
            args=(uid, pending),
            daemon=True,
        ).start()

    def _run_calibration(self, user_id: int, pending: dict):
        try:
            # Reuse the controller's single GazeEstimator (single FaceLandmarker).
            # Creating a second GazeEstimator simultaneously crashes MediaPipe's XNNPACK.
            if controller._estimator is None:
                controller._estimator = GazeEstimator(model_name=controller.model_type)
            gaze = controller._estimator
            controller.estimator_locked = True  # pause UI blink threads

            # Load existing model + training data if available
            existing_X, existing_y = None, None
            session_num = 0
            if user_id and has_calibration(user_id):
                row = get_calibration(user_id)
                try:
                    gaze.load_model(row["model_path"])
                except Exception:
                    pass
                existing_X, existing_y = _load_train_data(user_id)
                session_num = (row["points_used"] or 0) // 30

            # Run adaptive calibration (first session = 10 points, subsequent = 50)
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
                self._calib_running = False
                self.master.after(0, lambda: self._on_done(False, None))
                return

            # Calibration succeeded — commit new user to DB if pending
            if pending and user_id is None:
                user_id = add_user(pending["name"], pending["embedding"])

            # Save model
            model_path = config.MODELS_DIR / f"user_{user_id}.pkl"
            gaze.save_model(str(model_path))
            _save_train_data(user_id, X, y)

            # Tune Kalman filter noise
            if controller.smoother_type in ("kalman", "kalman_ema"):
                try:
                    smoother = KalmanSmoother(make_kalman())
                    smoother.tune(gaze, camera_index=config.CAMERA_INDEX)
                    save_tune_data(user_id, smoother.kf.measurementNoiseCov)
                except Exception as e:
                    print(f"[calibration] tune() skipped: {e}")

            # Auto accuracy test after calibration
            accuracy = run_accuracy_test(gaze, camera_index=config.CAMERA_INDEX)

            sw, sh = pyautogui.size()
            save_calibration(user_id, str(model_path), sw, sh,
                             points_used=dots_shown, accuracy_px=accuracy)
            success = True
        except Exception as e:
            import traceback
            err_msg = traceback.format_exc()
            print(f"[calibration] Error: {err_msg}")
            self._error_msg = str(e)
            user_id = None
            success = False

        controller.estimator_locked = False
        self._calib_running = False
        self.master.after(0, lambda: self._on_done(success, user_id))

    def _on_done(self, success: bool, user_id):
        self.master.deiconify()
        if success:
            self.master.current_user_id = user_id
            self.master.pending_user = None
            self._status_var.set("Calibration complete!")
            if self._on_done_cb:
                self._on_done_cb()
            else:
                self.master.navigate("main")
        else:
            # Calibration cancelled — pending_user was never saved, nothing to roll back
            self.master.pending_user = None
            self.master.current_user_id = None
            self._status_var.set("Calibration was cancelled or failed.")
            err = getattr(self, "_error_msg", "")
            detail = f"\n\nError: {err}" if err else ""
            messagebox.showwarning(
                "Calibration",
                f"Calibration was cancelled or did not collect enough data.\n"
                f"Please register again.{detail}",
                parent=self.master,
            )
            if self._first_time:
                self.master.navigate("entry")

    def _skip(self):
        if self._on_done_cb:
            self._on_done_cb()
        else:
            self.master.navigate("main")
