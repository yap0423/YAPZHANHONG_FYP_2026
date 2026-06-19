"""
Face registration and identification using the face_recognition library
(dlib ResNet encoder → 128-dim float64 embeddings).

Install: pip install dlib face_recognition
"""

import io
import numpy as np
from typing import Optional, Tuple

import cv2

try:
    import face_recognition as _fr
    _FR_AVAILABLE = True
except ImportError:
    _FR_AVAILABLE = False


# ── Serialisation helpers ──────────────────────────────────────────────────

def embedding_to_blob(embedding: np.ndarray) -> bytes:
    """Serialize numpy float64 array to bytes for SQLite BLOB."""
    buf = io.BytesIO()
    np.save(buf, embedding)
    return buf.getvalue()


def blob_to_embedding(blob: bytes) -> np.ndarray:
    """Deserialize bytes from SQLite BLOB back to numpy array."""
    buf = io.BytesIO(blob)
    return np.load(buf)


# ── Face detection helpers ─────────────────────────────────────────────────

def get_face_embedding(frame_bgr: np.ndarray) -> Optional[np.ndarray]:
    """
    Extract 128-dim face embedding from a BGR frame.
    Returns None if no face is detected.
    Uses face_recognition if available, otherwise falls back to
    a simple OpenCV HOG approach.
    """
    if _FR_AVAILABLE:
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        locs = _fr.face_locations(rgb, model="hog")
        if not locs:
            return None
        encs = _fr.face_encodings(rgb, locs)
        if not encs:
            return None
        return encs[0]
    else:
        return _fallback_embedding(frame_bgr)


def _fallback_embedding(frame_bgr: np.ndarray) -> Optional[np.ndarray]:
    """
    Fallback: use OpenCV Haar cascade + HOG histogram as a pseudo-embedding.
    Less accurate than dlib but works without extra deps.
    """
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    detector = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    faces = detector.detectMultiScale(gray, 1.1, 5, minSize=(80, 80))
    if len(faces) == 0:
        return None
    x, y, w, h = faces[0]
    roi = cv2.resize(gray[y:y+h, x:x+w], (64, 64))
    hog = cv2.HOGDescriptor((64, 64), (16, 16), (8, 8), (8, 8), 9)
    desc = hog.compute(roi).flatten()
    # Pad or trim to 128
    if len(desc) >= 128:
        desc = desc[:128]
    else:
        desc = np.pad(desc, (0, 128 - len(desc)))
    norm = np.linalg.norm(desc)
    return desc / (norm + 1e-9)


# ── Recognition ────────────────────────────────────────────────────────────

def identify_user(
    frame_bgr: np.ndarray,
    known_embeddings: list[Tuple[int, np.ndarray]],
    threshold: float = 0.5,
) -> Optional[int]:
    """
    Given a frame and a list of (user_id, embedding) pairs,
    return the best-matching user_id or None.
    Uses Euclidean distance (face_recognition convention).
    """
    query = get_face_embedding(frame_bgr)
    if query is None:
        return None

    best_id, best_dist = None, float("inf")
    for uid, emb in known_embeddings:
        dist = float(np.linalg.norm(query - emb))
        if dist < best_dist:
            best_dist = dist
            best_id = uid

    if best_dist <= threshold:
        return best_id
    return None


def face_detected(frame_bgr: np.ndarray) -> bool:
    """Quick check: is any face visible in this frame?"""
    if _FR_AVAILABLE:
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        return len(_fr.face_locations(rgb, model="hog")) > 0
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    detector = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    faces = detector.detectMultiScale(gray, 1.1, 5, minSize=(80, 80))
    return len(faces) > 0
