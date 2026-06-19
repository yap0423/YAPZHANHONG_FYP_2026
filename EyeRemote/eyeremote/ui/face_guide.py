"""
Face positioning guide — reusable overlay for camera frames.

Draws an oval guide, evaluates lighting, checks head pose.
Import and call apply_face_guide(frame) wherever a camera preview needs it.
"""

import cv2
import numpy as np
import math

# Oval as fraction of frame dimensions
_OVAL_W = 0.38   # half-axis horizontal — ICAO 9303: face centred with side margins
_OVAL_H = 0.55   # half-axis vertical — ICAO 9303: face occupies ~70-80% of frame height

# BGR colours
_COLOR_OK   = (180, 220, 0)    # green-cyan
_COLOR_DARK = (60,  60,  200)  # red-ish
_COLOR_BRIGHT = (0, 180, 255)  # orange

_BRIGHTNESS_LOW  = 60   # ISO 29794-5 / NIST FRVT: below ~50 is underexposed
_BRIGHTNESS_HIGH = 200  # above ~200 is overexposed


def face_in_oval(frame: np.ndarray):
    """
    Return (in_oval: bool, bbox: tuple|None) where bbox is (x, y, w, h) of the
    best detected face, or None if no face found.
    """
    import cv2 as _cv2
    h, w = frame.shape[:2]
    cx, cy = w // 2, h // 2
    rx = int(w * _OVAL_W)
    ry = int(h * _OVAL_H)

    gray = _cv2.cvtColor(frame, _cv2.COLOR_BGR2GRAY)
    detector = _cv2.CascadeClassifier(
        _cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    faces = detector.detectMultiScale(gray, 1.1, 5, minSize=(60, 60))
    if len(faces) == 0:
        return False, None

    def _in_ellipse(px, py):
        return ((px - cx) ** 2 / rx ** 2) + ((py - cy) ** 2 / ry ** 2) <= 1.0

    best = None
    for (x, y, fw, fh) in faces:
        if best is None:
            best = (x, y, fw, fh)
        corners = [
            (x,       y),
            (x + fw,  y),
            (x,       y + fh),
            (x + fw,  y + fh),
        ]
        if all(_in_ellipse(px, py) for px, py in corners):
            return True, (x, y, fw, fh)
    return False, best


_YAW_LIMIT   = math.radians(15)   # ±15° — ISO 19794-5 / NIST FRVT safe zone for face rec + gaze
_PITCH_LIMIT = math.radians(15)   # ±15° — same basis
_ROLL_LIMIT  = math.radians(10)   # ±10° — tighter; gaze accuracy sensitive to head tilt

# Cached landmarker — initialised once on first call
_pose_landmarker = None
_pose_mp = None
_pose_ts = 0


def get_head_pose(frame: np.ndarray):
    """
    Return (yaw, pitch, roll) in radians using solvePnP with a standard
    3D face model — gives correct world-aligned Euler angles.
    """
    global _pose_landmarker, _pose_mp, _pose_ts
    import time

    if _pose_landmarker is None:
        try:
            from eyeremote.core.gaze import _create_face_landmarker
            _pose_mp, _pose_landmarker = _create_face_landmarker(model_path=None)
        except Exception:
            return None

    try:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        rgb = np.ascontiguousarray(rgb)
        mp_img = _pose_mp.Image(image_format=_pose_mp.ImageFormat.SRGB, data=rgb)
        ts_ms = int(time.time() * 1000)
        if ts_ms <= _pose_ts:
            ts_ms = _pose_ts + 1
        _pose_ts = ts_ms

        result = _pose_landmarker.detect_for_video(mp_img, ts_ms)
        if not result.face_landmarks:
            return None

        lms = result.face_landmarks[0]
        h, w = frame.shape[:2]

        # 6 stable 2D landmark positions (pixel coords)
        idxs_2d = [1, 152, 33, 263, 61, 291]
        pts_2d = np.array(
            [(lms[i].x * w, lms[i].y * h) for i in idxs_2d],
            dtype=np.float64,
        )

        # Corresponding 3D model points (generic face in mm)
        pts_3d = np.array([
            [0.0,    0.0,    0.0],    # nose tip
            [0.0,  -63.6,  -12.5],   # chin
            [-43.3,  32.7,  -26.0],  # left eye outer
            [43.3,   32.7,  -26.0],  # right eye outer
            [-28.9, -28.9,  -24.1],  # left mouth corner
            [28.9,  -28.9,  -24.1],  # right mouth corner
        ], dtype=np.float64)

        focal = w
        cam_matrix = np.array([
            [focal, 0,     w / 2],
            [0,     focal, h / 2],
            [0,     0,     1    ],
        ], dtype=np.float64)

        ok, rvec, _ = cv2.solvePnP(
            pts_3d, pts_2d, cam_matrix,
            np.zeros((4, 1)), flags=cv2.SOLVEPNP_ITERATIVE,
        )
        if not ok:
            return None

        R, _ = cv2.Rodrigues(rvec)
        # The face model's neutral pose has a ~180° offset around X because
        # the model Z-axis points away from the camera. Cancel it out by
        # pre-multiplying with Rx(180°) = diag(1,-1,-1).
        Rx180 = np.array([[1, 0, 0], [0, -1, 0], [0, 0, -1]], dtype=np.float64)
        R = Rx180 @ R
        pitch = math.atan2(R[2, 1], R[2, 2])
        yaw   = math.atan2(-R[2, 0], math.sqrt(R[2, 1]**2 + R[2, 2]**2))
        roll  = math.atan2(R[1, 0], R[0, 0])
        return float(yaw), float(pitch), float(roll)
    except Exception:
        return None


def get_head_distance(frame: np.ndarray) -> float:
    """
    Return estimated head-to-camera distance in cm using MediaPipe transformation matrix.
    Returns 0.0 if unavailable.
    """
    global _pose_landmarker, _pose_mp, _pose_ts
    import time

    if _pose_landmarker is None:
        try:
            from eyeremote.core.gaze import _create_face_landmarker
            _pose_mp, _pose_landmarker = _create_face_landmarker(model_path=None)
        except Exception:
            return 0.0

    try:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        rgb = np.ascontiguousarray(rgb)
        mp_img = _pose_mp.Image(image_format=_pose_mp.ImageFormat.SRGB, data=rgb)
        ts_ms = int(time.time() * 1000)
        if ts_ms <= _pose_ts:
            ts_ms = _pose_ts + 1
        _pose_ts = ts_ms
        result = _pose_landmarker.detect_for_video(mp_img, ts_ms)
        if not result.face_landmarks:
            return 0.0
        if result.facial_transformation_matrixes:
            mat = result.facial_transformation_matrixes[0]
            return abs(float(mat[2][3]))
    except Exception:
        pass
    return 0.0


def check_head_pose(frame: np.ndarray):
    """
    Returns (ok: bool, hint: str).
    ok=True when head is frontal within allowed limits.
    """
    pose = get_head_pose(frame)
    if pose is None:
        return False, "Cannot detect head pose"

    yaw, pitch, roll = pose
    if abs(yaw) > _YAW_LIMIT:
        direction = "right" if yaw > 0 else "left"
        return False, f"Turn head back — facing too far {direction}"
    if abs(pitch) > _PITCH_LIMIT:
        direction = "down" if pitch > 0 else "up"
        return False, f"Tilt chin {direction} slightly to level head"
    if abs(roll) > _ROLL_LIMIT:
        direction = "right" if roll > 0 else "left"
        return False, f"Straighten head — tilting to the {direction}"
    return True, "Head: Straight ✓"


def apply_face_guide(frame: np.ndarray, face_present: bool = None) -> tuple:
    """
    Draw an oval face-positioning guide, evaluate lighting, and reflect
    face-detection state.

    Parameters
    ----------
    frame        : BGR frame from OpenCV
    face_present : True/False from a periodic face-detection check,
                   or None if unknown (no check done yet).

    Returns
    -------
    annotated : np.ndarray  — frame with guide drawn on it
    hint      : str         — short text to show the user
    light_ok  : bool        — True when lighting is acceptable
    """
    h, w = frame.shape[:2]
    cx, cy = w // 2, h // 2
    rx = int(w * _OVAL_W / 2)
    ry = int(h * _OVAL_H / 2)

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    brightness = float(np.mean(gray))

    if brightness < _BRIGHTNESS_LOW:
        hint = "Too dark — improve lighting"
        light_ok = False
        color = _COLOR_DARK
    elif brightness > _BRIGHTNESS_HIGH:
        hint = "Too bright — reduce glare or move back"
        light_ok = False
        color = _COLOR_BRIGHT
    elif face_present is True:
        hint = "Face detected  ✓  Ready to capture"
        light_ok = True
        color = _COLOR_OK
    elif face_present is False:
        hint = "No face detected — position your face in the oval"
        light_ok = True
        color = _COLOR_BRIGHT   # orange to nudge the user
    else:
        hint = "Good lighting  ·  Align face with the oval"
        light_ok = True
        color = _COLOR_OK

    out = frame.copy()

    # Darken area outside oval
    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.ellipse(mask, (cx, cy), (rx, ry), 0, 0, 360, 255, -1)
    outside = cv2.bitwise_not(mask)
    out[outside > 0] = (out[outside > 0] * 0.45).astype(np.uint8)

    # Oval border
    cv2.ellipse(out, (cx, cy), (rx, ry), 0, 0, 360, color, 2, cv2.LINE_AA)

    # Tick marks at cardinal points
    tick = 14
    for (x0, y0, x1, y1) in [
        (cx - tick, cy - ry, cx + tick, cy - ry),
        (cx - tick, cy + ry, cx + tick, cy + ry),
        (cx - rx,   cy - tick, cx - rx, cy + tick),
        (cx + rx,   cy - tick, cx + rx, cy + tick),
    ]:
        cv2.line(out, (x0, y0), (x1, y1), color, 2, cv2.LINE_AA)

    # Light indicator dot (top-right corner)
    dot_x, dot_y, dot_r = w - 20, 20, 8
    cv2.circle(out, (dot_x, dot_y), dot_r, color, -1, cv2.LINE_AA)
    dot_label = "OK" if light_ok else "!"
    cv2.putText(out, dot_label, (dot_x - 6, dot_y + 4),
                cv2.FONT_HERSHEY_SIMPLEX, 0.35, (0, 0, 0), 1, cv2.LINE_AA)

    return out, hint, light_ok
