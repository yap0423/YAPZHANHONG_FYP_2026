"""
EyeRemote — Webcam-based Gaze-Controlled System for Assistive Technology
Entry point.
"""

import sys
import os

# Make the process DPI-aware so tkinter uses physical pixels (fixes 125% scaling issue)
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

# Use the bundled eyetrax source (project-local, not the installed package)
_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

from eyeremote.ui.app import App


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
