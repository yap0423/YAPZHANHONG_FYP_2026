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
from eyeremote.core.calibration.common import run_accuracy_test

from eyeremote import config
from eyeremote.database import save_calibration, save_accuracy, add_user, has_calibration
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

        # ── Centre card ────────────────────────────────────────────────────
        outer = tk.Frame(self, bg=config.BG)
        outer.place(relx=0.5, rely=0.5, anchor="center")
        self.bind("<Configure>",
                  lambda e: outer.place(relx=0.5, rely=0.5, anchor="center"))

        # Title
        tk.Label(outer, text="Eye Tracker Setup",
                 bg=config.BG, fg=config.ACCENT,
                 font=("Segoe UI", 20, "bold")).pack(pady=(0, 6))

        tk.Label(outer,
                 text="Follow the dots on screen to train your gaze model.",
                 bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(pady=(0, 20))

        # Info card
        card = tk.Frame(outer, bg=config.BG2, padx=24, pady=18)
        card.pack(fill="x", pady=(0, 20))

        tk.Label(card, text="What to expect",
                 bg=config.BG2, fg=config.ACCENT,
                 font=config.FONT_BODY).pack(anchor="w", pady=(0, 10))

        steps = [
            ("49 dots", "arranged in a 7×7 grid across your screen"),
            ("Keep still", "look at each dot while it pulses"),
            ("Auto-train", "model is saved automatically when done"),
        ]
        for title, desc in steps:
            row = tk.Frame(card, bg=config.BG2)
            row.pack(anchor="w", pady=3)
            tk.Label(row, text=title, bg=config.BG2, fg=config.FG,
                     font=("Segoe UI", 12, "bold"), width=10,
                     anchor="w").pack(side="left")
            tk.Label(row, text=desc, bg=config.BG2, fg=config.FG2,
                     font=config.FONT_SMALL).pack(side="left")

        # Tips
        tk.Label(outer,
                 text="Sit 30–40 cm from the screen  ·  Press Esc to cancel",
                 bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(pady=(0, 20))

        # Status
        self._status_var = tk.StringVar(value="")
        tk.Label(outer, textvariable=self._status_var,
                 bg=config.BG, fg=config.ACCENT,
                 font=config.FONT_SMALL).pack(pady=(0, 12))

        # Buttons
        btn_row = tk.Frame(outer, bg=config.BG)
        btn_row.pack()

        AccentButton(btn_row, text="Start Calibration",
                     command=self._start_calibration,
                     padx=40, pady=16).pack(side="left", padx=(0, 12))

        if not self._first_time:
            GhostButton(btn_row, text="Back",
                        command=lambda: self.master.navigate("main"),
                        padx=24, pady=16).pack(side="left")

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

            # 7×7 grid bootstrap for new user registration
            from eyeremote.core.calibration.grid_calibration import run_grid_calibration
            feats, targs = run_grid_calibration(gaze, camera_index=config.CAMERA_INDEX)
            X, y, dots_shown = feats, targs, 49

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
