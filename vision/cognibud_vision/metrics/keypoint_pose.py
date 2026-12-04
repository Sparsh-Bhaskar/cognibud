"""Approximate head yaw/pitch from the face detector's 5 keypoints (YuNet).

Why not the 68-point LBF landmarks + solvePnP: in the labelled test the LBF
shape stayed frontal when the head was clearly turned (median estimate −3°/+9°
for full head turns), so turns were invisible. YuNet's eye/nose/mouth
keypoints come from the detector itself and follow the head.

Geometry (image coordinates, x right, y down):
  yaw:   where the nose tip sits between the two eyes.
         r = (d_left − d_right) / (d_left + d_right), d = horizontal nose–eye distance
         0 when frontal, → ±1 towards profile. yaw ≈ asin(r).
         + = face turned towards the image's right (same convention as before).
  pitch: where the nose tip sits between the eye line and the mouth line.
         q = (nose_y − eye_y) / (mouth_y − eye_y); grows when the head tilts down
         because the nose tip protrudes. pitch ≈ asin((q − Q0) / DEPTH).
         + = tilted down.
Absolute values are rough; decisions use the difference from the calibrated
"looking at the screen" pose.
"""

from __future__ import annotations

import math
from typing import Optional, Sequence, Tuple

Q0 = 0.55  # nose position between eyes and mouth for a frontal face (typical)
DEPTH = 0.6  # nose protrusion relative to the eye–mouth distance (typical)


def _asin_deg(v: float) -> float:
    return math.degrees(math.asin(max(-1.0, min(1.0, v))))


def keypoint_pose(kps: Sequence[float]) -> Optional[Tuple[float, float, Tuple[Tuple[float, float], Tuple[float, float]]]]:
    """``kps`` = YuNet keypoints (x_re, y_re, x_le, y_le, x_nose, y_nose, x_rm, y_rm, x_lm, y_lm).

    Returns (yaw_deg, pitch_deg, (eye_left_in_image, eye_right_in_image)) or None.
    """
    e1, e2 = (kps[0], kps[1]), (kps[2], kps[3])
    nose = (kps[4], kps[5])
    m1, m2 = (kps[6], kps[7]), (kps[8], kps[9])
    eye_l, eye_r = (e1, e2) if e1[0] <= e2[0] else (e2, e1)  # by image x
    span = eye_r[0] - eye_l[0]
    if span < 4:
        return None
    d_l = nose[0] - eye_l[0]
    d_r = eye_r[0] - nose[0]
    r = (d_l - d_r) / (abs(d_l) + abs(d_r) + 1e-6)
    yaw = _asin_deg(r)

    eye_y = (eye_l[1] + eye_r[1]) / 2
    mouth_y = (m1[1] + m2[1]) / 2
    h = mouth_y - eye_y
    if h < 3:
        return None
    q = (nose[1] - eye_y) / h
    pitch = _asin_deg((q - Q0) / DEPTH)
    return yaw, pitch, (eye_l, eye_r)
