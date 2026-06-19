"""
Module A — User Guidance and Setup screen.
Shows a live camera feed with an oval face-alignment overlay.
Color feedback: red = too far / not centred, yellow = adjusting, green = ready.
Transitions automatically to calibration when positioning is confirmed.
"""

import time
import tkinter as tk
from typing import Optional

import cv2
import numpy as np
from PIL import Image, ImageTk

from eyeremote import config
from eyeremote.ui.widgets import TitleBar, GhostButton


_FACE_CASCADE = cv2.CascadeClassifier(
    cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
)

_IDEAL_FACE_MIN = 0.20
_IDEAL_FACE_MAX = 0.55
_CENTRE_TOL = 0.25


class GuidanceScreen(tk.Frame):
    def __init__(self, master, first_time: bool = True, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._running = True
        self._after_id: Optional[str] = None
        self._first_time = first_time

        self._green_since: Optional[float] = None
        self._ready_hold = 1.5

        self._build_ui()
        self._poll()

    # ── UI ─────────────────────────────────────────────────────────────────

    def _build_ui(self):
        TitleBar(self, title="Position Your Face").pack(fill="x")

        tk.Label(
            self,
            text="Centre your face inside the oval.\n"
                 "Stay 50–70 cm from the camera.",
            bg=config.BG, fg=config.FG2, font=config.FONT_SMALL,
            justify="center",
        ).pack(pady=(6, 2))

        self._cam_label = tk.Label(self, bg="#000")
        self._cam_label.pack(pady=4)

        self._status_var = tk.StringVar(value="Waiting for face…")
        self._status_label = tk.Label(
            self, textvariable=self._status_var,
            bg=config.BG, fg=config.FG2,
            font=("Segoe UI", 13, "bold"),
        )
        self._status_label.pack()

        self._hint_var = tk.StringVar(value="")
        tk.Label(self, textvariable=self._hint_var,
                 bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(pady=2)

        GhostButton(self, text="Skip", width=10,
                    command=self._skip).pack(pady=8)

    # ── Camera ─────────────────────────────────────────────────────────────

    def _poll(self):
        if not self._running:
            return
        from eyeremote.shared_camera import shared_camera
        frame = shared_camera.get_frame()
        if frame is not None:
            status, hint, color = self._analyse(frame)
            annotated = self._draw_overlay(frame, color)
            self._show(annotated)
            self._status_var.set(status)
            self._hint_var.set(hint)
            self._status_label.config(fg=color)

            if color == config.GREEN:
                if self._green_since is None:
                    self._green_since = time.time()
                elif time.time() - self._green_since >= self._ready_hold:
                    self._proceed()
                    return
            else:
                self._green_since = None

        self._after_id = self.after(40, self._poll)

    def _analyse(self, frame: np.ndarray):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        fh, fw = frame.shape[:2]

        brightness = float(np.mean(gray))
        if brightness < 80:
            return "Too dark", "Turn on a light or face a window", config.YELLOW
        if brightness > 180:
            return "Too bright", "Avoid direct light or bright background behind you", config.YELLOW

        faces = _FACE_CASCADE.detectMultiScale(gray, 1.1, 5, minSize=(60, 60))

        if len(faces) == 0:
            return "No face detected", "Move into the oval", config.RED

        x, y, w, h = faces[0]
        face_ratio = (w * h) / (fw * fh)
        cx = (x + w / 2) / fw
        cy = (y + h / 2) / fh

        off_cx = abs(cx - 0.5)
        off_cy = abs(cy - 0.5)

        if face_ratio < _IDEAL_FACE_MIN:
            return "Too far away", "Move closer to the camera", config.YELLOW
        if face_ratio > _IDEAL_FACE_MAX:
            return "Too close", "Move back from the camera", config.YELLOW
        if off_cx > _CENTRE_TOL or off_cy > _CENTRE_TOL:
            return "Off-centre", "Centre your face in the oval", config.YELLOW

        return "Perfect position!", "Hold still…", config.GREEN

    def _draw_overlay(self, frame: np.ndarray, color_hex: str) -> np.ndarray:
        h, w = frame.shape[:2]
        out = frame.copy()

        r, g, b = (int(color_hex.lstrip("#")[i:i+2], 16) for i in (0, 2, 4))
        bgr = (b, g, r)

        cx, cy = w // 2, h // 2
        a, b_ = int(w * 0.22), int(h * 0.38)
        cv2.ellipse(out, (cx, cy), (a, b_), 0, 0, 360, bgr, 3)

        for dx, dy in [(-1, -1), (1, -1), (-1, 1), (1, 1)]:
            px, py = cx + dx * a, cy + dy * b_
            cv2.circle(out, (px, py), 5, bgr, -1)

        return out

    def _show(self, frame: np.ndarray):
        h, w = frame.shape[:2]
        scale = min(380 / w, 280 / h)
        nw, nh = int(w * scale), int(h * scale)
        rgb = cv2.cvtColor(cv2.resize(frame, (nw, nh)), cv2.COLOR_BGR2RGB)
        img = ImageTk.PhotoImage(Image.fromarray(rgb))
        self._cam_label.configure(image=img)
        self._cam_label.image = img

    # ── Navigation ─────────────────────────────────────────────────────────

    def _proceed(self):
        self._stop()
        self.master.navigate("calibration", first_time=self._first_time)

    def _skip(self):
        self._stop()
        self.master.navigate("calibration", first_time=self._first_time)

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
