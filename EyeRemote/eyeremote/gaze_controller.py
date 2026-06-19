"""
GazeController — public API used by the UI.

Internally wires up:
  EventBus → PipelineRunner([GazeStage, SmoothingStage, GestureStage])
           → ActionExecutor

The UI interacts only with this class and the EventBus it exposes.
"""

from typing import Optional

from eyeremote.core.gaze import GazeEstimator
from eyeremote.core.filters import (
    make_kalman, KalmanSmoother, KalmanEMASmoother, KDESmoother, NoSmoother
)

from eyeremote.pipeline.event_bus import EventBus
from eyeremote.pipeline.stages import GazeStage, SmoothingStage, GestureStage
from eyeremote.pipeline.runner import PipelineRunner
from eyeremote.pipeline.actions import ActionExecutor


class GazeController:
    def __init__(self):
        # Public event bus — UI subscribes directly to this
        self.bus = EventBus()

        self._estimator: Optional[GazeEstimator] = None
        self._runner: Optional[PipelineRunner] = None
        self._action_exec: Optional[ActionExecutor] = None
        self._tune_cov = None

        # ── Runtime settings (update before or during run) ─────────────────
        self.smoother_type: str = "none"   # kalman | kalman_ema | kde | none
        self.model_type: str = "ridge"
        self.mode: str = "dwell"
        self.dwell_time: float = 0.8
        self.dwell_radius: int = 60
        self.edge_scroll_zone: int = 108  # ~10% of 1080p screen
        self.scroll_cooldown: float = 0.2   # seconds between scroll events
        self.corner_hide_hold: float = 1.0  # seconds to hold top-left corner
        self.right_click_gesture: str = "double_blink"
        self.camera_index: int = 0
        self.audio_enabled: bool = True
        self.ui_hover_ms: int = 1200      # DwellButton hover time in ms
        self.active_tool: str = "default"  # mirrors toolbar selection
        self.estimator_locked: bool = False  # True while calibration uses the estimator

        # ── Internal status (updated via bus subscriptions) ────────────────
        self._status = {
            "fps": 0.0,
            "face_lost": True,
            "blink": False,
            "gaze": None,
        }
        self.bus.on("fps_update",    self._on_fps)
        self.bus.on("face_lost",     self._on_face_lost)
        self.bus.on("face_detected", self._on_face_detected)
        self.bus.on("blink_raw",     self._on_blink_raw)
        self.bus.on("fps_update",    self._on_fps)
        self.bus.on("face_lost",     self._on_face_lost)
        self.bus.on("face_detected", self._on_face_detected)
        self.bus.on("blink_raw",     self._on_blink_raw)
        self.bus.on("gaze_smoothed", self._on_gaze)

    # ── Model loading ──────────────────────────────────────────────────────

    def _make_smoother(self):
        import pyautogui
        sw, sh = pyautogui.size()
        if self.smoother_type == "kalman_ema":
            smoother = KalmanEMASmoother(make_kalman())
        elif self.smoother_type == "kde":
            return KDESmoother(sw, sh)
        elif self.smoother_type == "none":
            return NoSmoother()
        else:
            smoother = KalmanSmoother(make_kalman())

        # Apply saved tune data if available (Kalman-based smoothers only)
        if hasattr(smoother, "kf") and self._tune_cov is not None:
            smoother.kf.measurementNoiseCov = self._tune_cov

        return smoother

    def load_model(self, model_path: str) -> None:
        # Reuse the existing GazeEstimator (and its FaceLandmarker) if one exists.
        # Only the sklearn gaze prediction model needs to be swapped — the FaceLandmarker
        # is expensive to recreate and crashes if two instances exist simultaneously.
        if self._estimator is None:
            self._estimator = GazeEstimator(model_name=self.model_type)
        self._estimator.load_model(model_path)

    def load_tune(self, user_id: int) -> None:
        from eyeremote.ui.calibration import load_tune_data
        self._tune_cov = load_tune_data(user_id)

    def is_loaded(self) -> bool:
        return self._estimator is not None

    # ── Start / Stop ───────────────────────────────────────────────────────

    def start(self, cap=None) -> None:
        if self.is_running():
            return

        if self._estimator is None:
            raise RuntimeError("Call load_model() before start()")

        smoother = self._make_smoother()

        gesture_stage = GestureStage(
            self.bus,
            mode=self.mode,
            dwell_time=self.dwell_time,
            dwell_radius=self.dwell_radius,
            edge_scroll_zone=self.edge_scroll_zone,
            scroll_cooldown=self.scroll_cooldown,
            corner_hide_hold=self.corner_hide_hold,
            right_click_gesture=self.right_click_gesture,
        )

        stages = [
            GazeStage(self._estimator, self.bus),
            SmoothingStage(smoother, self.bus),
            gesture_stage,
        ]

        self._action_exec = ActionExecutor(self.bus, audio_enabled=self.audio_enabled)
        self._runner = PipelineRunner(stages, self.bus, camera_index=self.camera_index, external_cap=cap)
        self._runner.start()

    def stop(self) -> None:
        if self._runner:
            self._runner.stop()
            self._runner = None
        if self._action_exec:
            self._action_exec.unregister()
            self._action_exec = None
        self._status["face_lost"] = True
        self._status["gaze"] = None

    def is_running(self) -> bool:
        return self._runner is not None and self._runner.is_running()

    def set_input_blocked(self, blocked: bool) -> None:
        if self._action_exec:
            self._action_exec.blocked = blocked

    # ── Status (for UI convenience) ────────────────────────────────────────

    def get_status(self) -> dict:
        return dict(self._status)

    # ── Settings sync to live GestureStage ────────────────────────────────

    def set_tool(self, tool: str) -> None:
        """Switch the active toolbar tool at runtime. Updates mode + action executor."""
        # Release any in-progress drag if switching away
        if self._action_exec and self._action_exec._drag_anchored:
            import pyautogui
            pyautogui.mouseUp()
            self._action_exec._drag_anchored = False

        self.active_tool = tool
        # Map tool to gesture mode
        if tool == "scroll":
            self.mode = "move"
        elif tool == "left_click":
            self.mode = "blink"
        else:
            self.mode = "dwell"
        self.apply_settings()

    def apply_settings(self) -> None:
        """
        Push current settings onto the live GestureStage (if running).
        Call after updating controller.dwell_time etc.
        """
        if self._runner:
            for stage in self._runner.stages:
                if isinstance(stage, GestureStage):
                    stage.mode = self.mode
                    stage.dwell_time = self.dwell_time
                    stage.dwell_radius = self.dwell_radius
                    stage.edge_scroll_zone = self.edge_scroll_zone
                    stage._scroll_cooldown = self.scroll_cooldown
                    stage.corner_hide_hold = self.corner_hide_hold
                    stage.right_click_gesture = self.right_click_gesture
        if self._action_exec:
            self._action_exec.audio_enabled = self.audio_enabled
            self._action_exec.active_tool = self.active_tool

    # ── Internal bus handlers (pipeline thread → status dict) ──────────────

    def _on_fps(self, fps: float) -> None:
        self._status["fps"] = fps

    def _on_face_lost(self) -> None:
        self._status["face_lost"] = True
        self._status["gaze"] = None

    def _on_face_detected(self) -> None:
        self._status["face_lost"] = False

    def _on_blink_raw(self, is_blink: bool) -> None:
        self._status["blink"] = is_blink

    def _on_gaze(self, x: int, y: int) -> None:
        self._status["gaze"] = (x, y)


# ── Singleton ──────────────────────────────────────────────────────────────
controller = GazeController()
