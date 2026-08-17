"""
Module B — Notification and Feedback.
Provides non-intrusive toast messages and optional audio beep.
"""

import threading
import tkinter as tk
from typing import Optional

from eyeremote import config

_root_ref: Optional[tk.Misc] = None


def set_root(root: tk.Misc) -> None:
    global _root_ref
    _root_ref = root


def _audio_enabled() -> bool:
    """Check controller's audio_enabled flag; default True if not available."""
    try:
        from eyeremote.gaze_controller import controller
        return controller.audio_enabled
    except Exception:
        return True


def toast(message: str, kind: str = "info", duration_ms: int = 2500, beep: bool = True) -> None:
    """Show a small auto-dismissing overlay notification with optional audio."""
    if _root_ref is None:
        return
    if beep and _audio_enabled():
        _root_ref.after(0, lambda: _play_tone(kind))
    _root_ref.after(0, lambda: _show_toast(message, kind, duration_ms))


def _show_toast(message: str, kind: str, duration_ms: int) -> None:
    colors = {
        "info":    config.ACCENT,
        "success": config.GREEN,
        "warning": config.YELLOW,
        "error":   config.RED,
    }
    color = colors.get(kind, config.ACCENT)

    win = tk.Toplevel(_root_ref)
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.attributes("-alpha", 0.92)
    win.configure(bg=config.BG2)

    tk.Label(
        win, text=message, bg=config.BG2, fg=color,
        font=config.FONT_SMALL, padx=18, pady=10,
        wraplength=320,
    ).pack()
    tk.Frame(win, bg=color, height=3).pack(fill="x")

    # Position bottom-right
    win.update_idletasks()
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    win.geometry(f"{w}x{h}+{sw - w - 24}+{sh - h - 60}")

    def _fade_out():
        try:
            alpha = win.attributes("-alpha")
            if alpha > 0.05:
                win.attributes("-alpha", alpha - 0.05)
                win.after(30, _fade_out)
            else:
                win.destroy()
        except tk.TclError:
            pass

    win.after(duration_ms, _fade_out)


# ── Audio ──────────────────────────────────────────────────────────────────────

# (freq_hz, duration_ms) per event kind
_TONES = {
    "success": [(880, 80), (1100, 100)],   # two rising tones
    "error":   [(400, 120), (300, 120)],   # two falling tones
    "warning": [(600, 100)],               # single mid tone
    "info":    [(880, 80)],                # single short tone
    "click":   None,                        # system click sound
    "scroll":  None,                        # system default beep (closest to scroll)
}


def beep(audio_enabled: bool = True, kind: str = "click") -> None:
    """Play audio feedback for the given event kind."""
    if not audio_enabled:
        return
    threading.Thread(target=_play_tone, args=(kind,), daemon=True).start()


def _play_tone(kind: str = "click") -> None:
    tones = _TONES.get(kind, _TONES["info"])
    try:
        import winsound
        if tones is None:
            alias = "SystemAsterisk" if kind == "scroll" else "SystemHand"
            winsound.PlaySound(alias, winsound.SND_ALIAS | winsound.SND_ASYNC)
        else:
            for freq, dur in tones:
                winsound.Beep(freq, dur)
    except Exception:
        try:
            import os
            os.system("echo \a")
        except Exception:
            pass
