"""
Pipeline stages — each receives a PipelineData dict, transforms it,
and returns it (or None to drop the frame).

Stages also emit events onto the shared EventBus at key moments.

Stage order:
  GazeStage → SmoothingStage → GestureStage
"""

import math
import time
from abc import ABC, abstractmethod
from typing import Optional

import numpy as np
import pyautogui

from eyeremote.core.gaze import GazeEstimator
from eyeremote.core.filters import BaseSmoother

from eyeremote.pipeline.event_bus import EventBus


# ── Base ───────────────────────────────────────────────────────────────────

class PipelineData(dict):
    """Mutable dict that flows through the pipeline."""


class Stage(ABC):
    @abstractmethod
    def process(self, data: PipelineData) -> Optional[PipelineData]:
        """Return transformed data, or None to drop this frame."""


# ── Stage 1: Gaze (feature extraction + prediction) ───────────────────────

class GazeStage(Stage):
    """
    Module D + H.
    Extracts eye landmarks via EyeTrax GazeEstimator and predicts raw
    screen coordinates. Emits face_detected / face_lost / blink_raw.

    Temporal averaging: accumulates the last FEATURE_WINDOW feature vectors
    and predicts from their mean — reduces frame-to-frame landmark noise.
    """

    FEATURE_WINDOW = 3  # number of frames to average features over

    def __init__(self, estimator: GazeEstimator, bus: EventBus):
        self._est = estimator
        self._bus = bus
        self._was_face = False
        self._face_miss = 0
        self._FACE_MISS_THRESHOLD = 12  # consecutive misses before emitting face_lost
        self._feat_buffer: list = []   # rolling window of feature vectors

    def process(self, data: PipelineData) -> Optional[PipelineData]:
        frame = data["frame"]
        features, blink, left_blink, right_blink = self._est.extract_features(frame)

        blink = bool(blink)
        data["blink"] = blink
        data["left_blink"]  = bool(left_blink)
        data["right_blink"] = bool(right_blink)

        if features is None:
            self._face_miss += 1
            # Brief face miss while face was present = closed eyes → treat as blink
            if self._was_face:
                self._bus.emit("blink_raw", is_blink=True)
                self._bus.emit("left_blink_state",  is_blinking=True)
                self._bus.emit("right_blink_state", is_blinking=True)
                if self._face_miss >= self._FACE_MISS_THRESHOLD:
                    self._bus.emit("face_lost")
                    self._was_face = False
                    self._feat_buffer.clear()
            return None   # drop frame — nothing downstream can run

        # Eyes visible — emit actual EAR-based blink states
        if self._was_face:
            self._bus.emit("blink_raw", is_blink=blink)
            self._bus.emit("left_blink_state",  is_blinking=bool(left_blink))
            self._bus.emit("right_blink_state", is_blinking=bool(right_blink))

        # Face present
        self._face_miss = 0
        if not self._was_face:
            self._bus.emit("face_detected")
            self._was_face = True
        data["features"] = features

        # Head pose
        pose = getattr(self._est, "last_head_pose", None)
        if pose is not None:
            self._bus.emit("head_pose", yaw=pose[0], pitch=pose[1], roll=pose[2])

        # Head distance
        dist = getattr(self._est, "last_distance_cm", 0.0)
        if dist > 0:
            self._bus.emit("head_distance", cm=dist)

        # Lighting — mean brightness of the frame
        gray = np.mean(frame)
        self._bus.emit("lighting", brightness=float(gray))

        if not blink:
            # Temporal averaging — predict from mean of last N feature vectors
            self._feat_buffer.append(features)
            if len(self._feat_buffer) > self.FEATURE_WINDOW:
                self._feat_buffer.pop(0)
            avg_features = np.mean(self._feat_buffer, axis=0)
            raw = self._est.predict(np.array([avg_features]))[0]
            data["raw_x"] = int(raw[0])
            data["raw_y"] = int(raw[1])
        else:
            self._feat_buffer.clear()

        return data


# ── Stage 2: Smoothing ─────────────────────────────────────────────────────

class SmoothingStage(Stage):
    """
    Applies One Euro Filter smoothing and moves the OS cursor.
    Emits gaze_smoothed with the final (x, y).

    Velocity gate: if the raw prediction jumps more than VELOCITY_GATE pixels
    from the last smoothed position, the frame is treated as a noise spike and
    the previous position is held instead.
    """

    VELOCITY_GATE = 200   # pixels — max allowed jump per frame
    EMA_ALPHA     = 0.15  # 0.0=frozen, 1.0=no smoothing; lower=smoother but more lag

    def __init__(self, smoother: BaseSmoother, bus: EventBus):
        self._smoother = smoother
        self._bus = bus
        self._sw, self._sh = pyautogui.size()
        self._last_x: Optional[int] = None
        self._last_y: Optional[int] = None
        self._ema_x: Optional[float] = None
        self._ema_y: Optional[float] = None

    def process(self, data: PipelineData) -> Optional[PipelineData]:
        if "raw_x" not in data:
            return data

        raw_x, raw_y = data["raw_x"], data["raw_y"]

        sx, sy = self._smoother.step(raw_x, raw_y)
        sx = max(0, min(sx, self._sw - 1))
        sy = max(0, min(sy, self._sh - 1))

        # EMA — additional smoothing layer on top of One Euro Filter
        if self._ema_x is None:
            self._ema_x, self._ema_y = float(sx), float(sy)
        else:
            a = self.EMA_ALPHA
            self._ema_x = a * sx + (1 - a) * self._ema_x
            self._ema_y = a * sy + (1 - a) * self._ema_y

        sx = int(self._ema_x)
        sy = int(self._ema_y)
        self._last_x, self._last_y = sx, sy
        data["gaze_x"] = sx
        data["gaze_y"] = sy

        self._bus.emit("gaze_smoothed", x=sx, y=sy)
        return data


