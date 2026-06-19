"""
PipelineRunner — owns the camera capture loop and drives frames
through the stage chain in a dedicated daemon thread.
"""

import threading
import time
from typing import Optional

from eyeremote.pipeline.event_bus import EventBus
from eyeremote.pipeline.stages import PipelineData, Stage


class PipelineRunner:
    """
    Captures frames from the webcam and passes each through the
    ordered list of Stage objects sequentially.

    A stage may return None to drop the frame; subsequent stages are
    skipped for that frame.
    """

    def __init__(
        self,
        stages: list[Stage],
        bus: EventBus,
        camera_index: int = 0,
        external_cap=None,
    ):
        self.stages = stages
        self.bus = bus
        self.camera_index = camera_index
        self._external_cap = external_cap  # caller-owned; never released here

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ── Lifecycle ──────────────────────────────────────────────────────────

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            daemon=True,
            name="EyeRemote-Pipeline",
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ── Main loop ──────────────────────────────────────────────────────────

    def _run(self) -> None:
        from eyeremote.shared_camera import shared_camera
        frame_interval = 1.0 / 30  # target ~30 fps

        prev_time = time.perf_counter()
        fps_smooth = 30.0
        self.bus.emit("pipeline_started")

        try:
            while not self._stop.is_set():
                frame = shared_camera.get_frame()
                if frame is None:
                    time.sleep(0.01)
                    continue

                now = time.perf_counter()
                elapsed = now - prev_time
                fps_smooth = 0.9 * fps_smooth + 0.1 * (1.0 / max(elapsed, 1e-9))
                prev_time = now

                data = PipelineData(
                    frame=frame,
                    fps=fps_smooth,
                    timestamp=now,
                    blink=False,
                )

                for stage in self.stages:
                    data = stage.process(data)
                    if data is None:
                        break

                self.bus.emit("fps_update", fps=fps_smooth)
                self.bus.emit("camera_frame", frame=frame)

                processing_time = time.perf_counter() - now
                sleep_time = frame_interval - processing_time
                if sleep_time > 0:
                    time.sleep(sleep_time)

        finally:
            self.bus.emit("pipeline_stopped")
