from __future__ import annotations

import time
from contextlib import contextmanager

import cv2


class _SharedCameraProxy:
    """Wraps shared_camera so calibration/accuracy code can use it like a VideoCapture."""

    def isOpened(self) -> bool:
        return True

    def read(self):
        from eyeremote.shared_camera import shared_camera
        # Wait up to 200 ms for a fresh frame
        deadline = time.monotonic() + 0.2
        while time.monotonic() < deadline:
            frame = shared_camera.get_frame()
            if frame is not None:
                return True, frame
            time.sleep(0.01)
        return False, None

    def release(self):
        pass  # shared_camera lives for the app lifetime


def open_camera(index: int = 0) -> _SharedCameraProxy:
    """Return a proxy backed by the app-wide shared camera."""
    return _SharedCameraProxy()


@contextmanager
def fullscreen(name: str):
    cv2.namedWindow(name, cv2.WND_PROP_FULLSCREEN)
    cv2.setWindowProperty(name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
    try:
        yield
    finally:
        cv2.destroyWindow(name)


@contextmanager
def camera(index: int = 0):
    cap = open_camera(index)
    try:
        yield cap
    finally:
        cap.release()


def iter_frames(cap):
    while True:
        ok, frame = cap.read()
        if not ok:
            continue
        yield frame