# ── Stage 3: Gesture detection ─────────────────────────────────────────────

class GestureStage(Stage):
    """
    Module I — stateful gesture recognition.
    Reads gaze + blink data and emits high-level gesture events.

    Settings (can be updated at runtime):
        mode                : "move" | "dwell" | "blink" | "both"
        dwell_time          : float  (seconds)
        dwell_radius        : int    (pixels)
        edge_scroll_zone    : int    (pixels from edge)
        right_click_gesture : "double_blink" | "long_blink"
    """

    def __init__(self, bus: EventBus, **settings):
        self._bus = bus

        # Defaults — overwritten by GazeController before start()
        self.mode: str = settings.get("mode", "dwell")
        self.dwell_time: float = settings.get("dwell_time", 0.8)
        self.dwell_radius: int = settings.get("dwell_radius", 60)
        self.edge_scroll_zone: int = settings.get("edge_scroll_zone", 80)
        self.right_click_gesture: str = settings.get("right_click_gesture", "double_blink")
        self._sw, self._sh = pyautogui.size()
        self._last_scroll_time: float = 0.0
        self._scroll_cooldown: float = settings.get("scroll_cooldown", 0.2)

        # Dwell state
        self.dwell_blocked: bool = False  # suppress ring + sound when keyboard is active
        self._dwell_anchor: Optional[tuple] = None
        self._dwell_start: Optional[float] = None
        self._dwell_exit_time: Optional[float] = None  # grace period tracker

        # Blink state
        self._in_blink: bool = False
        self._blink_start: Optional[float] = None
        self._blink_times: list[float] = []   # timestamps for double-blink

        # Both-eyes hold state (magnifier)
        self._both_hold_start: Optional[float] = None
        self._both_hold_fired: bool = False
        self.both_eyes_hold_time: float = 2.0

    def process(self, data: PipelineData) -> Optional[PipelineData]:
        now = data["timestamp"]
        blink = data.get("blink", False)

        if "gaze_x" in data:
            self._handle_gaze(data["gaze_x"], data["gaze_y"], now)

        left_blink  = data.get("left_blink",  False)
        right_blink = data.get("right_blink", False)
        self._handle_blink(blink, now)
        self._handle_both_eyes_hold(left_blink, right_blink, now)
        # emit bus flag so main_page can suppress individual holds
        data["both_eyes"] = left_blink and right_blink

        return data

    # ── Gaze-based gestures ────────────────────────────────────────────────

    def _handle_gaze(self, sx: int, sy: int, now: float) -> None:
        # Edge scroll (throttled) — always active regardless of mode
        if sy < self.edge_scroll_zone or sy > self._sh - self.edge_scroll_zone:
            if now - self._last_scroll_time >= self._scroll_cooldown:
                self._last_scroll_time = now
                if sy < self.edge_scroll_zone:
                    self._bus.emit("edge_scroll_up")
                else:
                    self._bus.emit("edge_scroll_down")

        # Dwell click
        if self.dwell_blocked:
            self._dwell_anchor = None
            self._dwell_start = None
            return

        if self.mode in ("dwell", "both"):
            if self._dwell_anchor is None:
                self._dwell_anchor = (sx, sy)
                self._dwell_start = now
                self._dwell_exit_time = None
                self._bus.emit("dwell_progress", progress=0.0)
            else:
                dist = math.hypot(sx - self._dwell_anchor[0], sy - self._dwell_anchor[1])
                if dist < self.dwell_radius:
                    self._dwell_exit_time = None
                    progress = min((now - self._dwell_start) / self.dwell_time, 1.0)
                    self._bus.emit("dwell_progress", progress=progress)
                    if now - self._dwell_start >= self.dwell_time:
                        self._bus.emit("dwell_triggered", x=sx, y=sy)
                        self._dwell_anchor = None
                        self._dwell_start = None
                        self._bus.emit("dwell_progress", progress=0.0)
                else:
                    if self._dwell_exit_time is None:
                        self._dwell_exit_time = now
                    elif now - self._dwell_exit_time > 0.15:
                        self._dwell_anchor = (sx, sy)
                        self._dwell_start = now
                        self._dwell_exit_time = None
                        self._bus.emit("dwell_progress", progress=0.0)

    # ── Blink-based gestures ───────────────────────────────────────────────

    def _handle_blink(self, blink: bool, now: float) -> None:
        if self.mode not in ("blink", "both"):
            return

        if blink:
            if not self._in_blink:
                self._in_blink = True
                self._blink_start = now
        else:
            if self._in_blink and self._blink_start is not None:
                duration = now - self._blink_start
                self._in_blink = False

                # Long blink → right click
                if duration > 1.0 and self.right_click_gesture == "long_blink":
                    self._bus.emit("blink_long", duration=duration)
                    self._blink_times.clear()
                    return

                # Record for double-blink detection
                self._blink_times.append(now)
                # Expire blinks older than 0.6 s
                self._blink_times = [t for t in self._blink_times if now - t < 0.6]

                if len(self._blink_times) >= 2 and self.right_click_gesture == "double_blink":
                    self._bus.emit("blink_double")
                    self._blink_times.clear()
                elif len(self._blink_times) == 1:
                    self._bus.emit("blink_single")

    def _handle_both_eyes_hold(self, left_blink: bool, right_blink: bool, now: float) -> None:
        both = left_blink and right_blink
        if both:
            if self._both_hold_start is None:
                self._both_hold_start = now
                self._both_hold_fired = False
        else:
            self._both_hold_start = None
            self._both_hold_fired = False
