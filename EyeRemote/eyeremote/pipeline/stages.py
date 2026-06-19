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
from eyeremote.core.filters import KalmanSmoother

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
    """

    def __init__(self, estimator: GazeEstimator, bus: EventBus):
        self._est = estimator
        self._bus = bus
        self._was_face = False
        self._face_miss = 0
        self._FACE_MISS_THRESHOLD = 8  # consecutive misses before emitting face_lost

    def process(self, data: PipelineData) -> Optional[PipelineData]:
        frame = data["frame"]
        features, blink, left_blink, right_blink = self._est.extract_features(frame)

        blink = bool(blink)
        data["blink"] = blink
        data["left_blink"]  = bool(left_blink)
        data["right_blink"] = bool(right_blink)

        if features is None:
            self._face_miss += 1
            if self._was_face and self._face_miss >= self._FACE_MISS_THRESHOLD:
                self._bus.emit("face_lost")
                self._was_face = False
            return None   # drop frame — nothing downstream can run

        # Face present
        self._face_miss = 0
        if not self._was_face:
            self._bus.emit("face_detected")
            self._was_face = True

        self._bus.emit("blink_raw", is_blink=blink)
        self._bus.emit("left_blink_state",  is_blinking=bool(left_blink))
        self._bus.emit("right_blink_state", is_blinking=bool(right_blink))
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
            raw = self._est.predict(np.array([features]))[0]
            data["raw_x"] = int(raw[0])
            data["raw_y"] = int(raw[1])

        return data


# ── Stage 2: Smoothing ─────────────────────────────────────────────────────

class SmoothingStage(Stage):
    """
    Module H — applies Kalman smoothing and moves the OS cursor.
    Emits gaze_smoothed with the final (x, y).
    """

    def __init__(self, smoother: KalmanSmoother, bus: EventBus):
        self._smoother = smoother
        self._bus = bus
        self._sw, self._sh = pyautogui.size()

    def process(self, data: PipelineData) -> Optional[PipelineData]:
        if "raw_x" not in data:
            # Frame was a blink — no gaze prediction available; pass through
            # so GestureStage can still handle blink logic.
            return data

        sx, sy = self._smoother.step(data["raw_x"], data["raw_y"])
        sx = max(0, min(sx, self._sw - 1))
        sy = max(0, min(sy, self._sh - 1))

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
        self.corner_hide_hold: float = settings.get("corner_hide_hold", 1.0)

        self._sw, self._sh = pyautogui.size()
        self._last_scroll_time: float = 0.0
        self._scroll_cooldown: float = settings.get("scroll_cooldown", 0.2)

        # Corner hold state (top-left)
        self._corner_start: Optional[float] = None
        self._corner_fired: bool = False

        # Dwell state
        self._dwell_anchor: Optional[tuple] = None
        self._dwell_start: Optional[float] = None

        # Blink state
        self._in_blink: bool = False
        self._blink_start: Optional[float] = None
        self._blink_times: list[float] = []   # timestamps for double-blink

    def process(self, data: PipelineData) -> Optional[PipelineData]:
        now = data["timestamp"]
        blink = data.get("blink", False)

        if "gaze_x" in data:
            self._handle_gaze(data["gaze_x"], data["gaze_y"], now)

        self._handle_blink(blink, now)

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

        # Corner hold detection
        corner_zone = self.edge_scroll_zone
        in_tl = sx < corner_zone and sy < corner_zone           # top-left
        in_br = sx > self._sw - corner_zone and sy > self._sh - corner_zone  # bottom-right
        in_corner = in_tl or in_br
        if in_corner:
            if self._corner_start is None:
                self._corner_start = now
                self._corner_fired = False
            elif not self._corner_fired and now - self._corner_start >= self.corner_hide_hold:
                if in_tl:
                    self._bus.emit("corner_tl_hold")
                else:
                    self._bus.emit("corner_br_hold")
                self._corner_fired = True
        else:
            self._corner_start = None
            self._corner_fired = False

        # Dwell click
        if self.mode in ("dwell", "both"):
            if self._dwell_anchor is None:
                self._dwell_anchor = (sx, sy)
                self._dwell_start = now
            else:
                dist = math.hypot(sx - self._dwell_anchor[0], sy - self._dwell_anchor[1])
                if dist < self.dwell_radius:
                    if now - self._dwell_start >= self.dwell_time:
                        self._bus.emit("dwell_triggered", x=sx, y=sy)
                        self._dwell_anchor = None
                        self._dwell_start = None
                else:
                    self._dwell_anchor = (sx, sy)
                    self._dwell_start = now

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
                    # Single blink left-click (emitted immediately; if a second
                    # blink arrives within 0.6 s it upgrades to double)
                    self._bus.emit("blink_single")
