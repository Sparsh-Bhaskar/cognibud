"""Blink detection with hysteresis on fused eye openness (0 = closed, 1 = open).

The eyes count as *shut* when openness drops below ``shut_below`` and as
*reopened* only when it rises above ``open_above``. The gap between the two
stops measurement noise around a single threshold from being counted as many
blinks (the first live test counted ~38/min; people blink ~15–20/min).

Closures longer than ``max_seconds`` are sustained eye closure (a fatigue /
"eyes closed" cue), not blinks, so ordinary blinking never lowers the score.
"""

from __future__ import annotations

from typing import Optional


class BlinkDetector:
    def __init__(
        self, shut_below: float = 0.3, open_above: float = 0.6, max_seconds: float = 0.5, min_seconds: float = 0.04
    ) -> None:
        if shut_below >= open_above:
            raise ValueError("shut_below must be < open_above")
        self.shut_below = shut_below
        self.open_above = open_above
        self.max_seconds = max_seconds
        self.min_seconds = min_seconds
        self._shut_since: Optional[float] = None
        self.blinks = 0

    @property
    def shut(self) -> bool:
        return self._shut_since is not None

    def closed_for(self, now: float) -> float:
        return 0.0 if self._shut_since is None else now - self._shut_since

    def update(self, openness: Optional[float], now: float) -> bool:
        """Feed one frame (``openness=None`` when no face). Returns True when a blink completes."""
        if openness is None:
            self._shut_since = None  # face lost: don't carry a half-blink across
            return False
        if self._shut_since is None:
            if openness < self.shut_below:
                self._shut_since = now
            return False
        if openness <= self.open_above:
            return False  # still shut (or in the hysteresis band)
        duration = now - self._shut_since
        self._shut_since = None
        if self.min_seconds <= duration <= self.max_seconds:
            self.blinks += 1
            return True
        return False
