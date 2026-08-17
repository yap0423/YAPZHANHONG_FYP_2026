"""
Registration screen — enter a name and capture a face sample.
"""

import tkinter as tk
from tkinter import messagebox
from typing import Optional

import cv2
import numpy as np
from PIL import Image, ImageTk

from eyeremote import config
from eyeremote.database import get_all_users
from eyeremote.face_auth import get_face_embedding, embedding_to_blob, blob_to_embedding
from eyeremote.ui.widgets import TitleBar, AccentButton, GhostButton, StyledEntry
from eyeremote.ui.face_guide import apply_face_guide, face_in_oval, check_head_pose, get_head_pose, get_head_distance, _YAW_LIMIT, _PITCH_LIMIT, _ROLL_LIMIT


class RegisterScreen(tk.Frame):
    def __init__(self, master, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._running = True
        self._after_id: Optional[str] = None
        self._last_frame: Optional[np.ndarray] = None
        self._face_present: Optional[bool] = None
        self._face_bbox = None
        self._pose_ok: Optional[bool] = None
        self._pose_hint: str = ""
        self._last_pose = None
        self._face_check_counter: int = 0

        self._build_ui()
        self._start_camera()

    # ── UI ─────────────────────────────────────────────────────────────────

    def _build_ui(self):
        TitleBar(self, title="Register New User").pack(fill="x")

        # Close button — top-right corner, repositioned on resize
        close_btn = GhostButton(self, text="✕  Close", command=self._close_app)
        def _place_close():
            pw = self.winfo_width()
            if pw < 10:
                self.after(50, _place_close)
                return
            bw, bh = close_btn._base_w, close_btn._base_h
            close_btn.place(x=pw - bw - 12, y=12, width=bw, height=bh)
            close_btn._base_w = close_btn._cw = bw
            close_btn._base_h = close_btn._ch = bh
        self.after(100, _place_close)

        tk.Label(
            self, text="Position your face in the oval, enter your name, then capture.",
            bg=config.BG, fg=config.FG2, font=config.FONT_SMALL,
        ).pack(pady=(6, 0))

        self._cam_label = tk.Label(self, bg="#000000")
        self._cam_label.pack(pady=8)

        # Name input
        name_frame = tk.Frame(self, bg=config.BG)
        name_frame.pack(fill="x", padx=40, pady=4)
        tk.Label(name_frame, text="Your name:", bg=config.BG, fg=config.FG,
                 font=config.FONT_BODY).pack(anchor="w")
        self._name_var = tk.StringVar()
        self._name_var.trace_add("write", lambda *_: self._refresh_capture_btn())
        StyledEntry(name_frame, textvariable=self._name_var,
                    font=config.FONT_BODY).pack(fill="x", pady=4)

        # Status row — light | face
        status_row = tk.Frame(self, bg=config.BG)
        status_row.pack(pady=(4, 0))

        self._light_var = tk.StringVar(value="💡 Light: —  (60–200)")
        self._light_label = tk.Label(status_row, textvariable=self._light_var,
                                     bg=config.BG, fg=config.FG2,
                                     font=config.FONT_SMALL, padx=12)
        self._light_label.pack(side="left")

        tk.Label(status_row, text="|", bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(side="left")

        self._face_var = tk.StringVar(value="👤 Face: waiting…")
        self._face_label = tk.Label(status_row, textvariable=self._face_var,
                                    bg=config.BG, fg=config.FG2,
                                    font=config.FONT_SMALL, padx=12)
        self._face_label.pack(side="left")

        tk.Label(status_row, text="|", bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(side="left")

        self._dist_var = tk.StringVar(value="📏 Distance: —")
        self._dist_label = tk.Label(status_row, textvariable=self._dist_var,
                                    bg=config.BG, fg=config.FG2,
                                    font=config.FONT_SMALL, padx=12)
        self._dist_label.pack(side="left")

        # Pose row — separate line with yaw/pitch/roll
        pose_row = tk.Frame(self, bg=config.BG)
        pose_row.pack()

        self._yaw_var   = tk.StringVar(value="Yaw: —°  (±15°)")
        self._pitch_var = tk.StringVar(value="Pitch: —°  (±15°)")
        self._roll_var  = tk.StringVar(value="Roll: —°  (±10°)")
        self._yaw_label   = tk.Label(pose_row, textvariable=self._yaw_var,
                                     bg=config.BG, fg=config.FG2,
                                     font=config.FONT_SMALL, padx=10)
        self._pitch_label = tk.Label(pose_row, textvariable=self._pitch_var,
                                     bg=config.BG, fg=config.FG2,
                                     font=config.FONT_SMALL, padx=10)
        self._roll_label  = tk.Label(pose_row, textvariable=self._roll_var,
                                     bg=config.BG, fg=config.FG2,
                                     font=config.FONT_SMALL, padx=10)
        for lbl in (self._yaw_label, self._pitch_label, self._roll_label):
            lbl.pack(side="left")

        self._hint_var = tk.StringVar(value="")
        tk.Label(self, textvariable=self._hint_var,
                 bg=config.BG, fg=config.ACCENT, font=config.FONT_SMALL).pack(pady=(2, 0))

        self._status_var = tk.StringVar(value="")
        tk.Label(self, textvariable=self._status_var,
                 bg=config.BG, fg=config.FG2, font=config.FONT_SMALL).pack()

        btn_row = tk.Frame(self, bg=config.BG)
        btn_row.pack(pady=14)
        self._capture_btn = AccentButton(btn_row, text="Capture Face",
                                         command=self._capture, state="disabled")
        self._capture_btn.pack(side="left", padx=8)
        GhostButton(btn_row, text="Back",
                    command=self._go_back).pack(side="left", padx=8)

    def _refresh_capture_btn(self):
        # pose_ok=None means still initialising — don't block on it
        pose_pass = self._pose_ok is True or self._pose_ok is None
        ready = (bool(self._name_var.get().strip())
                 and self._face_present is True
                 and pose_pass)
        self._capture_btn.config(state="normal" if ready else "disabled")

    # ── Camera ─────────────────────────────────────────────────────────────

    def _start_camera(self):
        self._poll()

    def _poll(self):
        if not self._running:
            return
        from eyeremote.shared_camera import shared_camera
        frame = shared_camera.get_frame()
        if frame is not None:
            self._last_frame = frame
            self._face_check_counter += 1
            if self._face_check_counter >= 10:
                self._face_check_counter = 0
                prev_face = self._face_present
                prev_pose = self._pose_ok
                self._face_present, self._face_bbox = face_in_oval(frame)
                pose_ok, pose_hint = check_head_pose(frame)
                self._pose_ok = pose_ok
                self._pose_hint = pose_hint
                self._last_pose = get_head_pose(frame)
                if self._face_present != prev_face or self._pose_ok != prev_pose:
                    self._refresh_capture_btn()
            self._show_frame(frame)
        self._after_id = self.after(30, self._poll)

    def _show_frame(self, frame: np.ndarray):
        import numpy as np
        guided, _, light_ok = apply_face_guide(frame, self._face_present)



        # Light status — show live value and threshold
        brightness = float(np.mean(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)))
        bval = int(brightness)
        if brightness < 60:
            self._light_var.set(f"💡 Light: {bval}  (60–200) ✗")
            self._light_label.config(fg=config.RED)
        elif brightness > 200:
            self._light_var.set(f"💡 Light: {bval}  (60–200) ✗")
            self._light_label.config(fg=config.YELLOW)
        else:
            self._light_var.set(f"💡 Light: {bval}  (60–200) ✓")
            self._light_label.config(fg=config.GREEN)

        # Face status
        if self._face_bbox is not None:
            sym = "✓" if self._face_present else "✗"
            label = "In oval" if self._face_present else "Not in oval"
            self._face_var.set(f"👤 Face: {label} {sym}")
            self._face_label.config(fg=config.GREEN if self._face_present else config.RED)
        elif self._face_present is None:
            self._face_var.set("👤 Face: Checking…")
            self._face_label.config(fg=config.FG2)
        else:
            self._face_var.set("👤 Face: Not detected ✗")
            self._face_label.config(fg=config.RED)

        # Distance status
        dist_cm = get_head_distance(frame)
        if dist_cm > 0:
            if 30 <= dist_cm <= 40:
                sym, colour = "✓", config.GREEN
                hint = f"{dist_cm:.0f} cm"
            elif dist_cm < 30:
                sym, colour = "✗", config.RED
                hint = f"{dist_cm:.0f} cm  (move back)"
            else:
                sym, colour = "✗", config.RED
                hint = f"{dist_cm:.0f} cm  (move closer)"
            self._dist_var.set(f"📏 Distance: {hint}  (30–40 cm) {sym}")
            self._dist_label.config(fg=colour)
        else:
            self._dist_var.set("📏 Distance: —")
            self._dist_label.config(fg=config.FG2)

        # Pose labels — live degree values
        import math as _math
        pose = self._last_pose
        if pose is not None:
            yaw_d   = _math.degrees(pose[0])
            pitch_d = _math.degrees(pose[1])
            roll_d  = _math.degrees(pose[2])

            def _fmt(val, limit, name):
                ok = abs(val) <= limit
                sym = "✓" if ok else "✗"
                return f"{name}: {val:+.0f}°  (±{limit:.0f}°) {sym}", ok

            yaw_txt,   yaw_ok   = _fmt(yaw_d,   _math.degrees(_YAW_LIMIT),   "Yaw")
            pitch_txt, pitch_ok = _fmt(pitch_d, _math.degrees(_PITCH_LIMIT), "Pitch")
            roll_txt,  roll_ok  = _fmt(roll_d,  _math.degrees(_ROLL_LIMIT),  "Roll")

            self._yaw_var.set(yaw_txt)
            self._pitch_var.set(pitch_txt)
            self._roll_var.set(roll_txt)
            self._yaw_label.config(fg=config.GREEN if yaw_ok   else config.RED)
            self._pitch_label.config(fg=config.GREEN if pitch_ok else config.RED)
            self._roll_label.config(fg=config.GREEN if roll_ok  else config.RED)
        else:
            for var in (self._yaw_var, self._pitch_var, self._roll_var):
                var.set("—")

        h, w = guided.shape[:2]
        scale = min(380 / w, 300 / h)
        nw, nh = int(w * scale), int(h * scale)
        rgb = cv2.cvtColor(cv2.resize(guided, (nw, nh)), cv2.COLOR_BGR2RGB)
        img = ImageTk.PhotoImage(Image.fromarray(rgb))
        self._cam_label.configure(image=img)
        self._cam_label.image = img

    def _stop(self):
        self._running = False
        if self._after_id:
            self.after_cancel(self._after_id)
            self._after_id = None

    def _stop_camera(self):
        self._stop()

    def destroy(self):
        self._stop()
        super().destroy()

    # ── Capture ────────────────────────────────────────────────────────────

    def _capture(self):
        if self._last_frame is None:
            return

        self._status_var.set("Processing face…")
        self.update()

        embedding = get_face_embedding(self._last_frame)
        if embedding is None:
            self._status_var.set("No face detected — please try again.")
            return

        # Duplicate face check
        existing = get_all_users()
        for row in existing:
            known = blob_to_embedding(row["face_embedding"])
            import numpy as np
            dist = float(np.linalg.norm(embedding - known))
            if dist < 0.5:
                messagebox.showerror(
                    "Face already registered",
                    f"This face is already registered as '{row['name']}'.\n"
                    "Please log in instead.",
                    parent=self.master,
                )
                self._status_var.set("")
                return

        name = self._name_var.get().strip()

        # Store pending user — will be saved to DB only after calibration completes
        self._stop()
        self.master.pending_user = {"name": name, "embedding": embedding_to_blob(embedding)}
        self.master.navigate("calibration", first_time=True)

    # ── Navigation ─────────────────────────────────────────────────────────

    def _close_app(self):
        self._stop()
        self.master.destroy()

    def _go_back(self):
        self._stop()
        self.master.navigate("entry")
