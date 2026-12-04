"""Vision service (Jetson) API contract, version 1.

Engagement is an *estimate* derived from face presence, eye openness and
approximate gaze. It is not a measure of understanding or mental attention.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

VISION_API_VERSION = "v1"


class AttentionState(str, Enum):
    focused = "focused"
    decreasing = "decreasing"  # "Attention Decreasing"
    low = "low"  # "Low Attention"
    distracted = "distracted"  # phone in use, or looking away for a sustained period
    away = "away"
    unknown = "unknown"  # monitoring not running / no data yet


class Activity(str, Enum):
    """What the student appears to be doing right now (best guess from the camera)."""

    screen = "screen"  # facing the screen
    notes = "notes"  # head down in the calibrated notes pose (reading/writing) — counts as engaged
    looking_away = "looking_away"  # head turned away from screen and notes
    phone = "phone"  # a phone is visible to the camera
    eyes_closed = "eyes_closed"  # eyes shut for longer than a blink
    absent = "absent"  # no face
    unknown = "unknown"


class MonitorState(str, Enum):
    idle = "idle"
    running = "running"
    error = "error"


class EngagementSample(BaseModel):
    """One engagement estimate, emitted a few times per second while monitoring."""

    ts: datetime = Field(description="Timestamp from the vision device's clock (UTC)")
    seq: int = Field(ge=0, description="Monotonic sequence number, resets when monitoring restarts")
    session_id: Optional[str] = None

    face_present: bool
    # Raw indicators, each normalized to 0..1. None when no face is visible.
    eye_openness: Optional[float] = Field(default=None, ge=0, le=1)
    gaze_on_screen: Optional[float] = Field(default=None, ge=0, le=1)
    # Fraction of recent frames with a face (rolling window), 0..1.
    presence_ratio: float = Field(ge=0, le=1)

    blink_count: int = Field(default=0, ge=0, description="Blinks since monitoring started")
    # Optional raw measurements (camera source). Approximate; for display/debugging.
    ear: Optional[float] = Field(default=None, ge=0, description="Mean Eye Aspect Ratio over the interval")
    head_yaw_deg: Optional[float] = Field(default=None, description="+ = face turned towards image right")
    head_pitch_deg: Optional[float] = Field(default=None, description="+ = face tilted down")
    score_raw: float = Field(ge=0, le=1)
    score_smoothed: float = Field(ge=0, le=1)
    state: AttentionState
    away_seconds: float = Field(default=0, ge=0, description="Continuous seconds without a face")

    activity: Activity = Activity.unknown
    activity_seconds: float = Field(default=0, ge=0, description="How long the current activity has lasted")
    phone_visible: Optional[bool] = None  # None = phone detection off / no result yet
    eyes_closed_seconds: float = Field(default=0, ge=0)
    looking_away_seconds: float = Field(default=0, ge=0)
    # Per-signal values for tuning (fused eye openness inputs, phone score, ...). Numbers only.
    debug: Dict[str, float] = Field(default_factory=dict)


class VisionConfig(BaseModel):
    """Runtime-tunable thresholds. Defaults are starting points tuned on one user's
    labelled test, not validated science.

    Scoring (v2): raw = presence_ratio × attention, where attention is
    0 for phone / eyes closed / no face, 1 for reading notes, and the
    head-on-screen score otherwise — each × (0.7 + 0.3 × eye openness).
    """

    smoothing_alpha: float = Field(default=0.2, gt=0, le=1)
    focused_threshold: float = Field(default=0.7, ge=0, le=1)
    low_threshold: float = Field(default=0.5, ge=0, le=1)
    away_after_seconds: float = Field(default=5.0, ge=0)
    presence_window_seconds: float = Field(default=10.0, gt=0)
    sample_hz: float = Field(default=5.0, gt=0, le=30)

    # Gaze (head pose relative to the calibrated "looking at the screen" pose)
    yaw_tolerance_deg: float = Field(default=20.0, ge=0, le=90)
    pitch_tolerance_deg: float = Field(default=15.0, ge=0, le=90)
    gaze_falloff_deg: float = Field(default=20.0, gt=0, le=90, description="Score falls from 1 to 0 over this many degrees past tolerance")
    notes_zone_enabled: bool = Field(default=True, description="Count looking down at paper notes as engaged")
    notes_pitch_min_deg: float = Field(default=6.0, ge=0, le=90, description="Head this far below the screen pose = looking at the desk")
    notes_pitch_max_deg: float = Field(default=45.0, ge=0, le=90)
    notes_yaw_tolerance_deg: float = Field(default=50.0, ge=0, le=90, description="Notes may lie to the side: allowed head turn while looking down")
    notes_face_loss_grace_seconds: float = Field(default=8.0, ge=0, le=60, description="Face lost while bent over notes still counts as notes this long")

    # Eyes (relative to the calibrated open-eye EAR)
    eye_closed_fraction: float = Field(default=0.55, gt=0, lt=1, description="EAR at or below open_ear*this counts as fully closed")
    blink_threshold_fraction: float = Field(default=0.75, gt=0, lt=1, description="EAR below open_ear*this counts as eyes shut")
    blink_max_seconds: float = Field(default=0.5, gt=0, le=2, description="Longer closures are not blinks")
    # Blink hysteresis on eye openness (0..1, the personal eye model's "open" probability).
    blink_shut_openness: float = Field(default=0.3, ge=0, le=1)
    blink_open_openness: float = Field(default=0.6, ge=0, le=1)

    # Activity timing
    eyes_closed_after_seconds: float = Field(default=1.0, gt=0, le=30, description="Eyes shut this long = eyes closed (not a blink)")
    eyes_closed_openness: float = Field(default=0.55, ge=0, le=1, description="Average openness over eyes_window_seconds below this counts as shut")
    eyes_window_seconds: float = Field(default=2.0, gt=0, le=10, description="Eye openness is averaged over this window (the per-frame model is noisy)")
    eyes_down_pitch_deg: float = Field(default=4.0, ge=0, le=90, description="Head this far below the screen pose: eyelids drop when reading, so closed eyes need longer")
    eyes_closed_looking_down_seconds: float = Field(default=10.0, gt=0, le=120)
    distracted_after_seconds: float = Field(default=25.0, gt=0, le=600, description="Looking away this long = distracted")
    interruption_grace_seconds: float = Field(default=3.0, ge=0, le=30, description="Short glitches shorter than this don't reset the looking-away / phone timers")
    phone_detection_enabled: bool = True
    phone_score_threshold: float = Field(default=0.3, gt=0, lt=1)
    phone_min_below_face: float = Field(default=0.2, ge=-5, le=5, description="Phone centre must be this many face-heights below the face centre (in hand, not beside the head)")
    phone_score_anywhere: float = Field(default=0.55, gt=0, le=1, description="Detections this confident count wherever they are")
    phone_hold_seconds: float = Field(default=2.5, ge=0, le=30, description="Phone stays 'in view' this long after the last detection")
    phone_check_seconds: float = Field(default=1.0, ge=0.2, le=10, description="How often the phone detector runs")
    phone_distracted_after_seconds: float = Field(default=5.0, ge=0, le=600)

    @model_validator(mode="after")
    def _thresholds_ordered(self) -> "VisionConfig":
        if self.low_threshold > self.focused_threshold:
            raise ValueError("low_threshold must be <= focused_threshold")
        if self.notes_pitch_min_deg > self.notes_pitch_max_deg:
            raise ValueError("notes_pitch_min_deg must be <= notes_pitch_max_deg")
        if self.eye_closed_fraction >= self.blink_threshold_fraction:
            raise ValueError("eye_closed_fraction must be < blink_threshold_fraction")
        if self.blink_shut_openness >= self.blink_open_openness:
            raise ValueError("blink_shut_openness must be < blink_open_openness")
        return self


class VisionConfigUpdate(BaseModel):
    """Partial update for ``PUT /v1/config``; omitted fields are unchanged."""

    smoothing_alpha: Optional[float] = Field(default=None, gt=0, le=1)
    focused_threshold: Optional[float] = Field(default=None, ge=0, le=1)
    low_threshold: Optional[float] = Field(default=None, ge=0, le=1)
    away_after_seconds: Optional[float] = Field(default=None, ge=0)
    presence_window_seconds: Optional[float] = Field(default=None, gt=0)
    sample_hz: Optional[float] = Field(default=None, gt=0, le=30)
    yaw_tolerance_deg: Optional[float] = Field(default=None, ge=0, le=90)
    pitch_tolerance_deg: Optional[float] = Field(default=None, ge=0, le=90)
    gaze_falloff_deg: Optional[float] = Field(default=None, gt=0, le=90)
    notes_zone_enabled: Optional[bool] = None
    notes_pitch_min_deg: Optional[float] = Field(default=None, ge=0, le=90)
    notes_pitch_max_deg: Optional[float] = Field(default=None, ge=0, le=90)
    notes_yaw_tolerance_deg: Optional[float] = Field(default=None, ge=0, le=90)
    notes_face_loss_grace_seconds: Optional[float] = Field(default=None, ge=0, le=60)
    eye_closed_fraction: Optional[float] = Field(default=None, gt=0, lt=1)
    blink_threshold_fraction: Optional[float] = Field(default=None, gt=0, lt=1)
    blink_max_seconds: Optional[float] = Field(default=None, gt=0, le=2)
    blink_shut_openness: Optional[float] = Field(default=None, ge=0, le=1)
    blink_open_openness: Optional[float] = Field(default=None, ge=0, le=1)
    eyes_closed_after_seconds: Optional[float] = Field(default=None, gt=0, le=30)
    eyes_closed_openness: Optional[float] = Field(default=None, ge=0, le=1)
    eyes_window_seconds: Optional[float] = Field(default=None, gt=0, le=10)
    eyes_down_pitch_deg: Optional[float] = Field(default=None, ge=0, le=90)
    eyes_closed_looking_down_seconds: Optional[float] = Field(default=None, gt=0, le=120)
    interruption_grace_seconds: Optional[float] = Field(default=None, ge=0, le=30)
    distracted_after_seconds: Optional[float] = Field(default=None, gt=0, le=600)
    phone_detection_enabled: Optional[bool] = None
    phone_score_threshold: Optional[float] = Field(default=None, gt=0, lt=1)
    phone_min_below_face: Optional[float] = Field(default=None, ge=-5, le=5)
    phone_score_anywhere: Optional[float] = Field(default=None, gt=0, le=1)
    phone_hold_seconds: Optional[float] = Field(default=None, ge=0, le=30)
    phone_check_seconds: Optional[float] = Field(default=None, ge=0.2, le=10)
    phone_distracted_after_seconds: Optional[float] = Field(default=None, ge=0, le=600)


CalibrationStep = Literal["screen", "closed", "notes"]


class EyeRefs(BaseModel):
    """Mean eye-signal values in one calibration pose."""

    ear: float
    pitch_deg: Optional[float] = None
    yaw_deg: Optional[float] = None
    samples: int = 0


class Calibration(BaseModel):
    """Per-user baselines.

    ``screen`` (required): looking normally at the screen — sets the head pose
    that counts as "on screen" and the open-eye reference.
    ``closed`` (recommended): eyes shut — gives a real "closed" reference.
    ``notes`` (recommended): reading/writing at the desk — sets the notes pose
    and the open-eye reference for looking down (eyelids drop when looking down).
    """

    ear_open: float = Field(gt=0, description="Typical open-eye EAR at the screen")
    yaw_deg: float = 0.0
    pitch_deg: float = 0.0
    samples: int = Field(default=0, ge=0)
    created_at: Optional[datetime] = None
    source: str = "default"  # "default" | "calibrated" | "mock"
    screen: Optional[EyeRefs] = None
    closed: Optional[EyeRefs] = None
    notes: Optional[EyeRefs] = None
    steps_done: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    version: int = Field(default=0, description="Calibration format; older versions must be redone")
    eye_model_accuracy: Optional[float] = Field(default=None, description="Cross-validated accuracy of the personal open/closed eye model")


class CalibrateRequest(BaseModel):
    step: CalibrationStep = "screen"
    seconds: float = Field(default=5.0, ge=2, le=15)


class MonitorStartRequest(BaseModel):
    session_id: Optional[str] = Field(default=None, max_length=64)


class VisionHealth(BaseModel):
    status: str = "ok"
    service: str = "cognibud-vision"
    version: str
    api_version: str = VISION_API_VERSION
    time: datetime
    uptime_seconds: float
    source: str = Field(description="Signal source backend, e.g. 'mock' or 'camera'")


class VisionStatus(BaseModel):
    api_version: str = VISION_API_VERSION
    source: str
    source_ready: bool
    source_detail: Optional[str] = None
    monitor: MonitorState
    session_id: Optional[str] = None
    started_at: Optional[datetime] = None
    samples_emitted: int = 0
    effective_hz: Optional[float] = None
    last_error: Optional[str] = None
    calibration: Optional[Calibration] = None
    calibrated: bool = False
    source_stats: Dict[str, Any] = Field(default_factory=dict, description="e.g. analysis fps, frames processed")
