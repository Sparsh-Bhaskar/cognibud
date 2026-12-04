"""Approximate "looking at the screen" score from head pose.

This is head orientation, not eye gaze: it cannot tell what the student is
reading or thinking about. Angles are relative to the calibrated pose the
student had while looking normally at the screen.
"""

from __future__ import annotations


def _falloff(excess: float, falloff: float) -> float:
    if excess <= 0:
        return 1.0
    return max(0.0, 1.0 - excess / falloff)


def angle_diff(a: float, b: float) -> float:
    """Signed smallest difference a - b in degrees, in (-180, 180]."""
    d = (a - b + 180.0) % 360.0 - 180.0
    return 180.0 if d == -180.0 else d


def gaze_score(
    yaw: float,
    pitch: float,
    yaw0: float,
    pitch0: float,
    yaw_tol: float,
    pitch_tol: float,
    falloff: float,
    notes_zone: bool = False,
    notes_min: float = 12.0,
    notes_max: float = 45.0,
) -> float:
    """1.0 = facing the screen, 0.0 = clearly turned away. Pitch +down."""
    dy = abs(angle_diff(yaw, yaw0))
    dp = angle_diff(pitch, pitch0)
    score = min(_falloff(dy - yaw_tol, falloff), _falloff(abs(dp) - pitch_tol, falloff))
    if notes_zone and notes_min <= dp <= notes_max:
        # Looking down at the desk while still roughly facing forward = reading notes.
        score = max(score, _falloff(dy - yaw_tol, falloff))
    return score
