"""
Main application controller — owns the root Tk window and handles
screen transitions.
"""

import tkinter as tk
from typing import Optional

from eyeremote import config, notification
from eyeremote.database import init_db


class App(tk.Tk):
    def __init__(self):
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EyeRemote.App")
        except Exception:
            pass
        super().__init__()
        try:
            from pathlib import Path
            icon = Path(__file__).resolve().parent.parent.parent / "assets" / "icon.ico"
            if icon.exists():
                self.iconbitmap(str(icon))
        except Exception:
            pass
        init_db()
        import threading
        from eyeremote.camera_utils import detect_cameras
        from eyeremote.shared_camera import shared_camera

        def _detect_then_start():
            detect_cameras()
            shared_camera.start(0)

        threading.Thread(target=_detect_then_start, daemon=True, name="CamDetect").start()
        notification.set_root(self)

        # Wire event bus to tkinter so threadsafe=True handlers work
        from eyeremote.gaze_controller import controller
        controller.bus.set_tk_root(self)

        self.title("EyeRemote")
        self.resizable(True, True)
        self.configure(bg=config.BG)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.report_callback_exception = self._on_tk_error
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor DPI aware
        except Exception:
            pass
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        self.geometry(f"{sw}x{sh}+0+0")
        self.overrideredirect(True)

        # Shared state
        self.current_user_id: Optional[int] = None
        self.current_frame: Optional[tk.Frame] = None
        self.pending_user: Optional[dict] = None   # {"name": str, "embedding": bytes}

        self._show("entry")

    # ── Navigation ─────────────────────────────────────────────────────────

    def navigate(self, screen: str, **kwargs) -> None:
        if self.current_frame:
            if hasattr(self.current_frame, "_stop_camera"):
                try:
                    self.current_frame._stop_camera()
                except Exception:
                    pass
            self.current_frame.destroy()
        self._show(screen, **kwargs)

    def _show(self, screen: str, **kwargs) -> None:
        if screen == "entry":
            from eyeremote.ui.entry import EntryScreen
            frame = EntryScreen(self, **kwargs)
        elif screen == "guidance":
            from eyeremote.ui.guidance import GuidanceScreen
            frame = GuidanceScreen(self, **kwargs)
        elif screen == "register":
            from eyeremote.ui.register import RegisterScreen
            frame = RegisterScreen(self, **kwargs)
        elif screen == "calibration":
            from eyeremote.ui.calibration import CalibrationScreen
            frame = CalibrationScreen(self, **kwargs)
        elif screen == "main":
            from eyeremote.ui.loading import LoadingScreen
            frame = LoadingScreen(self, **kwargs)
        elif screen == "_main_ready":
            from eyeremote.ui.main_page import MainScreen
            frame = MainScreen(self, **kwargs)
        elif screen == "settings":
            from eyeremote.ui.settings import SettingsScreen
            frame = SettingsScreen(self, **kwargs)
        elif screen == "users":
            from eyeremote.ui.users import UsersScreen
            frame = UsersScreen(self, **kwargs)
        else:
            raise ValueError(f"Unknown screen: {screen}")

        frame.pack(fill="both", expand=True)
        self.current_frame = frame

    def _on_tk_error(self, exc, val, tb):
        import traceback, sys
        traceback.print_exception(exc, val, tb)
        with open("C:/Users/USER/Desktop/tk_error.txt", "a") as f:
            traceback.print_exception(exc, val, tb, file=f)

    def _on_close(self) -> None:
        from eyeremote.gaze_controller import controller
        from eyeremote.shared_camera import shared_camera
        controller.stop()
        shared_camera.stop()
        if self.current_frame:
            try:
                self.current_frame.destroy()
            except Exception:
                pass
        self.destroy()
