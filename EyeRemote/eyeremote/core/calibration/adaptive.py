"""
Adaptive calibration — the only calibration method used in EyeRemote.

First-time calibration:
  1. 9-point bootstrap to give the Ridge model a reasonable starting fit.
  2. Edge/border-weighted random points spread across the screen; model is
     retrained every `retrain_every` points using all collected data so far.

Subsequent calibrations (incremental):
  - The 9-point bootstrap is skipped; the user's existing model is already
    good enough to drive live-prediction feedback.
  - Active learning picks dots from screen regions where the model is least
    confident, targeting weak spots automatically.
  - New samples are appended to `existing_X` / `existing_y` and the model
    is retrained on the full accumulated dataset.

Returns:
  (X: np.ndarray, y: np.ndarray, dots_shown: int) — all training samples
  (old + new) plus number of dots shown, ready to be saved alongside the
  model so the next session can continue.
"""

from __future__ import annotations

import random
import time
from typing import List, Optional, Tuple

import cv2
import numpy as np

from eyeremote.core.gaze import GazeEstimator
from eyeremote.core.calibration.grid_calibration import run_grid_calibration
from eyeremote.core.calibration.common import _draw_progress
from eyeremote.core.utils.draw import draw_cursor
from eyeremote.core.utils.screen import get_screen_size, get_pixels_per_cm
from eyeremote.core.utils.video import open_camera


# ── Blue-noise point sampler with edge/border weighting ───────────────────────

class BlueNoiseSampler:
    def __init__(self, w: int, h: int, margin: float = 0.08):
        self.w, self.h = w, h
        self.mx, self.my = int(w * margin), int(h * margin)

    def sample(
        self,
        n: int,
        k: int = 30,
        edge_fraction: float = 0.5,
        border_fraction: float = 0.2,
    ) -> List[Tuple[int, int]]:
        """
        Sample n points across 3 zones:
        - border_fraction → thin strip right at screen edge (2% margin)
        - edge_fraction   → outer region (standard margin)
        - remainder       → inner centre region
        """
        n_border = int(n * border_fraction)
        n_edge   = int(n * edge_fraction)
        n_inner  = n - n_border - n_edge

        border_margin_x = int(self.w * 0.03)
        border_margin_y = int(self.h * 0.03)
        inner_x0 = int(self.w * 0.25)
        inner_x1 = int(self.w * 0.75)
        inner_y0 = int(self.h * 0.25)
        inner_y1 = int(self.h * 0.75)

        def _blue_noise(count, x0, y0, x1, y1, existing):
            pts = list(existing)
            result = []
            for _ in range(count):
                best, best_d2 = None, -1
                for _ in range(k):
                    x = random.randint(x0, x1)
                    y = random.randint(y0, y1)
                    d2 = (
                        min((x - px) ** 2 + (y - py) ** 2 for px, py in pts)
                        if pts else 1e9
                    )
                    if d2 > best_d2:
                        best, best_d2 = (x, y), d2
                pts.append(best)
                result.append(best)
            return result

        def _border_sample(count, existing):
            """Sample strictly inside the thin border strip at screen edges."""
            pts = list(existing)
            result = []
            for _ in range(count):
                best, best_d2 = None, -1
                for _ in range(k):
                    side = random.randint(0, 3)
                    if side == 0:   # top strip
                        x = random.randint(border_margin_x, self.w - border_margin_x)
                        y = random.randint(border_margin_y, int(self.h * 0.10))
                    elif side == 1: # bottom strip
                        x = random.randint(border_margin_x, self.w - border_margin_x)
                        y = random.randint(int(self.h * 0.90), self.h - border_margin_y)
                    elif side == 2: # left strip
                        x = random.randint(border_margin_x, int(self.w * 0.10))
                        y = random.randint(border_margin_y, self.h - border_margin_y)
                    else:           # right strip
                        x = random.randint(int(self.w * 0.90), self.w - border_margin_x)
                        y = random.randint(border_margin_y, self.h - border_margin_y)
                    d2 = (
                        min((x - px) ** 2 + (y - py) ** 2 for px, py in pts)
                        if pts else 1e9
                    )
                    if d2 > best_d2:
                        best, best_d2 = (x, y), d2
                pts.append(best)
                result.append(best)
            return result

        inner_pts  = _blue_noise(n_inner, inner_x0, inner_y0, inner_x1, inner_y1, [])
        edge_pts   = _blue_noise(n_edge, self.mx, self.my,
                                 self.w - self.mx, self.h - self.my, inner_pts)
        border_pts = _border_sample(n_border, inner_pts + edge_pts)

        all_pts = inner_pts + edge_pts + border_pts
        random.shuffle(all_pts)
        return all_pts


