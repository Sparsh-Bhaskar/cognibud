"""Head yaw/pitch from 68 landmarks via solvePnP against a generic 3D face.

Conventions (camera frame: x right, y down, z away from the camera):
  yaw   > 0  face turned towards the image's right side
  pitch > 0  face tilted down (e.g. looking at the desk)
Both 0 for a face looking straight into the camera.

Angles come from the face's forward (normal) vector, which avoids Euler-angle
wrap-around problems. Accuracy is a few degrees at best with a generic face
model; good enough for "facing the screen or not".
"""

from __future__ import annotations

import math
from typing import Optional, Tuple

import cv2
import numpy as np

# iBUG-68 indices: nose tip, chin, right-eye outer corner, left-eye outer
# corner, right mouth corner, left mouth corner.
LANDMARK_IDX = [30, 8, 36, 45, 48, 54]

# Generic face model (mm-ish), in camera orientation (y down, +z = away from
# camera), nose tip at the origin facing the camera.
MODEL_POINTS = np.array(
    [
        (0.0, 0.0, 0.0),
        (0.0, 330.0, 65.0),
        (-225.0, -170.0, 135.0),
        (225.0, -170.0, 135.0),
        (-150.0, 150.0, 125.0),
        (150.0, 150.0, 125.0),
    ],
    dtype=np.float64,
)


def camera_matrix(width: int, height: int) -> np.ndarray:
    f = float(width)  # approximate focal length; fine for relative angles
    return np.array([[f, 0, width / 2.0], [0, f, height / 2.0], [0, 0, 1]], dtype=np.float64)


def angles_from_rotation(rvec: np.ndarray) -> Tuple[float, float]:
    rot, _ = cv2.Rodrigues(rvec)
    forward = rot @ np.array([0.0, 0.0, -1.0])  # face normal, points at camera when frontal
    fx, fy, fz = forward
    yaw = math.degrees(math.atan2(fx, -fz))
    pitch = math.degrees(math.atan2(fy, math.hypot(fx, fz)))
    return yaw, pitch


def head_pose(landmarks: np.ndarray, width: int, height: int) -> Optional[Tuple[float, float]]:
    lm = np.asarray(landmarks, dtype=np.float64).reshape(-1, 2)
    image_points = lm[LANDMARK_IDX]
    ok, rvec, _tvec = cv2.solvePnP(
        MODEL_POINTS, image_points, camera_matrix(width, height), np.zeros(4), flags=cv2.SOLVEPNP_ITERATIVE
    )
    if not ok:
        return None
    return angles_from_rotation(rvec)
