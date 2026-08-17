from __future__ import annotations

import time
from typing import Tuple

from .base import BaseSmoother


class _LowPassFilter:
    def __init__(self):
        self._y = None
        self._a = None

    def set_alpha(self, alpha: float):
        self._a = alpha

    def filter(self, x: float) -> float:
        if self._y is None:
            self._y = x
        else:
            self._y = self._a * x + (1.0 - self._a) * self._y
        return self._y

    @property
    def last(self):
        return self._y


def _alpha(cutoff: float, dt: float) -> float:
    tau = 1.0 / (2.0 * 3.14159265 * cutoff)
    return 1.0 / (1.0 + tau / dt)


class OneEuroSmoother(BaseSmoother):
    """
    One Euro Filter for 2D gaze coordinates.

    Parameters
    ----------
    min_cutoff : float
        Minimum cutoff frequency (Hz). Lower = more smoothing when still.
        Typical range: 0.5–2.0
    beta : float
        Speed coefficient. Higher = less lag during fast movement.
        Typical range: 0.001–0.1
    d_cutoff : float
        Cutoff for derivative low-pass filter. Usually 1.0 Hz.
    """

    def __init__(
        self,
        min_cutoff: float = 1.7,
        beta: float = 0.003,
        d_cutoff: float = 1.0,
    ):
        super().__init__()
        self._min_cutoff = min_cutoff
        self._beta = beta
        self._d_cutoff = d_cutoff

        self._x_filter = _LowPassFilter()
        self._y_filter = _LowPassFilter()
        self._dx_filter = _LowPassFilter()
        self._dy_filter = _LowPassFilter()

        self._last_t = None

    def step(self, x: int, y: int) -> Tuple[int, int]:
        now = time.monotonic()
        if self._last_t is None:
            dt = 1.0 / 30.0
        else:
            dt = now - self._last_t
            if dt <= 0:
                dt = 1.0 / 30.0
        self._last_t = now

        # Derivative alpha (fixed cutoff)
        da = _alpha(self._d_cutoff, dt)

        # X axis
        dx = (x - (self._x_filter.last or x)) / dt
        self._dx_filter.set_alpha(da)
        edx = self._dx_filter.filter(dx)
        cutoff_x = self._min_cutoff + self._beta * abs(edx)
        self._x_filter.set_alpha(_alpha(cutoff_x, dt))
        sx = self._x_filter.filter(float(x))

        # Y axis
        dy = (y - (self._y_filter.last or y)) / dt
        self._dy_filter.set_alpha(da)
        edy = self._dy_filter.filter(dy)
        cutoff_y = self._min_cutoff + self._beta * abs(edy)
        self._y_filter.set_alpha(_alpha(cutoff_y, dt))
        sy = self._y_filter.filter(float(y))

        return int(sx), int(sy)
