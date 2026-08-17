"""
Magnifier — wraps the Windows built-in Magnifier (magnify.exe).
Toggle on/off via double blink gesture.
"""

from __future__ import annotations

import subprocess
import tkinter as tk
import ctypes
import winreg


def _set_fullscreen_200():
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\ScreenMagnifier", 0, winreg.KEY_WRITE)
        winreg.SetValueEx(key, "MagnificationMode", 0, winreg.REG_DWORD, 3)   # full screen
        winreg.SetValueEx(key, "Magnification",     0, winreg.REG_DWORD, 200) # 200%
        winreg.CloseKey(key)
    except Exception:
        pass


def _is_magnifier_running() -> bool:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq Magnify.exe", "/NH"],
            stderr=subprocess.DEVNULL
        ).decode()
        return "Magnify.exe" in out
    except Exception:
        return False


class Magnifier:
    def __init__(self, root: tk.Tk):
        self._root = root

    def update_gaze(self, x: int, y: int) -> None:
        pass

    def toggle(self) -> None:
        if _is_magnifier_running():
            self.hide()
        else:
            self.show()

    def show(self) -> None:
        ctypes.windll.shell32.ShellExecuteW(None, "open", "magnify.exe", None, None, 1)

    def hide(self) -> None:
        subprocess.call(
            ["taskkill", "/F", "/IM", "Magnify.exe"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
