"""
Camera utility — detects available cameras once at startup and caches
a dict of {opencv_index: friendly_name}.

Call detect_cameras() once when no camera is open (app startup).
Use get_camera_map() / get_camera_label() everywhere else.
"""

import subprocess
import json
import cv2
from typing import Optional

# {opencv_index: friendly_name}
_camera_map: Optional[dict[int, str]] = None


def detect_cameras() -> dict[int, str]:
    """
    Build index→name map by:
      1. Querying Windows PnP for friendly names (in DirectShow order)
      2. Probing each index with OpenCV to confirm it opens
    Safe to call only when no camera is currently open.
    """
    global _camera_map

    # Get friendly names from PnP (no status filter — preserves correct order)
    pnp_names: list[str] = []
    try:
        result = subprocess.run(
            ["powershell", "-Command",
             "Get-PnpDevice -Class Camera -PresentOnly | Select-Object FriendlyName | ConvertTo-Json"],
            capture_output=True, text=True, timeout=5,
        )
        data = json.loads(result.stdout)
        if isinstance(data, dict):
            data = [data]
        pnp_names = [d.get("FriendlyName", "") for d in data]
    except Exception:
        pass

    # Probe each OpenCV index; assign PnP name by position
    result_map: dict[int, str] = {}
    for i in range(max(5, len(pnp_names))):
        cap = cv2.VideoCapture(i, cv2.CAP_DSHOW)
        if cap.isOpened():
            cap.release()
            name = pnp_names[i] if i < len(pnp_names) else f"Camera {i}"
            result_map[i] = name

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
