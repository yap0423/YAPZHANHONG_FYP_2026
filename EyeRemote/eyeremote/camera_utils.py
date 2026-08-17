"""
Camera utility — detects available cameras once at startup and caches
a dict of {opencv_index: friendly_name}.

Call detect_cameras() once when no camera is currently open.
Use get_camera_map() / get_camera_label() everywhere else.
"""

import subprocess
import json
import cv2
from typing import Optional

# {opencv_index: friendly_name}
_camera_map: Optional[dict[int, str]] = None

_BUILTIN_KEYWORDS = ("integrated", "built-in", "internal", "laptop", "notebook")


def _pnp_names() -> list[str]:
    """
    Return deduplicated camera friendly names from PnP, built-in cameras first
    to match OpenCV's index assignment order.
    """
    try:
        result = subprocess.run(
            ["powershell", "-Command",
             "Get-PnpDevice -Class Camera -PresentOnly | Select-Object FriendlyName | ConvertTo-Json"],
            capture_output=True, text=True, timeout=5,
        )
        data = json.loads(result.stdout)
        if isinstance(data, dict):
            data = [data]
        seen: set[str] = set()
        names: list[str] = []
        for d in data:
            name = d.get("FriendlyName", "").strip()
            if name and name not in seen:
                seen.add(name)
                names.append(name)
        # Built-in cameras always get lower OpenCV indices — sort them first
        names.sort(key=lambda n: (0 if any(k in n.lower() for k in _BUILTIN_KEYWORDS) else 1))
        return names
    except Exception:
        return []


def detect_cameras() -> dict[int, str]:
    """
    Build index→name map.
    Safe to call only when no camera is currently open.
    """
    global _camera_map

    pnp_names = _pnp_names()

    result_map: dict[int, str] = {}
    pnp_idx = 0
    for i in range(max(5, len(pnp_names))):
        cap = cv2.VideoCapture(i, cv2.CAP_DSHOW)
        if cap.isOpened():
            cap.release()
            name = pnp_names[pnp_idx] if pnp_idx < len(pnp_names) else f"Camera {i}"
            result_map[i] = name
            pnp_idx += 1

    _camera_map = result_map
    return _camera_map


def get_camera_map() -> dict[int, str]:
    """Return cached index→name map, detecting on first call."""
    if _camera_map is None:
        detect_cameras()
    return _camera_map or {}


def get_camera_name(index: int) -> str:
    """Return the friendly name for a given OpenCV index."""
    return get_camera_map().get(index, f"Camera {index}")


def get_camera_label(index: int, current_index: int) -> str:
    name = get_camera_name(index)
    suffix = " (Current)" if index == current_index else ""
    return f"{name}{suffix}"
