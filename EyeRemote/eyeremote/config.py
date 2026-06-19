import os
import tkinter as tk
from pathlib import Path

APP_NAME = "EyeRemote"
APP_DATA = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
DB_PATH = APP_DATA / "eyeremote.db"
MODELS_DIR = APP_DATA / "models"
TRAIN_DATA_DIR = APP_DATA / "training_data"
TUNE_DIR = APP_DATA / "tune"

APP_DATA.mkdir(parents=True, exist_ok=True)
MODELS_DIR.mkdir(parents=True, exist_ok=True)
TRAIN_DATA_DIR.mkdir(parents=True, exist_ok=True)
TUNE_DIR.mkdir(parents=True, exist_ok=True)

# ── Screen size & scale factor ─────────────────────────────────────────────
def _get_screen_size():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    try:
        root = tk.Tk()
        root.withdraw()
        w = root.winfo_screenwidth()
        h = root.winfo_screenheight()
        root.destroy()
        return w, h
    except Exception:
        return 1920, 1080

SCREEN_W, SCREEN_H = _get_screen_size()
# Scale relative to 1366×768 reference (common laptop baseline), clamped between 0.8 and 2.0
SCALE = max(0.8, min(2.0, min(SCREEN_W / 1366, SCREEN_H / 768)))

def _s(value: int) -> int:
    """Scale a pixel/font value by screen scale factor."""
    return max(1, int(value * SCALE))

# ── UI theme ───────────────────────────────────────────────────────────────
BG = "#0D1B2A"
BG2 = "#162236"
FG = "#FFFFFF"
FG2 = "#B0BEC5"
ACCENT = "#00D4FF"
BTN_BG = "#1A3050"
BTN_HOVER = "#1E4060"
GREEN = "#00C896"
RED = "#FF4757"
YELLOW = "#FFD32A"

# ── Scaled fonts ───────────────────────────────────────────────────────────
FONT_TITLE  = ("Segoe UI", _s(22), "bold")
FONT_HEADER = ("Segoe UI", _s(16), "bold")
FONT_BODY   = ("Segoe UI", _s(13))
FONT_SMALL  = ("Segoe UI", _s(11))
FONT_BTN    = ("Segoe UI", _s(13), "bold")

# ── Scaled padding/sizing helpers ──────────────────────────────────────────
PAD_LG  = _s(24)   # large padding
PAD_MD  = _s(16)   # medium padding
PAD_SM  = _s(8)    # small padding
NAV_W   = _s(130)  # left nav bar width
BTN_H   = _s(42)   # button height

WIN_W = SCREEN_W
WIN_H = SCREEN_H

# Gaze controller defaults
DWELL_TIME_DEFAULT = 0.8
DWELL_RADIUS = 60
CAMERA_INDEX = 0

# Face recognition
FACE_DISTANCE_THRESHOLD = 0.75
