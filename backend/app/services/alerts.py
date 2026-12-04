"""Alert policy: decides *when* to notify the student. Pure logic, no I/O.

The Jetson already turns camera signals into a smoothed score and a state
(focused / decreasing / low / distracted / away). This policy adds the parts
only the laptop knows about: it is fed only during focus phases of a study
session, and it adds delays, cooldowns and one-alert-per-episode so the
student is not nagged.

Rules (thresholds come from ``AlertSettings``):

* An **episode** starts when attention is poor: smoothed score below
  ``low_score_threshold``, or state ``distracted`` / ``away``. It ends after
  ``recovery_seconds`` of good attention.
* Within an episode the first alert fires when one of these holds:
    - ``away``:        state away for ≥ ``away_alert_seconds``
    - ``distracted``:  state distracted (the Jetson already waited: phone 5 s, looking away 25 s)
    - ``low_attention``: poor attention for ≥ ``low_seconds`` (the spec's "below 0.5 for ~30 s")
  Further alerts in the same episode only every ``repeat_seconds``.
* Across episodes, no two alerts within ``cooldown_seconds``.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass
from typing import Deque, Optional, Tuple

from pydantic import BaseModel, Field


class AlertSettings(BaseModel):
    enabled: bool = True
    low_score_threshold: float = Field(default=0.5, ge=0, le=1)
    low_seconds: float = Field(default=30.0, ge=5, le=600)
    distracted_alerts: bool = Field(default=True, description="Alert as soon as the Jetson reports 'distracted' (phone / looking away)")
    away_alert_seconds: float = Field(default=60.0, ge=5, le=3600)
    cooldown_seconds: float = Field(default=60.0, ge=0, le=3600, description="Minimum gap between any two alerts")
    repeat_seconds: float = Field(default=180.0, ge=30, le=3600, description="Remind again if the same episode continues")
    recovery_seconds: float = Field(default=5.0, ge=0, le=120, description="Good attention this long ends an episode")


@dataclass(frozen=True)
class AlertEvent:
    kind: str  # low_attention | distracted | away
    reason: str  # phone | looking_away | eyes_closed | away | low
    message: str


MESSAGES = {
    ("distracted", "phone"): "Phone spotted — put it away to get back into focus.",
    ("distracted", "looking_away"): "You've been looking away from your work for a while.",
    ("away", "away"): "You've stepped away. The timer is still running — pause it if you're taking a break.",
    ("low_attention", "eyes_closed"): "Your eyes have been closed for a while. Feeling tired? A short break may help.",
    ("low_attention", "looking_away"): "Your attention has drifted away from your work.",
    ("low_attention", "phone"): "Phone in hand for a while — try putting it out of reach.",
    ("low_attention", "low"): "Your focus has been low for the last half minute. Back to it?",
}


class AlertPolicy:
    def __init__(self, settings: AlertSettings) -> None:
        self.settings = settings
        self.reset()
        self._last_alert_t: Optional[float] = None  # survives reset(): cooldown spans phases

    def reset(self) -> None:
        """Forget the current episode (new focus phase, pause, resume)."""
        self._bad_since: Optional[float] = None
        self._good_since: Optional[float] = None
        self._away_since: Optional[float] = None
        self._episode_alert_t: Optional[float] = None
        self._activities: Deque[Tuple[float, str]] = deque()

    def feed(self, t: float, score: float, state: str, activity: str) -> Optional[AlertEvent]:
        """One engagement sample. ``t`` = seconds on any monotonic clock."""
        s = self.settings
        bad = score < s.low_score_threshold or state in ("distracted", "away")
        if bad:
            self._good_since = None
            if self._bad_since is None:
                self._bad_since = t
        else:
            if self._good_since is None:
                self._good_since = t
            if self._bad_since is not None and t - self._good_since >= s.recovery_seconds:
                self._bad_since = None
                self._episode_alert_t = None
                self._activities.clear()
        self._away_since = (self._away_since or t) if state == "away" else None

        if self._bad_since is not None:
            self._activities.append((t, activity))
        while self._activities and self._activities[0][0] < t - s.low_seconds:
            self._activities.popleft()

        if not s.enabled or self._bad_since is None:
            return None

        event: Optional[AlertEvent] = None
        if self._away_since is not None and t - self._away_since >= s.away_alert_seconds:
            event = self._event("away", "away")
        elif state == "distracted" and s.distracted_alerts:
            event = self._event("distracted", "phone" if activity == "phone" else "looking_away")
        elif bad and t - self._bad_since >= s.low_seconds and state != "away":
            event = self._event("low_attention", self._dominant_reason())
        if event is None:
            return None

        if self._episode_alert_t is not None and t - self._episode_alert_t < s.repeat_seconds:
            return None
        if self._last_alert_t is not None and t - self._last_alert_t < s.cooldown_seconds:
            return None
        self._episode_alert_t = self._last_alert_t = t
        return event

    def _dominant_reason(self) -> str:
        counts = Counter(a for _, a in self._activities)
        for activity, _ in counts.most_common():
            if activity in ("eyes_closed", "looking_away", "phone"):
                if counts[activity] >= 0.4 * len(self._activities):
                    return activity
        return "low"

    @staticmethod
    def _event(kind: str, reason: str) -> AlertEvent:
        return AlertEvent(kind, reason, MESSAGES.get((kind, reason), MESSAGES[("low_attention", "low")]))
