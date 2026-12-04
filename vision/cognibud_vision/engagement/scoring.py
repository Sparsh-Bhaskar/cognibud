"""Engagement scoring and activity/state classification. Pure logic, no I/O.

Per sample (≈5 Hz):

1. **Activity** (highest priority first)
     phone         a phone in hand is in view (held for ``phone_hold_seconds`` after a detection)
     absent        no face (except: face lost while bent over notes → still notes for a grace period)
     eyes_closed   average eye openness over ``eyes_window_seconds`` below ``eyes_closed_openness``
                   for ≥ ``eyes_closed_after_seconds`` (≥ ``eyes_closed_looking_down_seconds`` when
                   the head is tilted down: eyelids drop while reading)
     looking_away  head turned away from both screen and notes
     notes         head tilted down towards the desk (counts as engaged)
     screen        otherwise

2. **Score**: raw = presence_ratio × attention
     attention = 0                                   phone / absent / eyes_closed
               = 1 × eye_factor                      notes
               = gaze_on_screen × eye_factor         screen / looking_away
     eye_factor = 0.7 + 0.3 × eye_openness           (mild: drowsy eyes lower it a bit)
   smoothed = α·raw + (1−α)·previous

3. **State** (highest priority first)
     away        no face for ≥ away_after_seconds (and no phone in view)
     distracted  phone in view for ≥ phone_distracted_after_seconds, or
                 looking away for ≥ distracted_after_seconds
     focused / decreasing / low   from the smoothed score thresholds

Deciding *whether to alert* (cooldowns, Pomodoro breaks) is the laptop
backend's job, not this module's.
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace
from datetime import datetime, timezone
from typing import Deque, Optional, Tuple

from cognibud_contracts import Activity, AttentionState, EngagementSample, VisionConfig

from cognibud_vision.sources.base import RawSignal

GAZE_AWAY_BELOW = 0.5  # head-on-screen score below this = looking away


def classify_pose(signal: RawSignal) -> Optional[Activity]:
    """Head-pose activity for a face that is visible."""
    if not signal.face_present:
        return None
    if signal.notes_pose:
        return Activity.notes
    if signal.gaze_on_screen is not None and signal.gaze_on_screen < GAZE_AWAY_BELOW:
        return Activity.looking_away
    return Activity.screen


def attention_factor(activity: Activity, signal: RawSignal) -> float:
    if activity in (Activity.phone, Activity.absent, Activity.eyes_closed, Activity.unknown):
        return 0.0
    openness = signal.eye_openness if signal.eye_openness is not None else 1.0
    eye_factor = 0.7 + 0.3 * min(1.0, max(0.0, openness))
    if activity is Activity.notes:
        return eye_factor
    gaze = signal.gaze_on_screen if signal.gaze_on_screen is not None else 1.0
    return min(1.0, max(0.0, gaze)) * eye_factor


def classify_state(
    smoothed: float,
    cfg: VisionConfig,
    away_seconds: float = 0.0,
    phone_seconds: float = 0.0,
    looking_away_seconds: float = 0.0,
    phone_visible: bool = False,
) -> AttentionState:
    if away_seconds > 0 and away_seconds >= cfg.away_after_seconds and not phone_visible:
        return AttentionState.away
    if phone_visible and phone_seconds >= cfg.phone_distracted_after_seconds:
        return AttentionState.distracted
    if looking_away_seconds > 0 and looking_away_seconds >= cfg.distracted_after_seconds:
        return AttentionState.distracted
    if smoothed >= cfg.focused_threshold:
        return AttentionState.focused
    if smoothed >= cfg.low_threshold:
        return AttentionState.decreasing
    return AttentionState.low


class _Timer:
    """How long a condition has been true, ignoring interruptions shorter than ``grace``.

    During a gap the timer reports 0 but keeps its start, so a 1-s detector glitch in
    the middle of a 30-s head turn doesn't restart the 25-s countdown.
    """

    def __init__(self, grace: float = 0.0) -> None:
        self.grace = grace
        self.since: Optional[float] = None
        self.last_true: Optional[float] = None

    def update(self, active: bool, now: float) -> float:
        if active:
            if self.since is None or self.last_true is None or now - self.last_true > self.grace:
                self.since = now
            self.last_true = now
            return now - self.since
        if self.last_true is not None and now - self.last_true > self.grace:
            self.since = self.last_true = None
        return 0.0


class EngagementEngine:
    def __init__(self, config: VisionConfig, session_id: Optional[str] = None) -> None:
        self.config = config
        self.session_id = session_id
        self._seq = 0
        self._smoothed: Optional[float] = None
        self._presence: Deque[Tuple[float, bool]] = deque()
        self._last_face_t: Optional[float] = None
        self._first_t: Optional[float] = None
        self._blinks = 0
        g = config.interruption_grace_seconds
        self._shut = _Timer(grace=min(1.0, g))
        self._looking_away = _Timer(grace=g)
        self._phone = _Timer(grace=g)
        self._eyes: Deque[Tuple[float, float]] = deque()
        self._last_notes_t: Optional[float] = None
        self._phone_visible = False
        self._activity = Activity.unknown
        self._activity_since: Optional[float] = None

    def _presence_ratio(self, now: float, present: bool) -> float:
        self._presence.append((now, present))
        horizon = now - self.config.presence_window_seconds
        while self._presence and self._presence[0][0] < horizon:
            self._presence.popleft()
        return sum(1 for _, p in self._presence if p) / len(self._presence)

    def update(self, signal: RawSignal, now: float, wall_time: Optional[datetime] = None) -> EngagementSample:
        """Feed one signal. ``now`` is a monotonic timestamp in seconds."""
        cfg = self.config
        if self._first_t is None:
            self._first_t = now
        g = cfg.interruption_grace_seconds  # config can change at runtime
        self._looking_away.grace = self._phone.grace = g
        self._shut.grace = min(1.0, g)
        face = signal.face_present
        # Bent over the notebook the face detector often loses the face for a few seconds.
        notes_hold = (not face and self._last_notes_t is not None
                      and now - self._last_notes_t <= cfg.notes_face_loss_grace_seconds)
        if face:
            self._last_face_t = now
            self._blinks += signal.blinks or (1 if signal.blink else 0)

        # Phone: keep the last known value while the detector has no fresh result.
        if signal.phone_visible is not None:
            self._phone_visible = signal.phone_visible
        if not cfg.phone_detection_enabled:
            self._phone_visible = False
        phone_s = self._phone.update(self._phone_visible, now)

        # Eyes: the per-frame open/closed model is noisy, so average over a short window.
        if face and signal.eye_openness is not None:
            self._eyes.append((now, signal.eye_openness))
        while self._eyes and self._eyes[0][0] < now - cfg.eyes_window_seconds:
            self._eyes.popleft()
        eye_mean = sum(v for _, v in self._eyes) / len(self._eyes) if len(self._eyes) >= 3 else None
        shut_now = face and eye_mean is not None and eye_mean < cfg.eyes_closed_openness
        shut_s = self._shut.update(shut_now, now)
        looking_down = signal.pitch_rel_deg is not None and signal.pitch_rel_deg >= cfg.eyes_down_pitch_deg
        shut_needed = cfg.eyes_closed_looking_down_seconds if (looking_down or signal.notes_pose) else cfg.eyes_closed_after_seconds

        pose = classify_pose(signal)
        if pose is Activity.notes:
            self._last_notes_t = now
        elif (face and signal.head_yaw_deg is None and self._last_notes_t is not None
              and now - self._last_notes_t <= cfg.notes_face_loss_grace_seconds):
            # Face found but no head direction (keypoints fail when bent far over the desk):
            # the student was just on their notes, so they still are (bounded by the grace period).
            pose = Activity.notes
            signal = replace(signal, notes_pose=True)
        elif face:
            self._last_notes_t = None
        away_pose_s = self._looking_away.update(pose is Activity.looking_away, now)
        present = face or notes_hold
        away_s = 0.0 if present else now - (self._last_face_t if self._last_face_t is not None else self._first_t)

        if self._phone_visible:
            activity = Activity.phone
        elif notes_hold:
            activity = Activity.notes
        elif not face:
            activity = Activity.absent
        elif shut_s >= shut_needed:
            activity = Activity.eyes_closed
        else:
            activity = pose or Activity.screen
        if activity is not self._activity:
            self._activity, self._activity_since = activity, now

        ratio = self._presence_ratio(now, present)
        raw = min(1.0, max(0.0, ratio * attention_factor(activity, signal)))
        alpha = cfg.smoothing_alpha
        self._smoothed = raw if self._smoothed is None else alpha * raw + (1 - alpha) * self._smoothed

        state = classify_state(self._smoothed, cfg, away_s, phone_s, away_pose_s, self._phone_visible)

        def r(x: Optional[float], n: int) -> Optional[float]:
            return round(x, n) if (face and x is not None) else None

        sample = EngagementSample(
            ts=wall_time or datetime.now(timezone.utc),
            seq=self._seq,
            session_id=self.session_id,
            face_present=face,
            eye_openness=r(signal.eye_openness, 3),
            gaze_on_screen=r(signal.gaze_on_screen, 3),
            presence_ratio=round(ratio, 4),
            blink_count=self._blinks,
            ear=r(signal.ear, 4),
            head_yaw_deg=r(signal.head_yaw_deg, 1),
            head_pitch_deg=r(signal.head_pitch_deg, 1),
            score_raw=round(raw, 4),
            score_smoothed=round(self._smoothed, 4),
            state=state,
            away_seconds=round(away_s, 2),
            activity=activity,
            activity_seconds=round(now - (now if self._activity_since is None else self._activity_since), 2),
            phone_visible=self._phone_visible if cfg.phone_detection_enabled else None,
            eyes_closed_seconds=round(shut_s, 2),
            looking_away_seconds=round(away_pose_s, 2),
            debug={**{k: round(v, 4) for k, v in signal.debug.items()},
                   **({"eye_mean": round(eye_mean, 3)} if eye_mean is not None else {})},
        )
        self._seq += 1
        return sample
