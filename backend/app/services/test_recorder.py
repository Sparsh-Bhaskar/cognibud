"""Guided attention test: record every engagement sample with the phase label the
student was following, so thresholds can be tuned against known ground truth.

Output: <storage>/recordings/test-<laptop time>.jsonl with lines
  {"type": "label",  "received_at": ..., "label": "notes"}
  {"type": "sample", "received_at": ..., "label": "notes", ...EngagementSample}
Numbers only — never images.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel

from app.services.vision_client import VisionClient

log = logging.getLogger(__name__)


class PhaseSummary(BaseModel):
    label: str
    samples: int
    seconds: float
    states: Dict[str, float]  # state -> fraction of samples
    activities: Dict[str, float]
    mean_score: Optional[float] = None


class TestSummary(BaseModel):
    file: str
    running: bool
    started_at: Optional[datetime] = None
    current_label: Optional[str] = None
    samples: int = 0
    phases: List[PhaseSummary] = []


class TestRecorder:
    def __init__(self, vision: VisionClient, recordings_dir: Path) -> None:
        self.vision = vision
        self.dir = recordings_dir
        self.file: Optional[Path] = None
        self.label: Optional[str] = None
        self.started_at: Optional[datetime] = None
        self._task: Optional[asyncio.Task] = None
        self._samples: List[dict] = []

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def _write(self, obj: dict) -> None:
        assert self.file is not None
        with self.file.open("a") as f:
            f.write(json.dumps(obj, default=str) + "\n")

    async def start(self) -> TestSummary:
        if self.running:
            await self.stop()
        self.dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.file = self.dir / f"test-{stamp}.jsonl"
        self.started_at = datetime.now(timezone.utc)
        self.label = "start"
        self._samples = []
        self._write({"type": "label", "received_at": self.started_at.isoformat(), "label": self.label})
        self._task = asyncio.create_task(self._loop(), name="test-recorder")
        log.info("guided test recording to %s", self.file)
        return self.summary()

    def set_label(self, label: str) -> TestSummary:
        if not self.running:
            raise RuntimeError("no test is running")
        self.label = label
        self._write({"type": "label", "received_at": datetime.now(timezone.utc).isoformat(), "label": label})
        return self.summary()

    async def stop(self) -> TestSummary:
        if self._task is not None:
            await self._fetch()  # last samples
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        return self.summary()

    async def _fetch(self) -> None:
        status = self.vision.status
        if status is None or status.monitor.value != "running":
            return
        key = (status.session_id, status.started_at)
        if key != getattr(self, "_session_key", None):
            # First fetch of the test: skip the vision service's ~2 min backlog and start from "now".
            latest = self.vision.latest
            first = getattr(self, "_session_key", None) is None
            self._last_seq = latest.seq if (first and latest is not None and latest.session_id == status.session_id) else -1
            self._session_key = key
        try:
            items = await self.vision.recent(self._last_seq)
        except Exception as exc:  # vision hiccup: keep going
            log.debug("test recorder fetch failed: %s", exc)
            return
        now = datetime.now(timezone.utc).isoformat()
        for s in items:
            row = {"type": "sample", "received_at": now, "label": self.label, **s}
            self._write(row)
            self._samples.append(row)
            self._last_seq = max(self._last_seq, s["seq"])

    async def _loop(self) -> None:
        self._session_key, self._last_seq = None, -1
        while True:
            await self._fetch()
            await asyncio.sleep(1.0)

    def summary(self) -> TestSummary:
        by_label: Dict[str, List[dict]] = defaultdict(list)
        order: List[str] = []
        for s in self._samples:
            if s["label"] not in by_label:
                order.append(s["label"])
            by_label[s["label"]].append(s)
        phases = []
        for label in order:
            rows = by_label[label]
            n = len(rows)
            states, acts = Counter(r["state"] for r in rows), Counter(r["activity"] for r in rows)
            phases.append(PhaseSummary(
                label=label, samples=n, seconds=round(n / 5.0, 1),
                states={k: round(v / n, 3) for k, v in states.most_common()},
                activities={k: round(v / n, 3) for k, v in acts.most_common()},
                mean_score=round(sum(r["score_smoothed"] for r in rows) / n, 3) if n else None,
            ))
        return TestSummary(file=str(self.file) if self.file else "", running=self.running,
                           started_at=self.started_at, current_label=self.label if self.running else None,
                           samples=len(self._samples), phases=phases)
