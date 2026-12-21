"""Person matting with U^2-Net-p (Apache-2.0), run locally by onnxruntime. The model ships in the
package, so nothing is downloaded. Same model as pipeline/segment.py (through rembg there)."""

from __future__ import annotations

import hashlib
import threading

import cv2
import numpy as np

from .config import MODEL_MD5, MODEL_PATH

_SESSION = None
_LOCK = threading.Lock()
_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)


def _session():
    global _SESSION
    with _LOCK:
        if _SESSION is None:
            import onnxruntime as ort

            data = MODEL_PATH.read_bytes()
            if hashlib.md5(data).hexdigest() != MODEL_MD5:
                raise RuntimeError(f"The matting model at {MODEL_PATH} is damaged (checksum mismatch). Reinstall Shaped Studio.")
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            _SESSION = ort.InferenceSession(data, sess_options=opts, providers=["CPUExecutionProvider"])
        return _SESSION


def raw_mask(bgr: np.ndarray) -> np.ndarray:
    """0-255 person mask the size of the frame."""
    h, w = bgr.shape[:2]
    rgb = cv2.cvtColor(cv2.resize(bgr, (320, 320), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB).astype(np.float32)
    rgb /= max(float(rgb.max()), 1e-6)
    x = ((rgb - _MEAN) / _STD).transpose(2, 0, 1)[None]
    sess = _session()
    pred = sess.run(None, {sess.get_inputs()[0].name: x})[0][0, 0]
    pred = (pred - pred.min()) / max(float(pred.max() - pred.min()), 1e-6)
    return cv2.resize((pred * 255).astype(np.uint8), (w, h), interpolation=cv2.INTER_LINEAR)


def keep_main_figure(mask: np.ndarray) -> tuple[np.ndarray, tuple[int, int, int, int] | None]:
    """Keep the biggest figure (as pipeline/segment.py does) and return its box (x, y, w, h)."""
    n, lab, stats, _ = cv2.connectedComponentsWithStats((mask > 127).astype(np.uint8), 8)
    if n <= 1:
        return np.zeros_like(mask), None
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    keep = cv2.dilate((lab == k).astype(np.uint8), np.ones((5, 5), np.uint8))
    box = tuple(int(stats[k, c]) for c in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT))
    return (mask * keep).astype(np.uint8), box  # type: ignore[return-value]


class TemporalMatte:
    """Per-frame masks smoothed over time, so the edge doesn't flicker."""

    def __init__(self, smoothing: float = 0.55):
        self.prev: np.ndarray | None = None
        self.a = smoothing

    def __call__(self, bgr: np.ndarray) -> np.ndarray:
        m, _ = keep_main_figure(raw_mask(bgr))
        m = cv2.GaussianBlur(m, (3, 3), 0).astype(np.float32)
        if self.prev is not None and self.prev.shape == m.shape:
            m = self.a * m + (1 - self.a) * self.prev
        self.prev = m
        return m.astype(np.uint8)
