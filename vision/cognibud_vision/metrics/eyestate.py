"""Per-user eye open/closed classifier, trained during calibration.

Why: on a low-resolution webcam the LBF landmarks never fully close, so EAR
barely changes when the eyes shut (measured on the first user: 0.316 closed vs
0.325 open), and generic detectors confuse "eyes closed" with "looking down at
notes". A tiny classifier trained on *this* user's own eyes — open at the
screen, open while reading notes, closed — separates them.

Features: HOG of two 32×32 grayscale eye patches centred on the face
detector's eye keypoints (robust to head pose), histogram-equalised.
Model: L2-regularised logistic regression (numpy). Microseconds per frame.

Privacy: eye patches live only in memory during calibration. Only the learned
model (mean/std/weights — numbers) is persisted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence, Tuple

import numpy as np

PATCH = 32
_HOG_ARGS = ((PATCH, PATCH), (16, 16), (8, 8), (8, 8), 9)


def eye_patches(gray: np.ndarray, eye_a: Tuple[float, float], eye_b: Tuple[float, float], cv2: Any) -> Optional[np.ndarray]:
    """HOG feature vector for both eyes, or None if the eyes are too small/out of frame."""
    (ax, ay), (bx, by) = eye_a, eye_b
    iod = float(np.hypot(bx - ax, by - ay))
    if iod < 12:
        return None
    half = 0.32 * iod
    h, w = gray.shape[:2]
    hog = cv2.HOGDescriptor(*_HOG_ARGS)
    feats = []
    for cx, cy in ((ax, ay), (bx, by)):
        x0, y0, x1, y1 = int(cx - half), int(cy - half), int(cx + half), int(cy + half)
        if x0 < 0 or y0 < 0 or x1 > w or y1 > h:
            return None
        patch = cv2.resize(gray[y0:y1, x0:x1], (PATCH, PATCH), interpolation=cv2.INTER_AREA)
        patch = cv2.equalizeHist(patch)
        feats.append(hog.compute(patch).ravel())
    return np.concatenate(feats).astype(np.float32)


@dataclass
class EyeStateModel:
    mean: np.ndarray
    std: np.ndarray
    w: np.ndarray
    b: float
    cv_accuracy: float
    n_open: int
    n_closed: int

    def proba_open(self, x: np.ndarray) -> float:
        z = float(((x - self.mean) / self.std) @ self.w + self.b)
        return float(1.0 / (1.0 + np.exp(-np.clip(z, -30, 30))))

    def to_json(self) -> dict:
        return {"mean": self.mean.tolist(), "std": self.std.tolist(), "w": self.w.tolist(), "b": self.b,
                "cv_accuracy": self.cv_accuracy, "n_open": self.n_open, "n_closed": self.n_closed}

    @classmethod
    def from_json(cls, d: dict) -> "EyeStateModel":
        return cls(np.asarray(d["mean"], np.float32), np.asarray(d["std"], np.float32), np.asarray(d["w"], np.float32),
                   float(d["b"]), float(d["cv_accuracy"]), int(d["n_open"]), int(d["n_closed"]))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_json()))

    @classmethod
    def load(cls, path: Path) -> Optional["EyeStateModel"]:
        try:
            return cls.from_json(json.loads(path.read_text())) if path.is_file() else None
        except Exception:
            return None


def _fit_logreg(x: np.ndarray, y: np.ndarray, l2: float = 1.0, iters: int = 400, lr: float = 0.5) -> Tuple[np.ndarray, float]:
    n, d = x.shape
    w = np.zeros(d, np.float32)
    b = 0.0
    # Balance classes so a short "closed" step isn't drowned out.
    pos = max(1, int(y.sum()))
    neg = max(1, n - pos)
    sw = np.where(y == 1, n / (2 * pos), n / (2 * neg)).astype(np.float32)
    for _ in range(iters):
        p = 1.0 / (1.0 + np.exp(-np.clip(x @ w + b, -30, 30)))
        g = (p - y) * sw
        w -= lr * ((x.T @ g) / n + l2 * w / n)
        b -= lr * float(g.mean())
    return w, b


def train(open_feats: Sequence[np.ndarray], closed_feats: Sequence[np.ndarray], folds: int = 5) -> EyeStateModel:
    """Fit on open (label 1) vs closed (label 0) and report k-fold accuracy."""
    if len(open_feats) < 10 or len(closed_feats) < 10:
        raise ValueError(f"not enough eye samples (open {len(open_feats)}, closed {len(closed_feats)}); need 10+ each")
    x = np.vstack([np.vstack(open_feats), np.vstack(closed_feats)]).astype(np.float32)
    y = np.concatenate([np.ones(len(open_feats)), np.zeros(len(closed_feats))]).astype(np.float32)
    mean, std = x.mean(axis=0), x.std(axis=0) + 1e-3
    xs = (x - mean) / std

    rng = np.random.default_rng(0)
    idx = rng.permutation(len(y))
    correct = 0
    for k in range(folds):
        test = idx[k::folds]
        trn = np.setdiff1d(idx, test)
        w, b = _fit_logreg(xs[trn], y[trn])
        pred = (xs[test] @ w + b) > 0
        correct += int((pred == (y[test] == 1)).sum())
    w, b = _fit_logreg(xs, y)
    return EyeStateModel(mean, std, w, b, correct / len(y), len(open_feats), len(closed_feats))
