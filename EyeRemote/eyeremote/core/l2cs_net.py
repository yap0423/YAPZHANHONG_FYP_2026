"""
L2CSNet gaze estimator — estimates gaze pitch and yaw from a BGR face crop.

Uses ResNet-50 backbone pretrained on the Gaze360 dataset.
Reference: Abdelrahman et al., "L2CS-Net: Fine-Grained Gaze Estimation in
Unconstrained Environments", BMVC 2022.

Weights (~96 MB) are downloaded automatically from HuggingFace on first use.
"""
from __future__ import annotations

import sys
import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np

_WEIGHTS_URL = (
    "https://huggingface.co/tianfxc/l2cs/resolve/main/L2CSNet_gaze360.pkl"
)
_WEIGHTS_CACHE = Path.home() / ".cache" / "eyeremote" / "l2csnet_gaze360.pkl"

_NUM_BINS  = 90    # Gaze360 model: 90 bins
_BIN_WIDTH = 4.0   # degrees per bin  → covers ±180°


def _download_weights(dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".tmp")
    try:
        req = urllib.request.Request(_WEIGHTS_URL, headers={"User-Agent": "eyeremote"})
        with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as fh:
            total = resp.headers.get("Content-Length")
            total_i = int(total) if total and total.isdigit() else None
            downloaded, last_report, start = 0, 0.0, time.time()
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                downloaded += len(chunk)
                now = time.time()
                if sys.stderr.isatty() and now - last_report >= 0.3:
                    last_report = now
                    mb = downloaded / 1e6
                    msg = (
                        f"\r[eyeremote] Downloading L2CSNet weights: "
                        f"{100*downloaded/total_i:.1f}% ({mb:.0f}/{total_i/1e6:.0f} MB)"
                        if total_i else
                        f"\r[eyeremote] Downloading L2CSNet weights: {mb:.1f} MB"
                    )
                    sys.stderr.write(msg)
                    sys.stderr.flush()
        if sys.stderr.isatty():
            sys.stderr.write(
                f"\r[eyeremote] L2CSNet weights downloaded "
                f"({downloaded/1e6:.0f} MB in {time.time()-start:.1f}s)\n"
            )
            sys.stderr.flush()
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)


def _ensure_weights(path: Path | None = None) -> Path:
    if path:
        p = Path(path)
        if p.exists():
            return p
        raise FileNotFoundError(f"L2CSNet weights not found at specified path: {p}")
    if _WEIGHTS_CACHE.exists():
        return _WEIGHTS_CACHE
    print(
        f"[eyeremote] L2CSNet weights not found — downloading (~96 MB) from HuggingFace…",
        file=sys.stderr,
    )
    _download_weights(_WEIGHTS_CACHE)
    return _WEIGHTS_CACHE


# ── Model architecture (must match saved state dict exactly) ───────────────────

def _build_model():
    """
    Build L2CSNet architecture whose layer names match the official
    pretrained weights from Ahmednull/L2CS-Net.
    """
    import torch
    import torch.nn as nn
    from torchvision.models.resnet import Bottleneck

    class L2CSNet(nn.Module):
        def __init__(self):
            super().__init__()
            self.inplanes = 64
            self.conv1   = nn.Conv2d(3, 64, 7, stride=2, padding=3, bias=False)
            self.bn1     = nn.BatchNorm2d(64)
            self.relu    = nn.ReLU(inplace=True)
            self.maxpool = nn.MaxPool2d(3, stride=2, padding=1)
            self.layer1  = self._make_layer(Bottleneck, 64,  3)
            self.layer2  = self._make_layer(Bottleneck, 128, 4, stride=2)
            self.layer3  = self._make_layer(Bottleneck, 256, 6, stride=2)
            self.layer4  = self._make_layer(Bottleneck, 512, 3, stride=2)
            self.avgpool = nn.AdaptiveAvgPool2d((1, 1))
            # Head names must match saved state dict
            self.fc_yaw_gaze   = nn.Linear(2048, _NUM_BINS)
            self.fc_pitch_gaze = nn.Linear(2048, _NUM_BINS)
            self._init_weights()

        def _make_layer(self, block, planes, blocks, stride=1):
            downsample = None
            if stride != 1 or self.inplanes != planes * block.expansion:
                downsample = nn.Sequential(
                    nn.Conv2d(self.inplanes, planes * block.expansion,
                              1, stride=stride, bias=False),
                    nn.BatchNorm2d(planes * block.expansion),
                )
            layers = [block(self.inplanes, planes, stride, downsample)]
            self.inplanes = planes * block.expansion
            for _ in range(1, blocks):
                layers.append(block(self.inplanes, planes))
            return nn.Sequential(*layers)

        def _init_weights(self):
            for m in self.modules():
                if isinstance(m, nn.Conv2d):
                    nn.init.kaiming_normal_(m.weight, mode="fan_out", nonlinearity="relu")
                elif isinstance(m, nn.BatchNorm2d):
                    nn.init.constant_(m.weight, 1)
                    nn.init.constant_(m.bias, 0)

        def forward(self, x):
            x = self.conv1(x);  x = self.bn1(x);  x = self.relu(x)
            x = self.maxpool(x)
            x = self.layer1(x); x = self.layer2(x)
            x = self.layer3(x); x = self.layer4(x)
            x = self.avgpool(x)
            x = torch.flatten(x, 1)
            return self.fc_pitch_gaze(x), self.fc_yaw_gaze(x)

    return L2CSNet()