# ── Fixed corner + random edge points ─────────────────────────────────────────

def _corner_points(sw: int, sh: int, margin: float = 0.03):
    mx, my = int(sw * margin), int(sh * margin)
    return [
        (mx,      my),       # top-left
        (sw - mx, my),       # top-right
        (mx,      sh - my),  # bottom-left
        (sw - mx, sh - my),  # bottom-right
    ]


def _random_edge_points(sw: int, sh: int, n: int, margin: float = 0.03, exclude=None):
    mx, my = int(sw * margin), int(sh * margin)
    min_dist = min(sw, sh) // 10
    exclude = exclude or []
    pts = []
    attempts = 0
    while len(pts) < n and attempts < n * 50:
        attempts += 1
        side = random.randint(0, 3)
        if side == 0:    # top
            pt = (random.randint(mx, sw - mx), my)
        elif side == 1:  # bottom
            pt = (random.randint(mx, sw - mx), sh - my)
        elif side == 2:  # left
            pt = (mx, random.randint(my, sh - my))
        else:            # right
            pt = (sw - mx, random.randint(my, sh - my))
        if any(((pt[0]-p[0])**2 + (pt[1]-p[1])**2) < min_dist**2 for p in exclude + pts):
            continue
        pts.append(pt)
    return pts


# ── Active learning — uncertainty-based point selection ───────────────────────

def _pick_uncertain_points(
    gaze_estimator: GazeEstimator,
    all_feats: list,
    all_targs: list,
    sw: int,
    sh: int,
    n: int,
    grid_cols: int = 10,
    grid_rows: int = 8,
    margin: float = 0.08,
) -> List[Tuple[int, int]]:
    """
    Evaluate model uncertainty on a screen grid, return n highest-uncertainty
    positions as the next calibration dots.

    For each grid cell, finds the nearest collected training sample by screen
    position and uses its feature vector as proxy input for uncertainty
    estimation. Falls back to blue-noise if not enough data yet.
    """
    if len(all_feats) < 20:
        return BlueNoiseSampler(sw, sh).sample(n)

    mx, my = int(sw * margin), int(sh * margin)
    xs = np.linspace(mx, sw - mx, grid_cols, dtype=int)
    ys = np.linspace(my, sh - my, grid_rows, dtype=int)
    grid_pts = [(int(x), int(y)) for y in ys for x in xs]

    targs_arr = np.array(all_targs, dtype=np.float32)
    feats_arr = np.array(all_feats, dtype=np.float32)

    proxy_feats = []
    for gx, gy in grid_pts:
        dists = (targs_arr[:, 0] - gx) ** 2 + (targs_arr[:, 1] - gy) ** 2
        nearest = int(np.argmin(dists))
        proxy_feats.append(feats_arr[nearest])
    proxy_feats = np.array(proxy_feats, dtype=np.float32)

    try:
        uncertainty = gaze_estimator.predict_uncertainty(proxy_feats)
        scores = uncertainty.sum(axis=1)

        # Penalise grid cells that already have nearby training samples
        # so the same locations aren't revisited every session
        coverage_radius = min(sw, sh) // max(grid_cols, grid_rows)
        for i, (gx, gy) in enumerate(grid_pts):
            nearby = ((targs_arr[:, 0] - gx) ** 2 + (targs_arr[:, 1] - gy) ** 2) < coverage_radius ** 2
            if nearby.sum() >= 3:
                scores[i] = 0.0  # already well covered — skip

        sorted_idx = np.argsort(scores)[::-1]
        jitter = min(sw, sh) // (grid_cols * 2)
        min_dist = min(sw, sh) // max(grid_cols, grid_rows)
        result = []
        for i in sorted_idx:
            if len(result) >= n:
                break
            gx, gy = grid_pts[i]
            # Skip if too close to an already selected point
            if any(((gx - px) ** 2 + (gy - py) ** 2) < min_dist ** 2 for px, py in result):
                continue
            gx = int(np.clip(gx + random.randint(-jitter, jitter), mx, sw - mx))
            gy = int(np.clip(gy + random.randint(-jitter, jitter), my, sh - my))
            result.append((gx, gy))
        # Fill remaining with blue-noise if not enough diverse points found
        if len(result) < n:
            result += BlueNoiseSampler(sw, sh).sample(n - len(result))
        return result
    except Exception:
        return BlueNoiseSampler(sw, sh).sample(n)


