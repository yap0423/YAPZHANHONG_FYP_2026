"""
Boost calibration — targeted zone sessions for existing users.
Each zone collects 16 fixed points in a specific screen region,
appends to existing training data, and retrains the model.
"""

from __future__ import annotations

import numpy as np

from eyeremote.core.calibration.common import _pulse_and_capture, wait_for_face_and_countdown
from eyeremote.core.utils.screen import get_screen_size


def boost_points(zone: str, sw: int, sh: int) -> list:
    """Return 16 (x, y) screen points for the given boost zone."""

    if zone == "edge":
        ex, ey = int(sw * 0.02), int(sh * 0.02)
        xs = [int(sw * t) for t in (0.15, 0.38, 0.62, 0.85)]
        ys = [int(sh * t) for t in (0.15, 0.38, 0.62, 0.85)]
        pts = (
            [(x, ey) for x in xs] +
            [(x, sh - ey) for x in xs] +
            [(ex, y) for y in ys] +
            [(sw - ex, y) for y in ys]
        )

    elif zone == "corner":
        pts = []
        for fx in (0.03, 0.08):
            for fy in (0.03, 0.08):
                pts += [
                    (int(sw * fx),     int(sh * fy)),
                    (int(sw * (1-fx)), int(sh * fy)),
                    (int(sw * fx),     int(sh * (1-fy))),
                    (int(sw * (1-fx)), int(sh * (1-fy))),
                ]

    else:
        raise ValueError(f"Unknown boost zone: {zone!r}. Valid zones: 'edge', 'corner'")

    seen: set = set()
    result = []
    for p in pts:
        if p not in seen:
            seen.add(p)
            result.append(p)
    return result


def run_boost_calibration(
    gaze_estimator,
    zone: str,
    existing_X: np.ndarray,
    existing_y: np.ndarray,
    *,
    get_frame=None,
    camera_index: int = 0,
    cap=None,
):
    """
    Run a boost calibration session for the given zone.
    Pass get_frame=shared_camera.get_frame to use shared camera without stopping it.
    Returns (all_X, all_y) or (None, None) if cancelled/failed.
    """
    from eyeremote.core.utils.video import open_camera

    sw, sh = get_screen_size()
    pts = boost_points(zone, sw, sh)

    _own_cap = cap is None and get_frame is None
    if _own_cap:
        cap = open_camera(camera_index)

    import cv2

    if not wait_for_face_and_countdown(cap, gaze_estimator, sw, sh, 2, get_frame=get_frame):
        if _own_cap:
            cap.release()
        cv2.destroyAllWindows()
        cv2.waitKey(1)
        return None, None

    res = _pulse_and_capture(gaze_estimator, cap, pts, sw, sh, get_frame=get_frame)

    if _own_cap:
        cap.release()
    cv2.destroyAllWindows()
    cv2.waitKey(1)

    if res is None or len(res[0]) == 0:
        return None, None

    feats, targs = res
    new_X = np.array(feats)
    new_y = np.array(targs)

    if existing_X is not None and len(existing_X) > 0:
        all_X = np.vstack([existing_X, new_X])
        all_y = np.vstack([existing_y, new_y])
    else:
        all_X, all_y = new_X, new_y

    gaze_estimator.train(all_X, all_y)
    return all_X, all_y
