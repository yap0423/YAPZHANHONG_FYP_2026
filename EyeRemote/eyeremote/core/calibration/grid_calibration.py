import cv2
import numpy as np

from eyeremote.core.calibration.common import (
    _pulse_and_capture,
    compute_grid_points_from_shape,
    wait_for_face_and_countdown,
)
from eyeremote.core.utils.screen import get_screen_size
from eyeremote.core.utils.video import open_camera


def run_grid_calibration(
    gaze_estimator,
    *,
    rows: int = 7,
    cols: int = 7,
    margin_ratio: float = 0.10,
    order: str = "serpentine",
    pulse_d: float = 0.9,
    cd_d: float = 0.9,
    camera_index: int = 0,
    cap=None,
):
    """
    Full-screen 7x7 grid bootstrap (49 points) for high spatial coverage.
    Returns (feats, targs) lists if successful, or ([], []) if cancelled/no face.
    """
    sw, sh = get_screen_size()

    _own_cap = cap is None
    if _own_cap:
        cap = open_camera(camera_index)

    if not wait_for_face_and_countdown(cap, gaze_estimator, sw, sh, 2):
        if _own_cap:
            cap.release()
            cv2.destroyAllWindows()
        return [], []

    pts = compute_grid_points_from_shape(
        rows, cols, sw, sh, margin_ratio=margin_ratio, order=order
    )

    res = _pulse_and_capture(gaze_estimator, cap, pts, sw, sh, pulse_d=pulse_d, cd_d=cd_d)

    if _own_cap:
        cap.release()
        cv2.destroyAllWindows()

    if res is None:
        return [], []

    feats, targs = res
    if feats:
        gaze_estimator.train(np.array(feats), np.array(targs))
        print(f"[grid] Calibrated with {len(feats)} samples from {rows}x{cols} grid")

    return feats, targs