# ── Internal helpers ───────────────────────────────────────────────────────────

def _draw_live_pred(canvas, frame, gaze_estimator: GazeEstimator):
    ft, blink, *_ = gaze_estimator.extract_features(frame)
    if ft is None or blink:
        return None, blink if blink is not None else False
    x_pred, y_pred = gaze_estimator.predict(np.array([ft]))[0]
    draw_cursor(canvas, int(x_pred), int(y_pred), alpha=1.0)
    return ft, False


def _pulse_and_capture_live(
    gaze_estimator: GazeEstimator,
    cap: cv2.VideoCapture,
    pts: List[Tuple[int, int]],
    sw: int,
    sh: int,
    show_predictions: bool = True,
    capture_duration: float = 1.5,
    is_incremental: bool = False,
) -> Optional[Tuple[List, List]]:
    """Animate each point and collect feature/target pairs."""
    feats, targs = [], []
    total = len(pts)
    for idx, (x, y) in enumerate(pts):
        # Pulse phase (1s) — animate dot, optionally show live gaze cursor
        pulse_start = time.time()
        while time.time() - pulse_start < 1.0:
            ok, frame = cap.read()
            if not ok:
                continue
            canvas = np.zeros((sh, sw, 3), np.uint8)
            rad = 15 + int(15 * abs(np.sin((time.time() - pulse_start) * 6)))
            cv2.circle(canvas, (x, y), rad, (0, 255, 0), -1)
            if show_predictions:
                _draw_live_pred(canvas, frame, gaze_estimator)
            _draw_progress(canvas, idx + 1, total, sw)
            cv2.imshow("EyeRemote Calibration", canvas)
            if cv2.waitKey(1) == 27:
                return None

        # Capture phase — reject blinks; gaze-contingent on incremental runs
        cap_start = time.time()
        while time.time() - cap_start < capture_duration:
            ok, frame = cap.read()
            if not ok:
                continue
            canvas = np.zeros((sh, sw, 3), np.uint8)

            t = (time.time() - cap_start) / capture_duration
            ang = 360 * (1 - (t * t * (3 - 2 * t)))

            if show_predictions:
                ft, blink = _draw_live_pred(canvas, frame, gaze_estimator)
            else:
                ft, blink, *_ = gaze_estimator.extract_features(frame)

            dot_color = (0, 255, 0)  # green default
            if ft is not None and not blink:
                feats.append(ft)
                targs.append([x, y])
                dot_color = (0, 255, 255)

            cv2.circle(canvas, (x, y), 20, dot_color, -1)
            cv2.ellipse(canvas, (x, y), (40, 40), 0, -90, -90 + ang,
                        (255, 255, 255), 4)
            _draw_progress(canvas, idx + 1, total, sw)
            cv2.imshow("EyeRemote Calibration", canvas)
            if cv2.waitKey(1) == 27:
                return None

    return feats, targs


