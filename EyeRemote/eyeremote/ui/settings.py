"""
Settings screen — adjust dwell time, smoothing, camera index, etc.
"""

import tkinter as tk
from tkinter import messagebox

from eyeremote import config
from eyeremote.database import get_settings, update_settings
from eyeremote.gaze_controller import controller
from eyeremote.ui.widgets import TitleBar, AccentButton, GhostButton


class SettingsScreen(tk.Frame):
    def __init__(self, master, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._uid = master.current_user_id
        self._settings = get_settings(self._uid) if self._uid else None
        self._build_ui()

    def _build_ui(self):
        TitleBar(self, title="Settings",
                 back_cmd=lambda: self.master.navigate("main")).pack(fill="x")

        canvas = tk.Canvas(self, bg=config.BG, highlightthickness=0)
        scroll = tk.Scrollbar(self, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(canvas, bg=config.BG)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(
            scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(
            win_id, width=e.width))

        s = self._settings
        dwell = s["dwell_time"] if s else 0.8
        cam = s["camera_index"] if s else 0
        audio = bool(s["audio_feedback"]) if s else True

        # ── Dwell time ──────────────────────────────────────────────────────
        self._add_section(inner, "Dwell Time")
        tk.Label(inner,
                 text="How long (seconds) gaze must stay on a target to trigger a click.",
                 bg=config.BG, fg=config.FG2, font=config.FONT_SMALL,
                 wraplength=380, justify="left").pack(anchor="w", padx=24, pady=(0, 4))
        self._dwell_var = tk.DoubleVar(value=dwell)
        dwell_row = tk.Frame(inner, bg=config.BG)
        dwell_row.pack(fill="x", padx=24)
        tk.Scale(
            dwell_row, from_=0.3, to=2.0, resolution=0.1,
            orient="horizontal", variable=self._dwell_var,
            bg=config.BG, fg=config.FG, troughcolor=config.BTN_BG,
            highlightthickness=0, length=280,
        ).pack(side="left")
        tk.Label(dwell_row, textvariable=self._dwell_var, bg=config.BG,
                 fg=config.ACCENT, font=config.FONT_BODY, width=4).pack(side="left")

        # ── Camera index ───────────────────────────────────────────────────
        self._add_section(inner, "Camera")
        tk.Label(inner,
                 text="Camera index (0 = built-in webcam, 1 = external).",
                 bg=config.BG, fg=config.FG2, font=config.FONT_SMALL,
                 wraplength=380, justify="left").pack(anchor="w", padx=24, pady=(0, 4))
        self._cam_var = tk.IntVar(value=cam)
        cam_row = tk.Frame(inner, bg=config.BG)
        cam_row.pack(fill="x", padx=24)
        tk.Scale(
            cam_row, from_=0, to=3, resolution=1,
            orient="horizontal", variable=self._cam_var,
            bg=config.BG, fg=config.FG, troughcolor=config.BTN_BG,
            highlightthickness=0, length=180,
        ).pack(side="left")
        tk.Label(cam_row, textvariable=self._cam_var, bg=config.BG,
                 fg=config.ACCENT, font=config.FONT_BODY, width=3).pack(side="left")

        # ── Audio feedback ─────────────────────────────────────────────────
        self._add_section(inner, "Feedback")
        self._audio_var = tk.BooleanVar(value=audio)
        tk.Checkbutton(
            inner, text="Enable audio feedback on click",
            variable=self._audio_var,
            bg=config.BG, fg=config.FG, selectcolor=config.BG2,
            activebackground=config.BG, font=config.FONT_BODY,
        ).pack(anchor="w", padx=24)

        # ── Save ───────────────────────────────────────────────────────────
        btn_row = tk.Frame(inner, bg=config.BG)
        btn_row.pack(pady=20)
        AccentButton(btn_row, text="Save Settings",
                     command=self._save).pack(side="left", padx=8)
        GhostButton(btn_row, text="Cancel",
                    command=lambda: self.master.navigate("main")).pack(side="left", padx=8)

    @staticmethod
    def _add_section(parent, title: str):
        tk.Label(parent, text=title, bg=config.BG, fg=config.ACCENT,
                 font=config.FONT_HEADER).pack(anchor="w", padx=16, pady=(16, 2))

    def _save(self):
        if self._uid is None:
            return
        dwell = round(float(self._dwell_var.get()), 1)
        cam = int(self._cam_var.get())
        audio = int(self._audio_var.get())

        update_settings(self._uid,
                        dwell_time=dwell,
                        camera_index=cam,
                        audio_feedback=audio)

        # Apply immediately to running controller
        controller.dwell_time = dwell
        controller.camera_index = cam

        messagebox.showinfo("Saved", "Settings saved successfully.", parent=self.master)
        self.master.navigate("main")
