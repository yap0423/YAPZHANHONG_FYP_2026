"""
Module J — Screen 8 — Communication Pad / Virtual Keyboard.
Mobile-style QWERTY keyboard with dwell selection and word prediction.
Three views: alpha (default), numbers/symbols, extended symbols.
Each key is a circle with a dwell-progress arc ring.
"""

import tkinter as tk
import pyautogui
import pyperclip
import time
from typing import Optional

from eyeremote import config, notification
from eyeremote.gaze_controller import controller
from eyeremote.ui.widgets import DwellButton

# ── Word prediction ─────────────────────────────────────────────────────────

def _build_predictor():
    """Build frequency-sorted prefix predictor + NLTK bigram next-word predictor."""
    import collections

    # Load frequency dictionary for prefix completion
    freq: list[tuple[str, int]] = []
    try:
        import pkg_resources
        dict_path = pkg_resources.resource_filename(
            "symspellpy", "frequency_dictionary_en_82_765.txt"
        )
        with open(dict_path, encoding="utf-8") as f:
            for line in f:
                parts = line.strip().split()
                if len(parts) == 2:
                    freq.append((parts[0], int(parts[1])))
        # Already sorted by frequency descending in the file
    except Exception:
        _wl = "the and you that was for are with have this from or what will your can there please thank help yes no okay".split()
        freq = [(w, 1) for w in _wl]

    # Build bigram counts from NLTK reuters corpus
    bigrams: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    try:
        from nltk.corpus import reuters
        from nltk import bigrams as nltk_bigrams
        words = [w.lower() for w in reuters.words() if w.isalpha()]
        for w1, w2 in nltk_bigrams(words):
            bigrams[w1][w2] += 1
    except Exception:
        pass

    def prefix_fn(prefix: str, n: int = 4) -> list[str]:
        if not prefix:
            return []
        p = prefix.lower()
        return [w for w, _ in freq if w.startswith(p)][:n]

    def nextword_fn(prev: str, n: int = 4) -> list[str]:
        if not prev or not bigrams:
            return []
        counter = bigrams.get(prev.lower(), collections.Counter())
        return [w for w, _ in counter.most_common(n)]

    return prefix_fn, nextword_fn


_predict_prefix, _predict_next = _build_predictor()


# ── Key layouts (mobile-style) ───────────────────────────────────────────────

# Alpha view — lowercase by default; ⇧ toggles case
_ROWS_ALPHA = [
    ["q","w","e","r","t","y","u","i","o","p"],
    ["a","s","d","f","g","h","j","k","l"],
    ["⇧","z","x","c","v","b","n","m","⌫"],
    ["?123",",","SPACE",".","↵"],
]

# Number / symbol view
_ROWS_NUM = [
    ["1","2","3","4","5","6","7","8","9","0"],
    ["@","#","$","%","&","-","+","(",")","∕"],
    ["=\\<","*",'"',"'",":",";",'!',"?","⌫"],
    ["ABC",",","SPACE",".","↵"],
]

# Extended symbol view
_ROWS_SYM = [
    ["~","`","|","•","√","π","÷","×","¶","△"],
    ["£","¢","€","¥","^","°","=","{","}","\\"],
    ["123","←","→","[","]","<",">","_","⌫"],
    ["ABC",",","SPACE",".","↵"],
]

# Action row — appended below every keyboard view
_ROWS_ACTION = [["◀","▶","🔊 Speak","Copy","Paste","Cut","All","Clear"]]

# Keys that should render as special accent-coloured function keys
_FUNC_KEYS = {"⇧","⌫","↵","?123","ABC","=\\<","123","SPACE",
              "◀","▶","🔊 Speak","Copy","Paste","Cut","All","Clear"}

_KEY_D   = 100       # key size (width = height for normal keys)
_FUNC_W  = 108       # wider rect for function keys (⇧, ⌫, ↵)
_MODE_W  = 116       # width for mode-switch keys (?123, ABC, =\<, 123)
_SPACE_W = 340       # space bar
_GAP_CM  = "0.5c"   # gap between keys — resolved to pixels at build time


# ── Single key widget ────────────────────────────────────────────────────────

_KEY_OUTLINE_PAD = 2   # gap between key edge and progress line
_KEY_OUTLINE_W   = 4
_KEY_PROGRESS_COLOR = "#006400"   # dark green
_KEY_SCALE       = 1.5  # instant enlarge on hover

