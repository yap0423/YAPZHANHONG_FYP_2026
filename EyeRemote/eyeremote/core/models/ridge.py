from __future__ import annotations

from sklearn.linear_model import RidgeCV

from . import register_model
from .base import BaseModel

_ALPHAS = [0.01, 0.1, 1.0, 10.0, 100.0]


class RidgeModel(BaseModel):
    def __init__(self) -> None:
        super().__init__()
        self._init_native()

    def _init_native(self, **kw):
        self.model = RidgeCV(alphas=_ALPHAS)

    def _native_train(self, X, y):
        self.model.fit(X, y)
        print(f"[eyeremote] RidgeCV best alpha={self.model.alpha_:.4f} (n={len(X)})",
              flush=True)

    def _native_predict(self, X):
        return self.model.predict(X)


register_model("ridge", RidgeModel)
