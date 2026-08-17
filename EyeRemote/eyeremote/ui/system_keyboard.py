"""
Floating on-screen keyboard — same key design as KeyboardPanel.
Toggled via FloatingToolbar keyboard tool. Keys send via SendInput to the
last non-EyeRemote foreground window.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import threading
import time
import tkinter as tk
from typing import Optional

import pyautogui
import win32gui
import win32process
import win32api

from eyeremote import config, notification
from eyeremote.ui.panels.keyboard import (
    _DwellKey, _ROWS_ALPHA, _ROWS_NUM, _ROWS_SYM, _ROWS_ACTION,
    _KEY_OUTLINE_PAD, _KEY_OUTLINE_W,
)

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0

_OWN_PID = os.getpid()

# ── Track last external foreground window ─────────────────────────────────────

_last_ext_hwnd: int = 0
_tracker_started = False

def _start_tracker():
    global _tracker_started
    if _tracker_started:
        return
    _tracker_started = True
    def _run():
        global _last_ext_hwnd
        while True:
            try:
                hwnd = win32gui.GetForegroundWindow()
                if hwnd:
                    _, pid = win32process.GetWindowThreadProcessId(hwnd)
                    if pid != _OWN_PID:
                        _last_ext_hwnd = hwnd
            except Exception:
                pass
            time.sleep(0.3)
    threading.Thread(target=_run, daemon=True, name="FgTracker").start()

# ── SendInput helpers ─────────────────────────────────────────────────────────

_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_KEYUP   = 0x0002
_INPUT_KEYBOARD    = 1

class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk",         ctypes.c_ushort),
        ("wScan",       ctypes.c_ushort),
        ("dwFlags",     ctypes.c_ulong),
        ("time",        ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]

class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("ki", _KEYBDINPUT)]

def _send_char(char: str):
    for c in char:
        code = ord(c)
        for flags in (0, _KEYEVENTF_KEYUP):
            inp = _INPUT(type=_INPUT_KEYBOARD,
                         ki=_KEYBDINPUT(wVk=0, wScan=code,
                                        dwFlags=_KEYEVENTF_UNICODE | flags,
                                        time=0, dwExtraInfo=None))
            ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))

def _send_vk(vk: int):
    for flags in (0, _KEYEVENTF_KEYUP):
        inp = _INPUT(type=_INPUT_KEYBOARD,
                     ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags,
                                    time=0, dwExtraInfo=None))
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))

WM_KEYDOWN = 0x0100
WM_KEYUP   = 0x0101
WM_CHAR    = 0x0102

def _post_char(hwnd: int, code: int):
    """Post WM_CHAR directly to a window — no focus change needed."""
    lParam = (1) | (code << 16)   # repeat=1, scan code embedded
    win32api.PostMessage(hwnd, WM_CHAR, code, 1)

def _post_vk(hwnd: int, vk: int):
    """Post WM_KEYDOWN + WM_KEYUP for a virtual key directly to a window."""
    win32api.PostMessage(hwnd, WM_KEYDOWN, vk, 1)
    win32api.PostMessage(hwnd, WM_KEYUP,   vk, 0xC0000001)

def _get_focused_child(hwnd: int) -> int:
    """Return the focused child control inside hwnd (e.g. Word's _WwG pane)."""
    try:
        cur_tid  = win32api.GetCurrentThreadId()
        tgt_tid, _ = win32process.GetWindowThreadProcessId(hwnd)
        win32process.AttachThreadInput(cur_tid, tgt_tid, True)
        focused = ctypes.windll.user32.GetFocus()
        win32process.AttachThreadInput(cur_tid, tgt_tid, False)
        if focused and focused != hwnd:
            return focused
    except Exception:
        pass
    return 0

def _force_foreground(hwnd: int) -> bool:
    """Bring hwnd to foreground using AttachThreadInput trick."""
    try:
        if not win32gui.IsWindow(hwnd):
            return False
        cur_tid  = win32api.GetCurrentThreadId()
        fg_hwnd  = win32gui.GetForegroundWindow()
        fg_tid, _ = win32process.GetWindowThreadProcessId(fg_hwnd)
        tgt_tid, _ = win32process.GetWindowThreadProcessId(hwnd)
        if fg_tid != cur_tid:
            win32process.AttachThreadInput(cur_tid, fg_tid, True)
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        ctypes.windll.user32.BringWindowToTop(hwnd)
        if fg_tid != cur_tid:
            win32process.AttachThreadInput(cur_tid, fg_tid, False)
        return True
    except Exception:
        return False

_GAP = 4


# ── Keyboard class ────────────────────────────────────────────────────────────

class SystemKeyboard:
    _MODE_ALPHA = "alpha"
    _MODE_NUM   = "num"
    _MODE_SYM   = "sym"

    def __init__(self, root: tk.Tk):
        self._root = root
        self._win: Optional[tk.Toplevel] = None
        self._shift = False
        self._mode  = self._MODE_ALPHA
        self._visible = False
        self._position_hint = "bottom"
        self._key_widgets: dict[str, _DwellKey] = {}
        _start_tracker()

    # ── Show / hide / toggle ──────────────────────────────────────────────────

    def toggle(self):
        if self._visible:
            self.hide()
        else:
            self.show()

    def show(self, position: str = "bottom"):
        self._position_hint = position
        if self._visible:
            self._position()
            return
        self._visible = True
        self._create()

    def hide(self):
        if not self._visible:
            return
        self._visible = False
        self._destroy()

    # ── Window lifecycle ──────────────────────────────────────────────────────

    def _create(self):
        if self._win:
            return
        self._win = tk.Toplevel(self._root)
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.attributes("-alpha", 0.97)
        self._win.configure(bg=config.BG)
        self._build()
        self._position()
        self._apply_noactivate()

    def _apply_noactivate(self):
        if not self._win:
            return
        self._win.update_idletasks()
        GWL_EXSTYLE      = -20
        GA_ROOT          = 2
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOOLWINDOW = 0x00000080
        SWP_FLAGS        = 0x0002 | 0x0001 | 0x0004 | 0x0020  # NOMOVE|NOSIZE|NOZORDER|FRAMECHANGED
        inner = self._win.winfo_id()
        hwnd  = ctypes.windll.user32.GetAncestor(inner, GA_ROOT) or inner
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                                             style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FLAGS)

    def _destroy(self):
        if self._win:
            self._win.destroy()
            self._win = None
        self._key_widgets.clear()

    def _position(self):
        if not self._win:
            return
        self._win.update_idletasks()
        sw = self._win.winfo_screenwidth()
        sh = self._win.winfo_screenheight()
        w  = self._win.winfo_reqwidth()
        h  = self._win.winfo_reqheight()
        x  = (sw - w) // 2
        y  = 48 if self._position_hint == "top" else sh - h - 48
        self._win.geometry(f"{w}x{h}+{x}+{y}")

    # ── Build keys ────────────────────────────────────────────────────────────

    def _build(self):
        if not self._win:
            return
        for c in self._win.winfo_children():
            c.destroy()
        self._key_widgets.clear()

        rows = {self._MODE_ALPHA: _ROWS_ALPHA,
                self._MODE_NUM:   _ROWS_NUM,
                self._MODE_SYM:   _ROWS_SYM}[self._mode]

        try:
            from eyeremote.gaze_controller import controller
            dwell = controller.dwell_time
        except Exception:
            dwell = 0.8

        for row in _ROWS_ACTION + rows:
            rf = tk.Frame(self._win, bg=config.BG)
            rf.pack(pady=_GAP // 2, padx=_GAP)
            for raw_label in row:
                label = self._display_label(raw_label)
                key = _DwellKey(rf, label=label, on_press=self._on_key, dwell_time=dwell)
                key.unbind("<Button-1>")   # hover-dwell fires the key; don't also fire on gaze click
                key.pack(side="left", padx=_GAP // 2)
                self._key_widgets[raw_label] = key

        self._position()

    def _display_label(self, raw: str) -> str:
        if self._mode == self._MODE_ALPHA and len(raw) == 1 and raw.isalpha():
            return raw.upper() if self._shift else raw.lower()
        return raw

    # ── Key handler ───────────────────────────────────────────────────────────

    def _on_key(self, label: str):
        from eyeremote.notification import _audio_enabled
        notification.beep(_audio_enabled(), kind="click")

        raw = self._raw_key(label)

        # Action row — send shortcuts to external window
        _action_fns = {
            "◀":        lambda: threading.Thread(target=lambda: pyautogui.press('left'),          daemon=True).start(),
            "▶":        lambda: threading.Thread(target=lambda: pyautogui.press('right'),         daemon=True).start(),
            "🔊 Speak": lambda: threading.Thread(target=self._speak_clipboard,                    daemon=True).start(),
            "Copy":     lambda: threading.Thread(target=lambda: self._do_hotkey('ctrl', 'c'),     daemon=True).start(),
            "Paste":    lambda: threading.Thread(target=lambda: self._do_hotkey('ctrl', 'v'),     daemon=True).start(),
            "Cut":      lambda: threading.Thread(target=lambda: self._do_hotkey('ctrl', 'x'),     daemon=True).start(),
            "All":      lambda: threading.Thread(target=lambda: self._do_hotkey('ctrl', 'a'),     daemon=True).start(),
            "Clear":    lambda: threading.Thread(target=self._do_clear,                           daemon=True).start(),
        }
        if raw in _action_fns:
            _action_fns[raw]()
            return

        # Mode / shift switches — no keystroke needed
        if raw == "⇧":
            self._shift = not self._shift
            self._refresh_labels()
            return
        if raw == "?123":
            self._mode = self._MODE_NUM;  self._build(); return
        if raw == "ABC":
            self._mode = self._MODE_ALPHA; self._build(); return
        if raw == "=\\<":
            self._mode = self._MODE_SYM;  self._build(); return
        if raw == "123":
            self._mode = self._MODE_NUM;  self._build(); return

        # Schedule actual send on next tick so hover animation finishes first
        char = label
        if self._shift:
            self._shift = False
            self._refresh_labels()
        self._root.after(20, lambda r=raw, c=char: self._send(r, c))

    def _send(self, raw: str, char: str):
        threading.Thread(target=self._do_send, args=(raw, char),
                         daemon=True, name="KbSend").start()

    def _do_send(self, raw: str, char: str):
        target = _last_ext_hwnd
        if not target:
            return

        # Find the focused child control inside target (e.g. Word's _WwG pane)
        focused = _get_focused_child(target)
        dest = focused if focused else target

        if raw == "⌫":
            _post_vk(dest, 0x08)
        elif raw == "↵":
            _post_vk(dest, 0x0D)
        elif raw == "SPACE":
            _post_char(dest, 0x20)
        else:
            for c in char:
                _post_char(dest, ord(c))

    def _do_vk(self, vk: int):
        _send_vk(vk)

    def _do_hotkey(self, *keys: str):
        import time as _t
        _t.sleep(0.05)
        pyautogui.hotkey(*keys)

    def _do_clear(self):
        import time as _t
        pyautogui.hotkey('ctrl', 'a')
        _t.sleep(0.1)
        pyautogui.press('delete')

    def _speak_clipboard(self):
        import threading, subprocess, sys
        try:
            import pyperclip
            text = pyperclip.paste()
        except Exception:
            return
        if not text:
            return
        def _run():
            try:
                script = (
                    "import pyttsx3\n"
                    "e=pyttsx3.init()\n"
                    f"e.say({repr(text)})\n"
                    "e.runAndWait()\ne.stop()\n"
                )
                subprocess.run([sys.executable, "-c", script], timeout=30)
            except Exception:
                pass
        threading.Thread(target=_run, daemon=True, name="SysKbSpeak").start()

    def _raw_key(self, display: str) -> str:
        # Check action row first
        for row in _ROWS_ACTION:
            for raw in row:
                if raw == display:
                    return raw
        rows = {self._MODE_ALPHA: _ROWS_ALPHA,
                self._MODE_NUM:   _ROWS_NUM,
                self._MODE_SYM:   _ROWS_SYM}[self._mode]
        for row in rows:
            for raw in row:
                if self._display_label(raw) == display:
                    return raw
        return display

    def _refresh_labels(self):
        rows = {self._MODE_ALPHA: _ROWS_ALPHA,
                self._MODE_NUM:   _ROWS_NUM,
                self._MODE_SYM:   _ROWS_SYM}[self._mode]
        for row in rows:
            for raw in row:
                w = self._key_widgets.get(raw)
                if w:
                    w.update_label(self._display_label(raw))
