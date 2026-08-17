import math
import time
from typing import Optional

import cv2
import numpy as np


def _draw_progress(canvas, current: int, total: int, sw: int) -> None:
    text = f"{current} / {total}"
    fs, thick = 1.0, 2
    (tw, _), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, fs, thick)
    cv2.putText(canvas, text, (sw - tw - 20, 40),
                cv2.FONT_HERSHEY_SIMPLEX, fs, (200, 200, 200), thick)


def compute_grid_points(order, sw: int, sh: int, margin_ratio: float = 0.10):
    """
    Translate grid (row, col) indices into absolute pixel locations
    """
    if not order:
        return []

    max_r = max(r for r, _ in order)
    max_c = max(c for _, c in order)

    mx, my = int(sw * margin_ratio), int(sh * margin_ratio)
    gw, gh = sw - 2 * mx, sh - 2 * my

    step_x = 0 if max_c == 0 else gw / max_c
    step_y = 0 if max_r == 0 else gh / max_r

    return [(mx + int(c * step_x), my + int(r * step_y)) for r, c in order]


def compute_grid_points_from_shape(
    rows: int,
    cols: int,
    sw: int,
    sh: int,
    margin_ratio: float = 0.10,
    order: str = "default",
) -> list[tuple[int, int]]:
    """
    Generate (x, y) pixel coordinates for a rows x cols grid.

    `order` controls traversal:
    - "default": row-major
    - "serpentine": snake pattern (reduces large jumps between rows)
    """
    if rows <= 0 or cols <= 0:
        raise ValueError(f"rows and cols must be > 0 (got rows={rows}, cols={cols})")
    if not 0.0 <= margin_ratio < 0.5:
        raise ValueError(f"margin_ratio must be in [0.0, 0.5) (got {margin_ratio})")

    if order == "default":
        indices = [(r, c) for r in range(rows) for c in range(cols)]
    elif order == "serpentine":
        indices = []
        for r in range(rows):
            cols_range = range(cols) if r % 2 == 0 else range(cols - 1, -1, -1)
            indices.extend((r, c) for c in cols_range)
    else:
        raise ValueError(f"unknown order '{order}' (expected 'default' or 'serpentine')")

    return compute_grid_points(indices, sw, sh, margin_ratio)


def wait_for_face_and_countdown(cap, gaze_estimator, sw, sh, dur: int = 2, get_frame=None) -> bool:
    """
    Waits for a face to be detected (not blinking), then shows a countdown ellipse.
    If get_frame is provided, uses it instead of cap.read().
    """
    def _read():
        if get_frame is not None:
            f = get_frame()
            return (f is not None), f
        return cap.read()

    cv2.namedWindow("EyeRemote Calibration", cv2.WND_PROP_FULLSCREEN)
    cv2.setWindowProperty("EyeRemote Calibration", cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
    fd_start = None
    countdown = False
    while True:
        ret, frame = _read()
        if not ret or frame is None:
            continue
        f, blink, *_ = gaze_estimator.extract_features(frame)
        face = f is not None and not blink
        canvas = np.zeros((sh, sw, 3), dtype=np.uint8)
        now = time.time()
        if face:
            if not countdown:
                fd_start = now
                countdown = True
            elapsed = now - fd_start
            if elapsed >= dur:
                return True
            t = elapsed / dur
            e = t * t * (3 - 2 * t)
            ang = 360 * (1 - e)
            cv2.ellipse(
                canvas,
                (sw // 2, sh // 2),
                (50, 50),
                0,
                -90,
                -90 + ang,
                (0, 255, 0),
                -1,
            )
        else:
            countdown = False
            fd_start = None
            txt = "Face not detected"
            fs = 2
            thick = 3
            size, _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, fs, thick)
            tx = (sw - size[0]) // 2
            ty = (sh + size[1]) // 2
            cv2.putText(
                canvas, txt, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 0, 255), thick
            )
        cv2.imshow("EyeRemote Calibration", canvas)
        if cv2.waitKey(1) == 27:
            return False


