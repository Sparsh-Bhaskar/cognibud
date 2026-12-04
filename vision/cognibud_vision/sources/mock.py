"""Scripted synthetic signals for developing without a camera or Jetson.

Cycles through realistic-looking phases so every attention state shows up on
the dashboard within one cycle (about two and a half minutes).
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from cognibud_contracts import Calibration, EyeRefs, VisionConfig

from cognibud_vision.sources.base import RawSignal


@dataclass(frozen=True)
class Phase:
    name: str
    seconds: float
    face_prob: float
    eye_mean: float
    gaze_mean: float
    notes: bool = False
    phone: bool = False


# Every activity and state shows up within one ~2.5-minute cycle.
DEFAULT_SCRIPT: List[Phase] = [
    Phase("focused", 25, face_prob=1.0, eye_mean=0.92, gaze_mean=0.92),
    Phase("notes", 15, face_prob=1.0, eye_mean=0.85, gaze_mean=0.6, notes=True),
    Phase("looking_away", 30, face_prob=0.97, eye_mean=0.88, gaze_mean=0.15),  # → distracted after 25 s
    Phase("focused", 10, face_prob=1.0, eye_mean=0.92, gaze_mean=0.92),
    Phase("phone", 12, face_prob=0.9, eye_mean=0.8, gaze_mean=0.4, phone=True),  # → distracted after 5 s
    Phase("eyes_closed", 12, face_prob=1.0, eye_mean=0.08, gaze_mean=0.85),
    Phase("away", 12, face_prob=0.0, eye_mean=0.0, gaze_mean=0.0),
]


class MockSource:
    name = "mock"

    def __init__(
        self,
        seed: Optional[int] = None,
        script: Optional[List[Phase]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._rng = random.Random(seed)
        self._script = script or DEFAULT_SCRIPT
        self._cycle = sum(p.seconds for p in self._script)
        self._clock = clock
        self._t0: Optional[float] = None
        self._calibration = Calibration(ear_open=0.3, source="default", version=3)
        self._reads = 0

    @property
    def ready(self) -> bool:
        return self._t0 is not None

    @property
    def detail(self) -> Optional[str]:
        return f"simulated signals, phase={self.current_phase().name}" if self.ready else "not opened"

    def open(self) -> None:
        self._t0 = self._clock()

    def close(self) -> None:
        self._t0 = None

    def current_phase(self) -> Phase:
        now = self._clock()
        elapsed = (now - (now if self._t0 is None else self._t0)) % self._cycle
        for phase in self._script:
            if elapsed < phase.seconds:
                return phase
            elapsed -= phase.seconds
        return self._script[-1]

    def _noisy(self, mean: float, spread: float = 0.08) -> float:
        return min(1.0, max(0.0, self._rng.gauss(mean, spread)))

    def read(self) -> RawSignal:
        if not self.ready:
            raise RuntimeError("MockSource.read() called before open()")
        self._reads += 1
        phase = self.current_phase()
        if self._rng.random() >= phase.face_prob:
            return RawSignal(face_present=False, phone_visible=phase.phone)
        blink = self._rng.random() < 0.05  # ~15 blinks/min at 5 Hz
        return RawSignal(
            face_present=True,
            eye_openness=self._noisy(phase.eye_mean, 0.05),
            gaze_on_screen=self._noisy(phase.gaze_mean, 0.08),
            blink=blink,
            blinks=int(blink),
            notes_pose=phase.notes,
            phone_visible=phase.phone,
        )

    # --- optional source features (simulated) -----------------------------------
    def apply_config(self, config: VisionConfig) -> None:
        pass

    def calibrate(self, step: str = "screen", seconds: float = 5.0) -> Calibration:
        if not self.ready:
            raise RuntimeError("monitoring is not running")
        if step not in ("screen", "closed", "notes"):
            raise ValueError(f"unknown calibration step {step!r}")
        if step != "screen" and "screen" not in self._calibration.steps_done:
            raise ValueError("do the 'screen' step first")
        refs = EyeRefs(ear={"screen": 0.3, "closed": 0.15, "notes": 0.24}[step], samples=int(seconds * 15),
                       pitch_deg={"screen": 8.0, "closed": 9.0, "notes": 25.0}[step], yaw_deg=0.0)
        cal = self._calibration.model_copy(deep=True)
        setattr(cal, step, refs)
        if step == "screen":
            cal.ear_open, cal.pitch_deg, cal.yaw_deg = refs.ear, refs.pitch_deg, 0.0
        cal.steps_done = sorted(set(cal.steps_done) | {step}, key=["screen", "closed", "notes"].index)
        cal.samples, cal.created_at, cal.source = refs.samples, datetime.now(timezone.utc), "mock"
        if "closed" in cal.steps_done:
            cal.eye_model_accuracy = 0.97
        self._calibration = cal
        return cal

    @property
    def calibration(self) -> Calibration:
        return self._calibration

    @property
    def calibrated(self) -> bool:
        return "screen" in self._calibration.steps_done

    def stats(self) -> Dict[str, Any]:
        return {"phase": self.current_phase().name if self.ready else None, "reads": self._reads}
