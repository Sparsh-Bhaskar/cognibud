"""Eye Aspect Ratio (Soukupová & Čech, 2016).

EAR = (|p2 - p6| + |p3 - p5|) / (2 |p1 - p4|)

with p1..p6 the six landmarks of one eye in iBUG 68 order
(right eye 36-41, left eye 42-47; p1/p4 are the corners).
"""

from __future__ import annotations

from typing import Sequence

import numpy as np

RIGHT_EYE = slice(36, 42)
LEFT_EYE = slice(42, 48)


def eye_aspect_ratio(eye: np.ndarray) -> float:
    """``eye``: (6, 2) array of points p1..p6."""
    p1, p2, p3, p4, p5, p6 = (np.asarray(p, dtype=float) for p in eye)
    horizontal = np.linalg.norm(p1 - p4)
    if horizontal < 1e-6:
        return 0.0
    return float((np.linalg.norm(p2 - p6) + np.linalg.norm(p3 - p5)) / (2.0 * horizontal))


def mean_ear(landmarks: np.ndarray) -> float:
    """Average EAR of both eyes from a (68, 2) landmark array."""
    lm = np.asarray(landmarks, dtype=float).reshape(-1, 2)
    if lm.shape[0] < 48:
        raise ValueError(f"expected 68 landmarks, got {lm.shape[0]}")
    return (eye_aspect_ratio(lm[RIGHT_EYE]) + eye_aspect_ratio(lm[LEFT_EYE])) / 2.0


def eye_openness(ear: float, ear_open: float, closed_fraction: float) -> float:
    """Map EAR to 0 (closed) .. 1 (normally open) relative to the user's baseline."""
    closed = ear_open * closed_fraction
    if ear_open <= closed:
        return 1.0
    return float(min(1.0, max(0.0, (ear - closed) / (ear_open - closed))))


def median(values: Sequence[float]) -> float:
    return float(np.median(np.asarray(values, dtype=float)))
