from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Protocol

from cognibud_contracts import Calibration, VisionConfig


@dataclass(frozen=True)
class RawSignal:
    """Indicators for one sampling interval, before scoring.

    The camera source aggregates every analysed frame since the previous
    read; the mock source synthesizes values. No image data ever leaves a source.
    """

    face_present: bool
    eye_openness: Optional[float] = None  # fused 0 = closed .. 1 = open; None if no face
    gaze_on_screen: Optional[float] = None  # 0 = clearly away .. 1 = on screen; None if no face
    blink: bool = False  # at least one blink completed in this interval
    blinks: int = 0  # number of blinks completed in this interval
    ear: Optional[float] = None
    head_yaw_deg: Optional[float] = None
    head_pitch_deg: Optional[float] = None
    notes_pose: bool = False  # head in the (calibrated) reading/writing pose
    pitch_rel_deg: Optional[float] = None  # head pitch relative to the calibrated screen pose, + = down
    phone_visible: Optional[bool] = None  # None = detection off or no fresh result
    debug: Dict[str, float] = field(default_factory=dict)


class SignalSource(Protocol):
    name: str

    @property
    def ready(self) -> bool: ...

    @property
    def detail(self) -> Optional[str]: ...

    def open(self) -> None:
        """Acquire resources (camera, models). May raise."""

    def read(self) -> RawSignal:
        """Produce the next signal. May block (called from a worker thread)."""

    def close(self) -> None: ...

    def apply_config(self, config: VisionConfig) -> None: ...

    def calibrate(self, step: str, seconds: float) -> Calibration:
        """Blocking. Measure one calibration step ("screen" | "closed" | "notes")."""

    @property
    def calibration(self) -> Calibration: ...

    @property
    def calibrated(self) -> bool: ...

    def stats(self) -> Dict[str, Any]: ...