# ── Accuracy test ─────────────────────────────────────────────────────────────

# Fixed 9-point grid at 10/50/90% of screen — same every test for comparability
_TEST_POINTS_RATIO = [
    (0.1, 0.1), (0.5, 0.1), (0.9, 0.1),
    (0.1, 0.5), (0.5, 0.5), (0.9, 0.5),
    (0.1, 0.9), (0.5, 0.9), (0.9, 0.9),
]


def _px_to_degrees(error_px: float, pixels_per_cm: float,
                   viewing_distance_cm: float = 60.0) -> float:
    """Convert pixel error to degrees of visual angle."""
    import math
    error_cm = error_px / pixels_per_cm
    return 2 * math.degrees(math.atan(error_cm / (2 * viewing_distance_cm)))


def run_accuracy_test(
    gaze_estimator: GazeEstimator,
    camera_index: int = 0,
    settle_time: float = 1.0,
    capture_time: float = 1.5,
    viewing_distance_cm: float = 60.0,
) -> Optional[float]:
    """
    Show 9 fixed dots and measure average prediction error in degrees of
    visual angle (using actual monitor physical size from screeninfo).

    For each dot:
      - Show dot for settle_time (let eyes settle on target)
      - Capture predictions for capture_time
      - Average predictions → compare to dot position → error in degrees

    Returns average error in degrees, or None if test was cancelled/failed.
    """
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
        # Settle phase — show dot + live gaze cursor, wait for eyes to land
        settle_start = time.time()
        while time.time() - settle_start < settle_time:
            ok, frame = cap.read()
            if not ok:
                continue
            canvas = np.zeros((sh, sw, 3), np.uint8)
            _draw_progress(canvas, i + 1, len(test_pts), sw)
            cv2.circle(canvas, (x, y), 18, (0, 200, 255), -1)   # cyan dot
            cv2.circle(canvas, (x, y), 22, (255, 255, 255), 2)  # white ring
            ft, blink, *_ = gaze_estimator.extract_features(frame)
            cv2.imshow("EyeRemote Accuracy Test", canvas)
            if cv2.waitKey(1) == 27:
                cap.release()
                cv2.destroyAllWindows()
                cv2.waitKey(1)
                return None

        # Capture phase — collect predictions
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
            avg_x = float(np.mean(preds_x))
            avg_y = float(np.mean(preds_y))
            err_px = ((avg_x - x) ** 2 + (avg_y - y) ** 2) ** 0.5
            err_deg = _px_to_degrees(err_px, px_per_cm, viewing_distance_cm)
            errors.append(err_deg)

    cap.release()
    cv2.destroyAllWindows()
    cv2.waitKey(1)

    if not errors:
        return None
    return float(np.mean(errors))


# ── Public API ─────────────────────────────────────────────────────────────────

