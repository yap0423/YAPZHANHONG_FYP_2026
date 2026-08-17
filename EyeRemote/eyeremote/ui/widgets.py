"""
Shared UI widgets used across all screens.
"""

import time
import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Optional

from eyeremote import config

_DWELL_MS    = 1200        # fallback if controller not available
_ARC_COLOR   = "#006400"   # dark green
_ARC_W       = 4
_OUTLINE_PAD = 2   # gap between button edge and the progress line

_font_cache: dict = {}

def _get_font(spec) -> tkfont.Font:
    key = str(spec)
    if key not in _font_cache:
        if isinstance(spec, tuple) and len(spec) >= 2:
            _font_cache[key] = tkfont.Font(
                family=spec[0], size=spec[1],
                weight=spec[2] if len(spec) > 2 else "normal",
            )
        else:
            _font_cache[key] = tkfont.Font(font=spec)
    return _font_cache[key]


def _lerp_hex(c1: str, c2: str, t: float) -> str:
    def h(c):
        c = c.lstrip("#")
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    r1, g1, b1 = h(c1)
    r2, g2, b2 = h(c2)
    r = int(r1 + (r2 - r1) * t)
    g = int(g1 + (g2 - g1) * t)
    b = int(b1 + (b2 - b1) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


class DwellButton(tk.Canvas):
    """Canvas-based button: hover grows it + sweeps a progress arc around the border."""

    def __init__(self, master, text: str, command=None,
                 bg=None, fg=None, font=None, padx=12, pady=6,
                 accent=False, state="normal", grow_right=False,
                 grow=False, on_expand=None, on_collapse=None,
                 image=None, **kwargs):
        for k in ("activebackground", "activeforeground", "relief",
                  "cursor", "width", "bd", "highlightthickness"):
            kwargs.pop(k, None)

        self._cmd      = command
        self._bg       = bg   or (config.ACCENT if accent else config.BTN_BG)
        self._fg       = fg   or ("#0D1B2A"      if accent else config.FG)
        self._font     = font or config.FONT_BTN
        self._padx     = padx
        self._pady     = pady
        self._text     = text
        self._image    = image   # optional PhotoImage for icon display
        self._enabled    = (state != "disabled")
        self._grow_right = grow_right
        self._grow       = grow
        self._on_expand  = on_expand
        self._on_collapse = on_collapse
        self._hovered    = False
        self._orig_place = None   # saved slot position before hover
        self._cooldown = False
        self._anim_id  = None
        self._dwell_start = None
        self._progress = 0.0
        self._cur_bg   = self._bg

        # Size from font metrics (cached)
        fobj = _get_font(self._font)
        tw = fobj.measure(text)
        th = fobj.metrics("linespace")
        self._btn_w  = tw + padx * 2 + 12
        self._btn_h  = th + pady * 2 + 8
        # canvas is bigger to fit outside outline
        self._base_w = self._btn_w + (_OUTLINE_PAD + _ARC_W) * 2
        self._base_h = self._btn_h + (_OUTLINE_PAD + _ARC_W) * 2
        self._cw = self._base_w
        self._ch = self._base_h

        try:
            pbg = master.cget("bg")
        except Exception:
            pbg = config.BG

        super().__init__(master, width=self._cw, height=self._ch,
                         bg=pbg, highlightthickness=0, **kwargs)

        self._draw()
        self.bind("<Enter>",     self._on_enter)
        self.bind("<Leave>",     self._on_leave)
        self.bind("<Button-1>",  self._on_click_ev)
        self.bind("<Configure>", self._on_resize)

    # ── Drawing ────────────────────────────────────────────────────────────

    def _draw(self):
        self.delete("all")
        w, h = self._cw, self._ch
        pad = _OUTLINE_PAD + _ARC_W

        # Button rect inset from canvas edge (leaves room for outside outline)
        self.create_rectangle(pad, pad, w - pad, h - pad,
                              fill=self._cur_bg, outline="")

        # Icon or text centred on canvas
        if self._image is not None:
            self.create_image(w // 2, h // 2, image=self._image, anchor="center")
        else:
            fc = config.FG2 if not self._enabled else self._fg
            self.create_text(w // 2, h // 2, text=self._text,
                             fill=fc, font=self._font, anchor="center")

        # Progress line outside the button rect
        if self._progress > 0.01:
            self._draw_progress_outline(w, h, self._progress)

    def _draw_progress_outline(self, w, h, progress):
        lw = _ARC_W
        half = lw // 2
        pad = _OUTLINE_PAD + _ARC_W
        # Draw along the button rect border (always inside visible area)
        x1, y1 = pad + half, pad + half
        x2, y2 = w - pad - half, h - pad - half
        # Clockwise from top-left: top → right → bottom → left
        edges = [
            (x1, y1, x2, y1),  # top
            (x2, y1, x2, y2),  # right
            (x2, y2, x1, y2),  # bottom
            (x1, y2, x1, y1),  # left
        ]
        lengths = [x2 - x1, y2 - y1, x2 - x1, y2 - y1]
        perimeter = sum(lengths)
        remaining = progress * perimeter
        for (x1, y1, x2, y2), seg_len in zip(edges, lengths):
            if remaining <= 0:
                break
            if remaining >= seg_len:
                self.create_line(x1, y1, x2, y2,
                                 fill=_ARC_COLOR, width=lw, capstyle="butt")
                remaining -= seg_len
            else:
                t = remaining / seg_len
                self.create_line(x1, y1,
                                 x1 + (x2 - x1) * t,
                                 y1 + (y2 - y1) * t,
                                 fill=_ARC_COLOR, width=lw, capstyle="butt")
                break

    # ── Hover / dwell ──────────────────────────────────────────────────────

    def _on_enter(self, _=None):
        if not self._enabled or self._cooldown:
            return
        self._hovered     = True
        self._dwell_start = time.time()
        if self._grow:
            # Save original geometry (place or pack) before growing
            place_info = self.place_info()
            pack_info  = self.pack_info() if not place_info else None
            if place_info:
                self._gaze_orig_geo = ("place", place_info)
                self._orig_place = {
                    "x": int(place_info.get("x", 0)),
                    "y": int(place_info.get("y", 0)),
                    "width": int(place_info.get("width", self._base_w)),
                    "height": int(place_info.get("height", self._base_h)),
                }
            elif pack_info:
                self._gaze_orig_geo = ("pack", pack_info,
                                       self.winfo_width(), self.winfo_height())
                self._orig_place = None
            else:
                self._gaze_orig_geo = None
                self._orig_place = None
            # Instantly enlarge and raise above siblings
            self._cw = int(self._base_w * 2.0)
            self._ch = int(self._base_h * 2.0)
            self._place_resize(self._cw, self._ch)
            tk.Widget.lift(self)
            if self._on_expand:
                self._on_expand()
        self._animate()

    def _on_leave(self, _=None):
        self._hovered     = False
        self._dwell_start = None
        self._progress    = 0.0
        self._cur_bg      = self._bg
        self._cw          = self._base_w
        self._ch          = self._base_h
        if self._anim_id:
            self.after_cancel(self._anim_id)
            self._anim_id = None
        if self._grow:
            # Prefer gaze-saved geometry (pack or place) over mouse-hover _orig_place
            geo = getattr(self, "_gaze_orig_geo", None)
            if geo and geo[0] == "place":
                self.place_configure(**geo[1])
            elif geo and geo[0] == "pack":
                # Canvas was resized via configure — restore actual pre-hover size then repack
                orig_w = geo[2] if len(geo) > 2 else self._base_w
                orig_h = geo[3] if len(geo) > 3 else self._base_h
                tk.Canvas.configure(self, width=orig_w, height=orig_h)
                self.place_forget()
                self.pack(**{k: v for k, v in geo[1].items() if k not in ("in",)})
            elif self._orig_place:
                self.place_configure(**self._orig_place)
            else:
                tk.Canvas.configure(self, width=self._base_w, height=self._base_h)
            self._gaze_orig_geo = None
            self._orig_place = None
        if self._on_collapse:
            self._on_collapse()
        self._draw()

    def gaze_enter(self):
        """Start dwell from gaze with grow, saving original geometry manager."""
        if not self._enabled or self._cooldown or self._hovered:
            return
        self._hovered     = True
        self._dwell_start = time.time()
        if self._grow:
            # Save original geometry so we can restore it on leave
            place_info = self.place_info()
            pack_info  = self.pack_info() if not place_info else None
            if place_info:
                self._gaze_orig_geo = ("place", place_info)
                self._orig_place = {
                    "x": int(place_info.get("x", 0)),
                    "y": int(place_info.get("y", 0)),
                    "width": int(place_info.get("width", self._base_w)),
                    "height": int(place_info.get("height", self._base_h)),
                }
            elif pack_info:
                self._gaze_orig_geo = ("pack", pack_info)
                self._orig_place = None
            else:
                self._gaze_orig_geo = None
                self._orig_place = None
            self._cw = int(self._base_w * 2.0)
            self._ch = int(self._base_h * 2.0)
            self._place_resize(self._cw, self._ch)
            tk.Widget.lift(self)
            if self._on_expand:
                self._on_expand()
        self._animate()

    def gaze_leave(self):
        """End dwell from gaze, restoring original geometry."""
        if not self._hovered:
            return
        self._hovered     = False
        self._dwell_start = None
        self._progress    = 0.0
        self._cur_bg      = self._bg
        self._cw          = self._base_w
        self._ch          = self._base_h
        if self._anim_id:
            self.after_cancel(self._anim_id)
            self._anim_id = None
        if self._grow:
            geo = getattr(self, "_gaze_orig_geo", None)
            if geo and geo[0] == "place":
                self.place_configure(**geo[1])
            elif geo and geo[0] == "pack":
                orig_w = geo[2] if len(geo) > 2 else self._base_w
                orig_h = geo[3] if len(geo) > 3 else self._base_h
                tk.Canvas.configure(self, width=orig_w, height=orig_h)
                self.place_forget()
                self.pack(**{k: v for k, v in geo[1].items()
                             if k not in ("in",)})
            else:
                tk.Canvas.configure(self, width=self._base_w, height=self._base_h)
            self._gaze_orig_geo = None
            self._orig_place = None
            if self._on_collapse:
                self._on_collapse()
        self._draw()

    def _animate(self):
        if not self._hovered or self._dwell_start is None:
            return
        try:
            from eyeremote.gaze_controller import controller as _ctrl
            dwell_ms = int(getattr(_ctrl, "ui_hover_ms", _DWELL_MS))
        except Exception:
            dwell_ms = _DWELL_MS
        elapsed        = time.time() - self._dwell_start
        self._progress = min(elapsed / (dwell_ms / 1000), 1.0)
        self._cur_bg   = _lerp_hex(self._bg, "#FFFFFF", self._progress * 0.45)
        self._draw()
        if self._progress >= 1.0:
            self._on_leave()
            if self._cmd and self._enabled:
                self._cooldown = True
                self.after(800, lambda: setattr(self, "_cooldown", False))
                self._play_click()
                self._cmd()
            return
        self._anim_id = self.after(30, self._animate)

    def _on_resize(self, event):
        if not self._hovered:
            self._base_w = event.width
            self._base_h = event.height
            self._cw     = event.width
            self._ch     = event.height
            self._draw()

    def _place_resize(self, w, h):
        """Resize via place geometry manager if placed, else via configure."""
        info = self.place_info()
        if info:
            cur_x = int(info.get("x", 0))
            cur_y = int(info.get("y", 0))
            x = cur_x - (w - self._base_w) // 2
            y = cur_y - (h - self._base_h) // 2
            self.place_configure(relwidth="", relheight="", width=w, height=h, x=x, y=y)
        else:
            tk.Canvas.configure(self, width=w, height=h)

    def _on_click_ev(self, _=None):
        if self._cmd and self._enabled:
            self._on_leave()
            self._play_click()
            self._cmd()

    def _play_click(self):
        try:
            from eyeremote import notification
            from eyeremote.notification import _audio_enabled
            notification.beep(_audio_enabled(), kind="click")
        except Exception:
            pass

    # ── State / configure ──────────────────────────────────────────────────

    def configure(self, state=None, text=None, command=None, bg=None, fg=None, **kw):
        if state == "disabled":
            self._enabled = False
        elif state == "normal":
            self._enabled = True
        if text is not None:
            self._text = text
            # Recalculate size from new text
            fobj = _get_font(self._font)
            tw = fobj.measure(text)
            th = fobj.metrics("linespace")
            self._btn_w  = tw + self._padx * 2 + 12
            self._btn_h  = th + self._pady * 2 + 8
            self._base_w = self._btn_w + (_OUTLINE_PAD + _ARC_W) * 2
            self._base_h = self._btn_h + (_OUTLINE_PAD + _ARC_W) * 2
            self._cw = self._base_w
            self._ch = self._base_h
            tk.Canvas.configure(self, width=self._base_w, height=self._base_h)
        if command is not None:
            self._cmd = command
        if bg is not None:
            self._bg = bg
            self._cur_bg = bg
        if fg is not None:
            self._fg = fg
        self._draw()

    config = configure


def AccentButton(master, text, command=None, **kwargs):
    kwargs.pop("width", None)
    return DwellButton(master, text=text, command=command, accent=True, **kwargs)


def GhostButton(master, text, command=None, **kwargs):
    kwargs.pop("width", None)
    return DwellButton(master, text=text, command=command, accent=False, **kwargs)


class TitleBar(tk.Frame):
    def __init__(self, master, title: str,
                 back_cmd: Optional[Callable] = None, **kwargs):
        super().__init__(master, bg=config.BG2, padx=12, pady=8, **kwargs)

        if back_cmd:
            tk.Button(
                self, text="←", command=back_cmd,
                bg=config.BG2, fg=config.ACCENT,
                relief="flat", font=("Segoe UI", 14, "bold"),
                cursor="hand2", activebackground=config.BTN_HOVER,
                activeforeground=config.ACCENT, bd=0,
            ).pack(side="left", padx=(0, 6))

        tk.Label(
            self, text=title, bg=config.BG2, fg=config.FG,
            font=config.FONT_HEADER,
        ).pack(side="left")

        # Cyan bottom border
        tk.Frame(self, bg=config.ACCENT, height=2).place(
            relx=0, rely=1.0, relwidth=1.0, anchor="sw"
        )




class StyledEntry(tk.Entry):
    def __init__(self, master, **kwargs):
        super().__init__(
            master,
            bg=config.BG2,
            fg=config.FG,
            insertbackground=config.FG,
            relief="flat",
            highlightthickness=1,
            highlightbackground=config.BTN_BG,
            highlightcolor=config.ACCENT,
            **kwargs,
        )


class StatusDot(tk.Canvas):
    """Small coloured circle used as a status indicator."""

    def __init__(self, master, size: int = 10, **kwargs):
        super().__init__(master, width=size, height=size,
                         bg=config.BG2, highlightthickness=0, **kwargs)
        self._size = size
        self._oval = self.create_oval(1, 1, size - 1, size - 1, fill=config.FG2)

    def set_color(self, color: str):
        self.itemconfig(self._oval, fill=color)
