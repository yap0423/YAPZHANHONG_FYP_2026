"""
Entry / Login screen — scans the camera for a registered face.
If recognised → go to Main. If unknown → offer to register.
"""

import threading
import tkinter as tk
from tkinter import messagebox
from typing import Optional

import numpy as np
from PIL import Image, ImageTk

from eyeremote import config
from eyeremote.database import get_all_users, update_last_used
from eyeremote.face_auth import blob_to_embedding, identify_user, face_detected
from eyeremote.ui.widgets import TitleBar, AccentButton, GhostButton


class EntryScreen(tk.Frame):
    def __init__(self, master, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._running = True
        self._after_id: Optional[str] = None
        self._recognising = False
        self._frame_count = 0  # skip first few frames while camera warms up

        self._build_ui()
        self._load_known_faces()
        self._poll()

    # ── UI ─────────────────────────────────────────────────────────────────

    def _build_ui(self):
        sw = self.master.winfo_screenwidth()
        sh = self.master.winfo_screenheight()

        centre = tk.Frame(self, bg=config.BG)
        centre.place(relx=0.5, rely=0.5, anchor="center")
        self.bind("<Configure>", lambda e: centre.place(relx=0.5, rely=0.5, anchor="center"))

        tk.Label(
            centre, text="👁  EyeRemote",
            bg=config.BG, fg=config.ACCENT,
            font=("Segoe UI", 28, "bold"),
        ).pack(pady=(0, 4))

        tk.Label(
            centre, text="Gaze-Controlled Assistive System",
            bg=config.BG, fg=config.FG2,
            font=config.FONT_BODY,
        ).pack(pady=(0, 20))

        self._cam_w = int(sw * 0.45)
        self._cam_h = int(sh * 0.55)
        self._cam_label = tk.Label(centre, bg="#000000",
                                   width=self._cam_w, height=self._cam_h)
        self._cam_label.pack(pady=8)

        self._status_var = tk.StringVar(value="Scanning for registered face…")
        tk.Label(
            centre, textvariable=self._status_var,
            bg=config.BG, fg=config.FG2,
            font=config.FONT_BODY,
        ).pack(pady=12)

        AccentButton(centre, text="Register New User",
                     command=self._go_register).pack(pady=8)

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

    # ── Face data ──────────────────────────────────────────────────────────

    def _load_known_faces(self):
        users = get_all_users()
        self._known = [
            (row["id"], blob_to_embedding(row["face_embedding"]))
            for row in users
        ]

    # ── Camera loop ────────────────────────────────────────────────────────

    def _poll(self):
        if not self._running:
            return
        from eyeremote.shared_camera import shared_camera
        frame = shared_camera.get_frame()
        if frame is not None:
            self._frame_count += 1
            self._update_frame(frame)
            if not self._recognising and self._frame_count > 15:  # skip first 15 frames
                self._recognising = True
                threading.Thread(
                    target=self._run_recognition,
                    args=(frame.copy(),),
                    daemon=True,
                ).start()
        self._after_id = self.after(30, self._poll)

    def _run_recognition(self, frame: np.ndarray):
        import time
        from eyeremote.shared_camera import shared_camera

        if not face_detected(frame):
            # No face in this frame — reset silently and retry on next poll
            self._recognising = False
            self.after(0, lambda: self._status_var.set("Scanning for registered face…"))
            return

        self.after(0, lambda: self._status_var.set("Face detected — recognising…"))

        # Try up to 5 fresh frames to get a good match
        matched_id = None
        for _ in range(5):
            matched_id = identify_user(frame, self._known,
                                       threshold=config.FACE_DISTANCE_THRESHOLD)
            if matched_id is not None:
                break
            time.sleep(0.1)
            f = shared_camera.get_frame()
            if f is not None:
                frame = f

        if not self._running:
            return
        if matched_id is not None:
            self.after(0, lambda: self._on_recognised(matched_id))
        else:
            self._recognising = False
            self.after(0, lambda: self._status_var.set("Unknown face — please register or try again."))

    def _update_frame(self, frame: np.ndarray):
        import cv2
        h, w = frame.shape[:2]
        scale = min(self._cam_w / w, self._cam_h / h)
        nw, nh = int(w * scale), int(h * scale)
        resized = cv2.resize(frame, (nw, nh))
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        img = ImageTk.PhotoImage(Image.fromarray(rgb))
        self._cam_label.configure(image=img)
        self._cam_label.image = img

    def _on_recognised(self, user_id: int):
        self._status_var.set("Face recognised — loading profile…")
        self._stop()
        update_last_used(user_id)
        self.master.current_user_id = user_id
        self.after(0, lambda: self.master.navigate("main"))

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

    # ── Navigation ─────────────────────────────────────────────────────────

    def _close_app(self):
        self._stop()
        self.master.destroy()

    def _go_register(self):
        self._stop()
        self.master.navigate("register")