# ── Public estimator ───────────────────────────────────────────────────────────

_ONNX_CACHE = Path.home() / ".cache" / "eyeremote" / "l2csnet_gaze360.onnx"

_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD  = np.array([0.229, 0.224, 0.225], dtype=np.float32)
_IDX  = np.arange(_NUM_BINS, dtype=np.float32)


def _export_onnx(weights_path: Path, onnx_path: Path) -> None:
    """Export the PyTorch model to ONNX once; subsequent loads use the cached file."""
    import torch
    print("[eyeremote] Exporting L2CSNet to ONNX for faster CPU inference...", file=sys.stderr)
    model = _build_model()
    state = torch.load(str(weights_path), map_location="cpu", weights_only=False)
    model.load_state_dict(state, strict=False)
    model.eval()
    dummy = torch.randn(1, 3, 448, 448)
    onnx_path.parent.mkdir(parents=True, exist_ok=True)
    # dynamo=False forces the legacy TorchScript-based ONNX exporter on torch>=2.6,
    # avoiding the dynamo/onnxscript path that crashes Windows consoles with emoji.
    with torch.no_grad():
        torch.onnx.export(
            model, (dummy,), str(onnx_path),
            dynamo=False,
            input_names=["input"],
            output_names=["pitch", "yaw"],
            opset_version=17,
            do_constant_folding=True,
        )
    print("[eyeremote] ONNX export done.", file=sys.stderr)


def _preprocess(face_bgr: np.ndarray) -> np.ndarray:
    """BGR crop → normalised float32 NCHW array for ONNX Runtime."""
    face_rgb = cv2.cvtColor(face_bgr, cv2.COLOR_BGR2RGB)
    face_rgb = cv2.resize(face_rgb, (448, 448)).astype(np.float32) / 255.0
    face_rgb = (face_rgb - _MEAN) / _STD               # HWC normalise
    return face_rgb.transpose(2, 0, 1)[np.newaxis]     # NCHW


class L2CSEstimator:
    """
    Estimates gaze direction (pitch, yaw) from a BGR face crop using L2CSNet.
    Uses ONNX Runtime for fast CPU inference (~3-5× faster than PyTorch).

    Usage::
        est = L2CSEstimator()
        pitch_rad, yaw_rad = est.estimate(face_bgr_crop)

    Positive pitch = looking down.
    Positive yaw   = looking right.
    """

    def __init__(
        self,
        weights_path: Path | None = None,
        device: str = "cpu",
    ):
        try:
            import onnxruntime as ort
        except ImportError:
            raise ImportError(
                "L2CSNet requires onnxruntime.\n"
                "Install with: pip install onnxruntime"
            )

        wp = _ensure_weights(weights_path)

        # Export to ONNX once; reuse on subsequent loads
        if not _ONNX_CACHE.exists():
            _export_onnx(wp, _ONNX_CACHE)

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 2
        opts.intra_op_num_threads = 4
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self._session = ort.InferenceSession(str(_ONNX_CACHE), sess_options=opts)
        self._input_name = self._session.get_inputs()[0].name

    def estimate(self, face_bgr: np.ndarray) -> tuple[float, float]:
        """
        Estimate gaze from a BGR face crop image.
        Returns (pitch_rad, yaw_rad) — both in radians.
        """
        inp = _preprocess(face_bgr)
        pitch_bins, yaw_bins = self._session.run(None, {self._input_name: inp})

        # Softmax → weighted expectation → degrees → radians
        def _softmax(x):
            e = np.exp(x - x.max())
            return e / e.sum()

        pitch_deg = float((_softmax(pitch_bins[0]) * _IDX).sum() * _BIN_WIDTH) - 180.0
        yaw_deg   = float((_softmax(yaw_bins[0])   * _IDX).sum() * _BIN_WIDTH) - 180.0

        return float(np.radians(pitch_deg)), float(np.radians(yaw_deg))