def _pulse_and_capture(
    gaze_estimator,
    cap,
    pts,
    sw: int,
    sh: int,
    pulse_d: float = 1.0,
    cd_d: float = 1.0,
    get_frame=None,
):
    """
    Shared pulse-and-capture loop for each calibration point.
    If get_frame is provided, uses it instead of cap.read().
    """
    def _read():
        if get_frame is not None:
            f = get_frame()
            return (f is not None), f
        return cap.read()

    feats, targs = [], []
    total = len(pts)

    _L2CS_SETTLE = 0.25  # seconds before sampling starts per dot

    for idx, (x, y) in enumerate(pts):
        # pulse
        ps = time.time()
        final_radius = 20
        while True:
            e = time.time() - ps
            if e > pulse_d:
                break
            ok, frame = _read()
            if not ok or frame is None:
                continue
            canvas = np.zeros((sh, sw, 3), dtype=np.uint8)
            radius = 15 + int(15 * abs(np.sin(2 * np.pi * e)))
            final_radius = radius
            cv2.circle(canvas, (x, y), radius, (0, 255, 0), -1)
            _draw_progress(canvas, idx + 1, total, sw)
            cv2.imshow("EyeRemote Calibration", canvas)
            if cv2.waitKey(1) == 27:
                return None
        # capture
        cs = time.time()
        while True:
            e = time.time() - cs
            if e > cd_d:
                break
            ok, frame = _read()
            if not ok or frame is None:
                continue
            canvas = np.zeros((sh, sw, 3), dtype=np.uint8)
            cv2.circle(canvas, (x, y), final_radius, (0, 255, 0), -1)
            t = e / cd_d
            ease = t * t * (3 - 2 * t)
            ang = 360 * (1 - ease)
            cv2.ellipse(canvas, (x, y), (40, 40), 0, -90, -90 + ang, (255, 255, 255), 4)
            _draw_progress(canvas, idx + 1, total, sw)
            cv2.imshow("EyeRemote Calibration", canvas)
            if cv2.waitKey(1) == 27:
                return None
            if e < _L2CS_SETTLE:
                continue
            ft, blink, *_ = gaze_estimator.extract_features(frame)
            if ft is not None and not blink:
                feats.append(ft)
                targs.append([x, y])

    return feats, targs


# ── Accuracy test ──────────────────────────────────────────────────────────────

_TEST_POINTS_RATIO = [
    (0.1, 0.1), (0.5, 0.1), (0.9, 0.1),
    (0.1, 0.5), (0.5, 0.5), (0.9, 0.5),
    (0.1, 0.9), (0.5, 0.9), (0.9, 0.9),
]


def _px_to_degrees(error_px: float, pixels_per_cm: float,
                   viewing_distance_cm: float = 60.0) -> float:
    error_cm = error_px / pixels_per_cm
    return 2 * math.degrees(math.atan(error_cm / (2 * viewing_distance_cm)))


def run_accuracy_test(
    gaze_estimator,
    camera_index: int = 0,
    settle_time: float = 1.0,
    capture_time: float = 1.5,
    viewing_distance_cm: float = 60.0,
) -> Optional[float]:
    from eyeremote.core.utils.screen import get_screen_size, get_pixels_per_cm
    from eyeremote.core.utils.video import open_camera

    sw, sh = get_screen_size()
    px_per_cm = get_pixels_per_cm()
    test_pts = [(int(sw * rx), int(sh * ry)) for rx, ry in _TEST_POINTS_RATIO]

    cap = open_camera(camera_index)
    cv2.namedWindow("EyeRemote Accuracy Test", cv2.WND_PROP_FULLSCREEN)
    cv2.setWindowProperty(
        "EyeRemote Accuracy Test", cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN
    )

    errors = []
    for i, (x, y) in enumerate(test_pts):
        settle_start = time.time()
        while time.time() - settle_start < settle_time:
            ok, frame = cap.read()
            if not ok:
                continue
            canvas = np.zeros((sh, sw, 3), np.uint8)
            _draw_progress(canvas, i + 1, len(test_pts), sw)
            cv2.circle(canvas, (x, y), 18, (0, 200, 255), -1)
            cv2.circle(canvas, (x, y), 22, (255, 255, 255), 2)
            gaze_estimator.extract_features(frame)
            cv2.imshow("EyeRemote Accuracy Test", canvas)
            if cv2.waitKey(1) == 27:
                cap.release()
                cv2.destroyAllWindows()
                cv2.waitKey(1)
                return None

        preds_x, preds_y = [], []
        cap_start = time.time()
        while time.time() - cap_start < capture_time:
            ok, frame = cap.read()
            if not ok:
                continue
            canvas = np.zeros((sh, sw, 3), np.uint8)
            _draw_progress(canvas, i + 1, len(test_pts), sw)
            cv2.circle(canvas, (x, y), 18, (0, 255, 0), -1)
            cv2.circle(canvas, (x, y), 22, (255, 255, 255), 2)
            ft, blink, *_ = gaze_estimator.extract_features(frame)
            if ft is not None and not blink:
                px, py = gaze_estimator.predict(np.array([ft]))[0]
                preds_x.append(px)
                preds_y.append(py)
            cv2.imshow("EyeRemote Accuracy Test", canvas)
            if cv2.waitKey(1) == 27:
                cap.release()
                cv2.destroyAllWindows()
                cv2.waitKey(1)
                return None

        if preds_x:
            err_px = ((np.mean(preds_x) - x) ** 2 + (np.mean(preds_y) - y) ** 2) ** 0.5
            errors.append(_px_to_degrees(err_px, px_per_cm, viewing_distance_cm))

    cap.release()
    cv2.destroyAllWindows()
    cv2.waitKey(1)
    return float(np.mean(errors)) if errors else None
