"""
Single shared camera — opened once at app start, closed when app exits.
All screens read the latest frame from here instead of managing their own VideoCapture.
"""

import threading
import cv2


class _SharedCamera:
    def __init__(self):
        self._cap = None
        self._thread = None
        self._running = False
        self._camera_index = 0
        self._latest = None
        self._lock = threading.Lock()
        self._callbacks = []
        self._cb_lock = threading.Lock()

    def start(self, camera_index: int = 0):
        if self._running:
            return
        self._camera_index = camera_index
        self._running = True
        self._thread = threading.Thread(target=self._reader, daemon=True, name="SharedCam")
        self._thread.start()

    def _reader(self):
        import time
        while self._running:
            # Open (or reopen) the capture if not already open
            if self._cap is None or not self._cap.isOpened():
                try:
                    if self._cap:
                        self._cap.release()
                    cap = cv2.VideoCapture(self._camera_index, cv2.CAP_DSHOW)
                    if not cap.isOpened():
                        cap.release()
                        time.sleep(0.5)
                        continue
                    cap.set(cv2.CAP_PROP_FPS, 60)
                    self._cap = cap
                except Exception:
                    self._cap = None
                    time.sleep(0.5)
                    continue

            try:
                ret, frame = self._cap.read()
            except Exception:
                ret, frame = False, None
            if not ret:
                self._cap.release()
                self._cap = None
                time.sleep(0.3)
                continue

            with self._lock:
                self._latest = frame
            with self._cb_lock:
                cbs = list(self._callbacks)
            for cb in cbs:
                try:
                    cb(frame)
                except Exception:
                    pass

        if self._cap:
            self._cap.release()
            self._cap = None

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2.0)
        self._thread = None

    def get_frame(self):
        """Return the latest frame, or None if not available."""
        with self._lock:
            return self._latest

    def subscribe(self, cb):
        """Call cb(frame) on every new frame."""
        with self._cb_lock:
            if cb not in self._callbacks:
                self._callbacks.append(cb)

    def unsubscribe(self, cb):
        with self._cb_lock:
            self._callbacks = [c for c in self._callbacks if c != cb]

    def clear_subscribers(self):
        with self._cb_lock:
            self._callbacks = []


shared_camera = _SharedCamera()