def run_adaptive_calibration(
    gaze_estimator: GazeEstimator,
    *,
    num_random_points: int = 60,
    retrain_every: int = 10,
    show_predictions: bool = True,
    camera_index: int = 0,
    existing_X: Optional[np.ndarray] = None,
    existing_y: Optional[np.ndarray] = None,
    capture_duration: float = 1.5,
) -> Tuple[np.ndarray, np.ndarray, int]:
    """
    Run adaptive calibration and return all accumulated training data.

    Parameters
    ----------
    gaze_estimator    : GazeEstimator to train (model already loaded if incremental)
    num_random_points : how many calibration dots to show this session
    retrain_every     : retrain the model after this many new dots
    show_predictions  : overlay live gaze cursor during calibration
    camera_index      : webcam index
    existing_X / existing_y : prior training data for incremental retraining.
                        When supplied the 9-point bootstrap is skipped and
                        active learning picks dots from uncertain regions.
    capture_duration  : seconds to capture samples per dot (default 1.5)

    Returns
    -------
    (X, y, dots_shown) — full accumulated dataset (old + new) plus number of
    calibration targets shown this session. Save alongside model.pkl.
    """
    is_incremental = existing_X is not None and len(existing_X) > 0

    sw, sh = get_screen_size()
    fallback_points = BlueNoiseSampler(sw, sh).sample(num_random_points)

    cap = open_camera(camera_index)
    cv2.namedWindow("EyeRemote Calibration", cv2.WND_PROP_FULLSCREEN)
    cv2.setWindowProperty(
        "EyeRemote Calibration", cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN
    )

    dots_shown = 0
    if is_incremental:
        all_feats = list(existing_X)
        all_targs = list(existing_y)
    else:
        bootstrap_feats, bootstrap_targs = run_grid_calibration(gaze_estimator, cap=cap)
        all_feats = list(bootstrap_feats)
        all_targs = list(bootstrap_targs)
        dots_shown += 49

    # For incremental sessions: fixed structure per session
    # 4 corners + 8 random edges + remaining split active/blue-noise
    N_CORNERS = 4
    N_EDGES   = 8
    n_remaining = num_random_points - N_CORNERS - N_EDGES

    if is_incremental:
        corners  = _corner_points(sw, sh)
        edges    = _random_edge_points(sw, sh, N_EDGES, exclude=corners)

        if len(all_feats) >= 50:
            n_active = max(1, n_remaining // 2)
            n_noise  = n_remaining - n_active
            active_pts = _pick_uncertain_points(
                gaze_estimator, all_feats, all_targs, sw, sh, n=n_active,
            )
            # Blue-noise must not repeat points already in this session
            session_so_far = corners + edges + active_pts
            min_dist = min(sw, sh) // 10
            noise_pts = []
            for pt in fallback_points:
                if len(noise_pts) >= n_noise:
                    break
                if any(((pt[0]-p[0])**2 + (pt[1]-p[1])**2) < min_dist**2
                       for p in session_so_far + noise_pts):
                    continue
                noise_pts.append(pt)
            # Fill remainder if not enough non-overlapping points
            if len(noise_pts) < n_noise:
                noise_pts += BlueNoiseSampler(sw, sh).sample(n_noise - len(noise_pts))
            fallback_points = [p for p in fallback_points if p not in noise_pts]
        else:
            active_pts = []
            noise_pts  = fallback_points[:n_remaining]
            fallback_points = fallback_points[n_remaining:]

        # Order: corners → edges → active learning → blue-noise
        session_pts = corners + edges + active_pts + noise_pts
        dots_remaining = 0
        retrain_chunk = session_pts
    else:
        retrain_chunk = None
        dots_remaining = num_random_points

    while dots_remaining > 0 or retrain_chunk is not None:
        if retrain_chunk is not None:
            chunk = retrain_chunk
            retrain_chunk = None
        else:
            chunk_size = min(retrain_every, dots_remaining)
            chunk = fallback_points[:chunk_size]
            fallback_points = fallback_points[chunk_size:]
            dots_remaining -= chunk_size

        result = _pulse_and_capture_live(
            gaze_estimator, cap, chunk, sw, sh,
            show_predictions=show_predictions and len(all_feats) > 0,
            capture_duration=capture_duration,
            is_incremental=is_incremental,
        )
        if result is None:
            break   # ESC pressed — keep what we have
        new_feats, new_targs = result
        all_feats.extend(new_feats)
        all_targs.extend(new_targs)
        dots_shown += len(chunk)
        if all_feats:
            gaze_estimator.train(np.asarray(all_feats), np.asarray(all_targs))

    cap.release()
    cv2.destroyWindow("EyeRemote Calibration")

    if not all_feats:
        empty = np.empty((0,), dtype=np.float32)
        return empty, empty, 0

    return (
        np.asarray(all_feats, dtype=np.float32),
        np.asarray(all_targs, dtype=np.float32),
        dots_shown,
    )