class _DwellKey(tk.Canvas):
    """Rectangular key: snaps larger on hover, green progress line traces outside border."""

    def __init__(self, master, label: str, on_press, dwell_time: float = 0.8, **kwargs):
        self._is_space = (label == "SPACE")
        is_func  = label in ("⇧","⌫","↵")
        is_mode  = label in ("?123","ABC","=\\<","123")

        is_action = label in ("🔊 Speak", "Copy", "Paste", "Cut", "All", "Clear", "◀", "▶")
        if self._is_space:
            bw, bh = _SPACE_W, _KEY_D
        elif is_mode:
            bw, bh = _MODE_W, _KEY_D
        elif is_func:
            bw, bh = _FUNC_W, _KEY_D
        elif is_action:
            bw, bh = _FUNC_W, _KEY_D
        else:
            bw, bh = _KEY_D, _KEY_D

        self._base_w = bw
        self._base_h = bh
        pad = _KEY_OUTLINE_PAD + _KEY_OUTLINE_W
        cw = bw + pad * 2
        ch = bh + pad * 2

        super().__init__(master, width=cw, height=ch,
                         bg=config.BG, highlightthickness=0, **kwargs)
        self.label = label
        self._on_press  = on_press
        self._dwell_time = dwell_time
        self._hover_start: Optional[float] = None
        self._progress  = 0.0
        self._hovered   = False
        self._is_func   = label in _FUNC_KEYS
        self._anim_id   = None
        self._draw()
        self.bind("<Enter>",    self._enter)
        self.bind("<Leave>",    self._leave)
        self.bind("<Button-1>", lambda _: self._fire())

    def _idle_bg(self):
        return config.BG2 if self._is_func else config.BTN_BG

    def _draw(self):
        self.delete("all")
        cw = int(self["width"])
        ch = int(self["height"])
        pad = _KEY_OUTLINE_PAD + _KEY_OUTLINE_W

        # Key background rect
        bg = config.BTN_HOVER if self._hovered else self._idle_bg()
        self.create_rectangle(pad, pad, cw - pad, ch - pad, fill=bg, outline="")

        # Label
        disp = "space" if self._is_space else self.label
        fg   = config.ACCENT if self._is_func else config.FG
        font = ("Segoe UI", 13, "bold") if self._is_func else ("Segoe UI", 16)
        self.create_text(cw // 2, ch // 2, text=disp, fill=fg, font=font)

        # Progress line outside key border
        if self._progress > 0.01:
            lw   = _KEY_OUTLINE_W
            half = lw // 2
            x1, y1 = half, half
            x2, y2 = cw - half, ch - half
            edges   = [(x1,y1,x2,y1),(x2,y1,x2,y2),(x2,y2,x1,y2),(x1,y2,x1,y1)]
            lengths = [x2-x1, y2-y1, x2-x1, y2-y1]
            dist    = self._progress * sum(lengths)
            for (ex1,ey1,ex2,ey2), seg in zip(edges, lengths):
                if dist <= 0:
                    break
                if dist >= seg:
                    self.create_line(ex1,ey1,ex2,ey2, fill=_KEY_PROGRESS_COLOR, width=lw, capstyle="butt")
                    dist -= seg
                else:
                    t = dist / seg
                    self.create_line(ex1,ey1, ex1+(ex2-ex1)*t, ey1+(ey2-ey1)*t,
                                     fill=_KEY_PROGRESS_COLOR, width=lw, capstyle="butt")
                    break

    def _enter(self, _=None):
        self._hovered     = True
        self._hover_start = time.perf_counter()
        self._animate()

    def _leave(self, _=None):
        self._hovered     = False
        self._hover_start = None
        self._progress    = 0.0
        if self._anim_id:
            self.after_cancel(self._anim_id)
            self._anim_id = None
        pad = _KEY_OUTLINE_PAD + _KEY_OUTLINE_W
        tk.Canvas.configure(self, width=self._base_w + pad*2, height=self._base_h + pad*2)
        self._draw()

    def _animate(self):
        if not self._hovered or self._hover_start is None:
            return
        elapsed       = time.perf_counter() - self._hover_start
        self._progress = min(elapsed / self._dwell_time, 1.0)
        self._draw()
        if self._progress >= 1.0:
            self._fire()
            return
        self._anim_id = self.after(30, self._animate)

    def _fire(self):
        self._hovered     = False
        self._hover_start = None
        self._progress    = 0.0
        if self._anim_id:
            self.after_cancel(self._anim_id)
            self._anim_id = None
        pad = _KEY_OUTLINE_PAD + _KEY_OUTLINE_W
        tk.Canvas.configure(self, width=self._base_w + pad*2, height=self._base_h + pad*2)
        self._draw()
        self._on_press(self.label)

    def gaze_enter(self):
        if not self._hovered:
            self._enter()

    def gaze_leave(self):
        if self._hovered:
            self._leave()

    def update_label(self, text: str):
        self.label = text
        self._draw()


# ── Keyboard panel ───────────────────────────────────────────────────────────

class KeyboardPanel(tk.Frame):
    """Module J — Communication Pad panel."""

    # view modes
    _MODE_ALPHA = "alpha"
    _MODE_NUM   = "num"
    _MODE_SYM   = "sym"

    def __init__(self, master, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._shift  = False
        self._mode   = self._MODE_ALPHA
        self._kb_frame: Optional[tk.Frame] = None
        self._key_widgets: dict[str, _DwellKey] = {}
        self._build_ui()

    # ── UI skeleton ──────────────────────────────────────────────────────────

    def _build_ui(self):
        tk.Label(self, text="Communication Pad", bg=config.BG, fg=config.ACCENT,
                 font=config.FONT_HEADER).pack(anchor="w", padx=12, pady=(6, 2))

        # Text display
        txt_frame = tk.Frame(self, bg=config.BG2)
        txt_frame.pack(fill="x", padx=10, pady=4)
        self._textbox = tk.Text(
            txt_frame, height=3, bg=config.BG2, fg=config.FG,
            insertbackground=config.FG, relief="flat",
            font=("Segoe UI", 13), wrap="word",
            highlightthickness=0,
        )
        self._textbox.pack(fill="x", padx=4, pady=4)
        self._textbox.bind("<Map>", lambda _: self._textbox.focus_set())

        # Word prediction strip
        pred_frame = tk.Frame(self, bg=config.BG)
        pred_frame.pack(fill="x", padx=10, pady=(2, 0))
        self._pred_btns: list[DwellButton] = []
        for i in range(4):
            btn = DwellButton(
                pred_frame, text="", bg=config.BG2, fg=config.ACCENT,
                font=config.FONT_SMALL, padx=8, pady=3,
                command=lambda idx=i: self._insert_prediction(idx),
            )
            btn.pack(side="left", padx=3)
            self._pred_btns.append(btn)
        self._textbox.bind("<KeyRelease>", lambda _: self._update_predictions())

        # Keyboard container — at the bottom
        self._kb_container = tk.Frame(self, bg=config.BG)
        self._kb_container.pack(side="bottom", pady=4)
        self._build_keyboard()

    def _build_keyboard(self):
        # Destroy previous keys
        for w in self._kb_container.winfo_children():
            w.destroy()
        self._key_widgets.clear()

        rows = {
            self._MODE_ALPHA: _ROWS_ALPHA,
            self._MODE_NUM:   _ROWS_NUM,
            self._MODE_SYM:   _ROWS_SYM,
        }[self._mode]

        dwell    = controller.dwell_time if controller else 0.8
        half_gap = int(self.winfo_fpixels(_GAP_CM)) // 2

        # Build all keys without triggering intermediate redraws
        self._kb_container.pack_propagate(False)
        for row_keys in _ROWS_ACTION + rows:
            row_frame = tk.Frame(self._kb_container, bg=config.BG)
            row_frame.pack(pady=half_gap)
            for k in row_keys:
                key = _DwellKey(row_frame, k, self._key_press, dwell_time=dwell)
                key.pack(side="left", padx=half_gap)
                self._key_widgets[k] = key
        self._kb_container.pack_propagate(True)

        # Apply current shift state to alpha labels
        if self._mode == self._MODE_ALPHA:
            self._refresh_alpha_labels()

    # ── Key press handler ─────────────────────────────────────────────────────

    def _key_press(self, label: str):
        from eyeremote.notification import _audio_enabled
        notification.beep(_audio_enabled(), kind="click")

        # Mode switches
        if label == "?123":
            self._mode = self._MODE_NUM
            self._build_keyboard()
            return
        if label in ("ABC",):
            self._mode = self._MODE_ALPHA
            self._build_keyboard()
            return
        if label == "=\\<":
            self._mode = self._MODE_SYM
            self._build_keyboard()
            return
        if label == "123":
            self._mode = self._MODE_NUM
            self._build_keyboard()
            return

        # Shift toggle (alpha mode only)
        if label == "⇧":
            self._shift = not self._shift
            self._refresh_alpha_labels()
            return

        # Backspace
        if label == "⌫":
            self._textbox.delete("insert-1c", "insert")
            self._update_predictions()
            return

        # Enter
        if label == "↵":
            self._textbox.insert("insert", "\n")
            return

        # Space
        if label == "SPACE":
            self._textbox.insert("insert", " ")
            self._update_predictions()
            return

        # Action row
        _actions = {
            "◀":        self._cursor_back,
            "▶":        self._cursor_next,
            "🔊 Speak": self._speak,
            "Copy":     self._copy,
            "Paste":    self._paste,
            "Cut":      self._cut,
            "All":      self._select_all,
            "Clear":    self._clear,
        }
        if label in _actions:
            _actions[label]()
            return

        # Regular character
        char = label
        if self._mode == self._MODE_ALPHA and len(char) == 1 and char.isalpha():
            char = char.upper() if self._shift else char.lower()
            if self._shift:
                self._shift = False
                self._refresh_alpha_labels()

        self._textbox.insert("insert", char)
        self._update_predictions()

    def _send_key(self, key: str):
        # Move focus away from textbox before sending so pyautogui
        # doesn't double-insert into it, then restore focus after
        self.focus_set()
        self.update()
        try:
            pyautogui.press(key)
        except Exception:
            pass
        self._textbox.focus_set()

    def _refresh_alpha_labels(self):
        for k, w in self._key_widgets.items():
            if len(k) == 1 and k.isalpha():
                w.update_label(k.upper() if self._shift else k.lower())
        # Tint shift key when active — just redraw it
        if "⇧" in self._key_widgets:
            self._key_widgets["⇧"]._draw()

    # ── Word prediction ───────────────────────────────────────────────────────

    def _current_word(self) -> str:
        text  = self._textbox.get("1.0", "insert")
        parts = text.split()
        return parts[-1] if parts else ""

    def _update_predictions(self):
        word = self._current_word()
        if word:
            preds = _predict_prefix(word)
        else:
            # No current word — suggest next word based on previous
            text = self._textbox.get("1.0", "insert").rstrip()
            prev = text.split()[-1] if text.split() else ""
            preds = _predict_next(prev)
        for i, btn in enumerate(self._pred_btns):
            if i < len(preds):
                btn.config(text=preds[i], state="normal")
            else:
                btn.config(text="", state="disabled")

    def _insert_prediction(self, idx: int):
        word = self._current_word()
        pred = self._pred_btns[idx]._text
        if not pred:
            return
        start = "insert-%dc" % len(word)
        self._textbox.delete(start, "insert")
        self._textbox.insert("insert", pred + " ")
        pyautogui.hotkey("ctrl", "shift", "left")
        pyautogui.typewrite(pred + " ", interval=0)
        self._update_predictions()

    # ── Cursor navigation ─────────────────────────────────────────────────────

    def _cursor_back(self):
        self._textbox.mark_set("insert", "insert-1c")
        self._textbox.see("insert")
        self._update_predictions()

    def _cursor_next(self):
        self._textbox.mark_set("insert", "insert+1c")
        self._textbox.see("insert")
        self._update_predictions()

    def _speak(self):
        text = self._textbox.get("1.0", "end-1c").strip()
        if not text:
            return
        import threading, subprocess, sys
        def _run():
            try:
                # pyttsx3 SAPI5 requires a COM message loop — run in a fresh subprocess
                # to avoid the silent no-op that happens in a daemon thread
                script = (
                    "import pyttsx3, sys\n"
                    "e=pyttsx3.init()\n"
                    f"e.say({repr(text)})\n"
                    "e.runAndWait()\n"
                    "e.stop()\n"
                )
                subprocess.run([sys.executable, "-c", script], timeout=30)
            except Exception:
                pass
        threading.Thread(target=_run, daemon=True).start()

    # ── Text actions ──────────────────────────────────────────────────────────

    def _copy(self):
        try:
            text = self._textbox.get(tk.SEL_FIRST, tk.SEL_LAST)
        except tk.TclError:
            text = self._textbox.get("1.0", "end-1c")
        pyperclip.copy(text)
        notification.toast("Copied to clipboard", "success")

    def _paste(self):
        text = pyperclip.paste()
        self._textbox.insert("insert", text)
        pyautogui.hotkey("ctrl", "v")

    def _cut(self):
        try:
            text = self._textbox.get(tk.SEL_FIRST, tk.SEL_LAST)
            self._textbox.delete(tk.SEL_FIRST, tk.SEL_LAST)
        except tk.TclError:
            text = self._textbox.get("1.0", "end-1c")
            self._textbox.delete("1.0", tk.END)
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "x")
        notification.toast("Cut to clipboard", "info")

    def _select_all(self):
        self._textbox.tag_add(tk.SEL, "1.0", tk.END)
        pyautogui.hotkey("ctrl", "a")

    def _undo(self):
        try:
            self._textbox.edit_undo()
        except Exception:
            pass
        pyautogui.hotkey("ctrl", "z")

    def _clear(self):
        self._textbox.delete("1.0", tk.END)
        self._update_predictions()
        notification.toast("Text cleared", "info")
