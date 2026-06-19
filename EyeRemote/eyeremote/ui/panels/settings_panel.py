"""
Screen 9 — Settings Panel (inside main page content area).
Gaze-friendly: all controls use DwellButton — no sliders, checkboxes or radio buttons.
"""

import threading
import tkinter as tk
from pathlib import Path

from eyeremote import config, notification
from eyeremote.database import (
    get_settings, update_settings, delete_user,
    get_calibration, save_calibration,
)
from eyeremote.gaze_controller import controller
from eyeremote.ui.widgets import DwellButton

_STEPPER_STEP = {
    "dwell":   0.1,
    "hover":   0.1,
    "timeout": 5,
}


class SettingsPanelInner(tk.Frame):
    def __init__(self, master, user_id=None, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._uid = user_id
        s = get_settings(self._uid) if self._uid else None

        # ── Load values ────────────────────────────────────────────────────
        self._audio_on      = tk.BooleanVar(value=bool(s["audio_feedback"]) if s else True)
        self._filter_var    = tk.StringVar(value=(s["filter_type"] or "none") if s else "none")
        self._model_var     = tk.StringVar(value="ridge")
        self._hover_var     = tk.DoubleVar(value=round((int(s["ui_hover_ms"]) if s and s["ui_hover_ms"] else 1200) / 1000, 1))
        self._timeout_var   = tk.IntVar(value=int(s["face_timeout"]) if s and s["face_timeout"] else 60)

        # Camera
        from eyeremote.camera_utils import get_camera_map
        self._cam_map  = get_camera_map()
        self._cam_keys = sorted(self._cam_map.keys()) if self._cam_map else [0]
        saved_idx      = int(s["camera_index"]) if s else 0
        self._cam_pos  = tk.IntVar(value=self._cam_keys.index(saved_idx) if saved_idx in self._cam_keys else 0)

        self._build_ui()

    # ── Build ───────────────────────────────────────────────────────────────

    def _build_ui(self):
        tk.Label(self, text="Settings", bg=config.BG, fg=config.ACCENT,
                 font=config.FONT_HEADER).pack(anchor="w", padx=16, pady=(10, 4))

        canvas = tk.Canvas(self, bg=config.BG, highlightthickness=0)
        sb = tk.Scrollbar(self, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True)
        inner = tk.Frame(canvas, bg=config.BG)
        wid = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",  lambda e: canvas.itemconfig(wid, width=e.width))
        self._scroll_canvas = canvas
        self._subscribe_scroll()

        p = inner  # shorthand

        # ── General ─────────────────────────────────────────────────────────
        self._sec(p, "General")

        # Audio feedback
        self._bool_row(p, "Audio feedback on click", self._audio_on)

        # Camera stepper
        self._cam_label_var = tk.StringVar(value=self._cam_name_at(self._cam_pos.get()))
        self._label_row(p, "Camera")
        cam_row = tk.Frame(p, bg=config.BG)
        cam_row.pack(fill="x", padx=24, pady=(0, 4))
        DwellButton(cam_row, text=" ← ", padx=10, pady=6, grow=False,
                    command=self._cam_prev,
                    bg=config.BTN_BG, fg=config.FG, font=config.FONT_BTN).pack(side="left")
        tk.Label(cam_row, textvariable=self._cam_label_var,
                 bg=config.BG, fg=config.ACCENT, font=config.FONT_BODY,
                 width=22, anchor="w").pack(side="left", padx=8)
        DwellButton(cam_row, text=" → ", padx=10, pady=6, grow=False,
                    command=self._cam_next,
                    bg=config.BTN_BG, fg=config.FG, font=config.FONT_BTN).pack(side="left")
        DwellButton(cam_row, text=" ⟳ ", padx=10, pady=6, grow=False,
                    command=self._refresh_cameras,
                    bg=config.BTN_BG, fg=config.FG2, font=config.FONT_BTN).pack(side="left", padx=(8, 0))

        # ── Gaze Control ─────────────────────────────────────────────────────
        self._sec(p, "Gaze Control")

        # Smoothing filter — plain language buttons with hint text
        _SMOOTH_OPTIONS = [
            ("none",       "Off",    "Raw gaze, no smoothing"),
            ("kalman",     "Light",  "Steady cursor, feels natural"),
            ("kalman_ema", "Smooth", "Very steady, slight delay"),
            ("kde",        "Strong", "Most stable, slower response"),
        ]
        cur_smooth = self._filter_var.get()
        _smooth_vals = [v for v, _, _ in _SMOOTH_OPTIONS]
        self._smooth_pos = tk.IntVar(value=_smooth_vals.index(cur_smooth) if cur_smooth in _smooth_vals else 1)

        self._label_row(p, "Cursor Smoothing")
        smooth_row = tk.Frame(p, bg=config.BG)
        smooth_row.pack(fill="x", padx=24, pady=(0, 2))
        smooth_hint = tk.Label(p, text=_SMOOTH_OPTIONS[self._smooth_pos.get()][2],
                               bg=config.BG, fg=config.FG2, font=config.FONT_SMALL)
        smooth_hint.pack(anchor="w", padx=24, pady=(0, 6))
        smooth_btns = {}

        def _refresh_smooth(pos):
            for i, b in smooth_btns.items():
                b.configure(bg=config.ACCENT if i == pos else config.BTN_BG,
                            fg="#0D1B2A"   if i == pos else config.FG)
            self._filter_var.set(_SMOOTH_OPTIONS[pos][0])
            self._smooth_pos.set(pos)
            smooth_hint.config(text=_SMOOTH_OPTIONS[pos][2])

        for i, (val, lbl, hint) in enumerate(_SMOOTH_OPTIONS):
            b = DwellButton(smooth_row, text=lbl, padx=14, pady=8,
                            command=lambda i=i: _refresh_smooth(i),
                            bg=config.BTN_BG, fg=config.FG, font=config.FONT_BTN)
            b.pack(side="left", padx=(0, 4), expand=True, fill="x")
            smooth_btns[i] = b
        _refresh_smooth(self._smooth_pos.get())

        # Gaze model — Ridge only
        self._label_row(p, "Gaze Model")
        tk.Label(p, text="Ridge Regression — Optimised for high-dimensional gaze features",
                 bg=config.BG, fg=config.FG2, font=config.FONT_SMALL).pack(anchor="w", padx=24, pady=(0, 6))

        # Button hover time stepper
        self._stepper(p, "Button hover time", self._hover_var,
                      mn=0.3, mx=3.0, step=0.1, fmt=lambda v: f"{v:.1f} s")

        # ── Privacy & System ─────────────────────────────────────────────────
        self._sec(p, "Privacy & System")

        # Face timeout stepper
        self._stepper(p, "Auto-logout when face lost", self._timeout_var,
                      mn=10, mx=300, step=5, fmt=lambda v: f"{v} s")

        # Delete account
        tk.Frame(p, bg=config.BTN_BG, height=1).pack(fill="x", padx=16, pady=(8, 4))
        del_row = tk.Frame(p, bg=config.BG)
        del_row.pack(fill="x", padx=24, pady=4)
        DwellButton(del_row, text="  🗑  Delete My Account  ", padx=12, pady=8, grow=False,
                    command=self._delete_account,
                    bg="#3a1a1a", fg="#ff6b6b", font=config.FONT_BTN).pack(side="left")
        tk.Label(del_row, text="Deletes face data, calibration & settings.",
                 bg=config.BG, fg=config.FG2, font=config.FONT_SMALL).pack(side="left", padx=12)

        # ── Save ─────────────────────────────────────────────────────────────
        tk.Frame(p, bg=config.ACCENT, height=1).pack(fill="x", padx=16, pady=(16, 4))
        save_row = tk.Frame(p, bg=config.BG)
        save_row.pack(fill="x", padx=24, pady=(4, 24))
        self._save_btn = DwellButton(save_row, text="  ✓  Save Settings  ",
                                     padx=16, pady=10, grow=False,
                                     command=self._save, accent=True,
                                     font=("Segoe UI", config._s(11), "bold"))
        self._save_btn.pack(side="left")
        self._save_status = tk.Label(save_row, text="", bg=config.BG,
                                     fg=config.ACCENT, font=config.FONT_SMALL)
        self._save_status.pack(side="left", padx=12)

    # ── Widget helpers ──────────────────────────────────────────────────────

    def _sec(self, parent, title):
        tk.Label(parent, text=title, bg=config.BG, fg=config.ACCENT,
                 font=config.FONT_HEADER).pack(anchor="w", padx=16, pady=(14, 2))
        tk.Frame(parent, bg=config.BTN_BG, height=1).pack(fill="x", padx=16, pady=2)

    def _label_row(self, parent, text):
        tk.Label(parent, text=text, bg=config.BG, fg=config.FG,
                 font=config.FONT_BODY).pack(anchor="w", padx=24, pady=(6, 2))

    def _bool_row(self, parent, label: str, var: tk.BooleanVar):
        self._label_row(parent, label)
        row = tk.Frame(parent, bg=config.BG)
        row.pack(fill="x", padx=24, pady=(0, 6))

        def _refresh():
            on_btn.configure(bg=config.ACCENT if var.get() else config.BTN_BG,
                             fg="#0D1B2A"   if var.get() else config.FG)
            off_btn.configure(bg=config.BTN_BG if var.get() else "#3a1a1a",
                              fg=config.FG  if var.get() else "#ff6b6b")

        on_btn  = DwellButton(row, text="  ON  ", padx=14, pady=8, grow=False,
                              command=lambda: (var.set(True),  _refresh()),
                              bg=config.BTN_BG, fg=config.FG, font=config.FONT_BTN)
        off_btn = DwellButton(row, text="  OFF  ", padx=14, pady=8, grow=False,
                              command=lambda: (var.set(False), _refresh()),
                              bg=config.BTN_BG, fg=config.FG, font=config.FONT_BTN)
        on_btn.pack(side="left", padx=(0, 4))
        off_btn.pack(side="left")
        _refresh()

    def _seg_row(self, parent, label: str, var: tk.StringVar, options: list):
        self._label_row(parent, label)
        row = tk.Frame(parent, bg=config.BG)
        row.pack(fill="x", padx=24, pady=(0, 6))
        btns = {}

        def _refresh(val):
            for v, b in btns.items():
                b.configure(bg=config.ACCENT if v == val else config.BTN_BG,
                            fg="#0D1B2A"   if v == val else config.FG)

        for lbl, val in options:
            b = DwellButton(row, text=f"  {lbl}  ", padx=10, pady=8, grow=False,
                            command=lambda v=val: (var.set(v), _refresh(v)),
                            bg=config.BTN_BG, fg=config.FG, font=config.FONT_BTN)
            b.pack(side="left", padx=(0, 4))
            btns[val] = b
        _refresh(var.get())

    def _stepper(self, parent, label: str, var, mn, mx, step, fmt):
        self._label_row(parent, label)
        row = tk.Frame(parent, bg=config.BG)
        row.pack(fill="x", padx=24, pady=(0, 6))
        disp = tk.Label(row, text=fmt(var.get()), bg=config.BG, fg=config.ACCENT,
                        font=config.FONT_BODY, width=8, anchor="center")

        def _dec():
            v = round(var.get() - step, 10)
            var.set(max(mn, round(v / step) * step))
            disp.config(text=fmt(var.get()))

        def _inc():
            v = round(var.get() + step, 10)
            var.set(min(mx, round(v / step) * step))
            disp.config(text=fmt(var.get()))

        DwellButton(row, text=" − ", padx=12, pady=8, grow=False,
                    command=_dec, bg=config.BTN_BG, fg=config.FG,
                    font=config.FONT_BTN).pack(side="left")
        disp.pack(side="left", padx=6)
        DwellButton(row, text=" + ", padx=12, pady=8, grow=False,
                    command=_inc, bg=config.BTN_BG, fg=config.FG,
                    font=config.FONT_BTN).pack(side="left")

    # ── Camera helpers ──────────────────────────────────────────────────────

    def _cam_name_at(self, pos: int) -> str:
        if not self._cam_keys:
            return "No camera found"
        idx = self._cam_keys[pos % len(self._cam_keys)]
        name = self._cam_map.get(idx, f"Camera {idx}")
        return f"{name}  (#{idx})"

    def _cam_prev(self):
        pos = (self._cam_pos.get() - 1) % max(len(self._cam_keys), 1)
        self._cam_pos.set(pos)
        self._cam_label_var.set(self._cam_name_at(pos))

    def _cam_next(self):
        pos = (self._cam_pos.get() + 1) % max(len(self._cam_keys), 1)
        self._cam_pos.set(pos)
        self._cam_label_var.set(self._cam_name_at(pos))

    def _refresh_cameras(self):
        from eyeremote.camera_utils import detect_cameras
        detect_cameras()
        from eyeremote.camera_utils import get_camera_map
        self._cam_map  = get_camera_map()
        self._cam_keys = sorted(self._cam_map.keys()) if self._cam_map else [0]
        self._cam_pos.set(0)
        self._cam_label_var.set(self._cam_name_at(0))

    def _cam_index(self) -> int:
        if not self._cam_keys:
            return 0
        return self._cam_keys[self._cam_pos.get() % len(self._cam_keys)]

    # ── Actions ─────────────────────────────────────────────────────────────

    def _save(self):
        new_model  = self._model_var.get()
        new_filter = self._filter_var.get()
        model_changed  = self._uid and new_model  != controller.model_type
        filter_changed = new_filter != controller.smoother_type
        needs_tune = filter_changed and new_filter in ("kalman", "kalman_ema")

        self._save_btn.configure(state="disabled")
        self._save_status.config(text="Saving…", fg=config.FG2)
        self.update()

        if self._uid:
            update_settings(
                self._uid,
                camera_index=self._cam_index(),
                audio_feedback=int(self._audio_on.get()),
                filter_type=new_filter,
                model_type=new_model,
                face_timeout=int(self._timeout_var.get()),
                ui_hover_ms=int(round(float(self._hover_var.get()) * 1000)),
            )
        controller.camera_index  = self._cam_index()
        controller.audio_enabled = bool(self._audio_on.get())
        controller.smoother_type = new_filter
        controller.model_type    = new_model
        controller.ui_hover_ms   = int(round(float(self._hover_var.get()) * 1000))
        controller.apply_settings()

        if model_changed and needs_tune:
            self._save_status.config(text="Retraining model…", fg=config.FG2)
            threading.Thread(
                target=self._retrain_then_tune, args=(new_model, new_filter), daemon=True
            ).start()
        elif model_changed:
            self._save_status.config(text="Retraining model…", fg=config.FG2)
            threading.Thread(target=self._retrain, args=(new_model,), daemon=True).start()
        elif needs_tune:
            self._save_status.config(text="✓ Saved  —  starting filter tune…", fg=config.FG2)
            self._save_btn.configure(state="normal")
            self.after(500, lambda: self._launch_tune(new_filter))
        else:
            if filter_changed and controller.is_running() and controller.is_loaded():
                controller.stop()
                try:
                    controller.start()
                except Exception as e:
                    print(f"[settings] restart failed: {e}")
            self._save_status.config(text="✓ Saved", fg=config.ACCENT)
            self._save_btn.configure(state="normal")
            self.after(2000, lambda: self._save_status.config(text=""))

    def _retrain(self, model_type: str):
        try:
            from eyeremote.ui.calibration import _load_train_data, _save_train_data
            from eyeremote.core.models import create_model
            import pyautogui
            from eyeremote.database import save_calibration as _save_calib

            X, y = _load_train_data(self._uid)
            if X is None or len(X) == 0:
                self.after(0, lambda: self._retrain_done(False, "No training data found"))
                return

            model = create_model(model_type)
            model.train(X, y)
            model_path = config.MODELS_DIR / f"user_{self._uid}.pkl"
            model.save(str(model_path))
            sw, sh = pyautogui.size()
            _save_calib(self._uid, str(model_path), sw, sh, points_used=len(y))
            controller.load_model(str(model_path))
            self.after(0, lambda: self._retrain_done(True, None))
        except Exception as e:
            self.after(0, lambda: self._retrain_done(False, str(e)))

    def _retrain_done(self, ok: bool, err: str):
        if ok:
            self._save_status.config(text="✓ Saved & model retrained", fg=config.ACCENT)
        else:
            self._save_status.config(text=f"✓ Saved  (retrain failed: {err})", fg="#ff9800")
        self._save_btn.configure(state="normal")
        self.after(3000, lambda: self._save_status.config(text=""))

    def _retrain_then_tune(self, model_type: str, filter_type: str):
        """Retrain first, then immediately run filter tune on the same thread."""
        try:
            from eyeremote.ui.calibration import _load_train_data
            from eyeremote.core.models import create_model
            import pyautogui
            from eyeremote.database import save_calibration as _save_calib

            X, y = _load_train_data(self._uid)
            if X is None or len(X) == 0:
                self.after(0, lambda: self._retrain_done(False, "No training data found"))
                return

            model = create_model(model_type)
            model.train(X, y)
            model_path = config.MODELS_DIR / f"user_{self._uid}.pkl"
            model.save(str(model_path))
            sw, sh = pyautogui.size()
            _save_calib(self._uid, str(model_path), sw, sh, points_used=len(y))
            controller.load_model(str(model_path))
        except Exception as e:
            self.after(0, lambda: self._retrain_done(False, str(e)))
            return
        self.after(0, lambda: self._launch_tune(filter_type, after_retrain=True))

    # ── Filter tuning ────────────────────────────────────────────────────────

    def _launch_tune(self, filter_type: str, after_retrain: bool = False):
        """Stop controller + camera, then run Kalman tune in background thread."""
        root = self.winfo_toplevel()
        ms = getattr(root, "current_frame", None)
        controller.stop()
        if ms and hasattr(ms, "_stop_camera"):
            ms._stop_camera()
        if ms and hasattr(ms, "_home_panel_ref") and ms._home_panel_ref:
            ms._home_panel_ref._cancel_countdown()
        root.withdraw()
        self._save_status.config(text="Tuning filter… follow the dots", fg=config.FG2)
        threading.Thread(
            target=self._run_tune, args=(filter_type, after_retrain), daemon=True
        ).start()

    def _run_tune(self, filter_type: str, after_retrain: bool):
        try:
            from eyeremote.core.filters import make_kalman, KalmanSmoother, KalmanEMASmoother
            import cv2

            if filter_type == "kalman_ema":
                smoother = KalmanEMASmoother(make_kalman())
            else:
                smoother = KalmanSmoother(make_kalman())

            smoother.tune(controller._estimator, camera_index=controller.camera_index)
            cv2.destroyAllWindows()
            cv2.waitKey(1)

            cov = smoother.kf.measurementNoiseCov
            controller._tune_cov = cov
            if self._uid is not None:
                from eyeremote.ui.calibration import save_tune_data
                save_tune_data(self._uid, cov)
            tuned = True
        except Exception as e:
            print(f"[filter_tune] {e}")
            import cv2
            cv2.destroyAllWindows()
            cv2.waitKey(1)
            tuned = False

        try:
            self.after(0, lambda: self._tune_done(tuned, after_retrain))
        except Exception:
            # Widget destroyed before tune finished — restore window directly
            root = self.winfo_toplevel()
            try:
                root.deiconify()
            except Exception:
                pass

    def _tune_done(self, tuned: bool, after_retrain: bool):
        root = self.winfo_toplevel()
        root.deiconify()
        ms = getattr(root, "current_frame", None)
        if ms and hasattr(ms, "_start_camera"):
            root.after(300, ms._start_camera)
        # Restart controller so new smoother (with tuned cov) is active immediately
        if controller.is_loaded():
            try:
                controller.start()
            except Exception:
                pass

        prefix = "✓ Saved & retrained" if after_retrain else "✓ Saved"
        if tuned:
            self._save_status.config(text=f"{prefix} & filter tuned", fg=config.ACCENT)
        else:
            self._save_status.config(text=f"{prefix}  (tune skipped)", fg="#ff9800")
        self.after(3000, lambda: self._save_status.config(text=""))

    def _delete_account(self):
        if not self._uid:
            return
        from tkinter import messagebox
        if not messagebox.askyesno(
            "Confirm",
            "Delete your account and all calibration data?\nThis cannot be undone.",
            parent=self.winfo_toplevel(),
        ):
            return
        calib = get_calibration(self._uid)
        if calib:
            try:
                Path(calib["model_path"]).unlink(missing_ok=True)
            except Exception:
                pass
        delete_user(self._uid)
        controller.stop()
        notification.toast("Account deleted.", "info")
        self.winfo_toplevel().navigate("entry")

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
