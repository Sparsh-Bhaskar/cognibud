"""Monitoring loop: reads the signal source at ``sample_hz`` and keeps the latest sample.

Only derived metrics are kept in memory (a small ring buffer). Nothing is
written to disk; the laptop backend owns history.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timezone
from typing import Deque, Optional

from cognibud_contracts import Calibration, EngagementSample, MonitorState, VisionConfig, VisionStatus

from cognibud_vision.engagement import EngagementEngine
from cognibud_vision.sources.base import SignalSource

log = logging.getLogger(__name__)


class Monitor:
    def __init__(self, source: SignalSource, config: Optional[VisionConfig] = None, buffer_size: int = 600) -> None:
        self.source = source
        self.config = config or VisionConfig()
        self.state = MonitorState.idle
        self.session_id: Optional[str] = None
        self.started_at: Optional[datetime] = None
        self.latest: Optional[EngagementSample] = None
        self.recent: Deque[EngagementSample] = deque(maxlen=buffer_size)
        self.last_error: Optional[str] = None
        self._engine: Optional[EngagementEngine] = None
        self._task: Optional[asyncio.Task] = None
        self._samples = 0
        self._t_start: Optional[float] = None
        self.source.apply_config(self.config)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self, session_id: Optional[str] = None) -> None:
        if self.running:
            if session_id == self.session_id:
                return  # idempotent
            await self.stop()
        try:
            await asyncio.to_thread(self.source.open)
        except Exception as exc:  # camera missing, permission denied, ...
            self.state = MonitorState.error
            self.last_error = f"source open failed: {exc}"
            log.exception("failed to open source")
            raise
        self.session_id = session_id
        self.started_at = datetime.now(timezone.utc)
        self.latest = None
        self.recent.clear()
        self.last_error = None
        self._samples = 0
        self._t_start = time.monotonic()
        self._engine = EngagementEngine(self.config, session_id)
        self.state = MonitorState.running
        self._task = asyncio.create_task(self._run(), name="vision-monitor")
        log.info("monitoring started (session=%s, source=%s)", session_id, self.source.name)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        await asyncio.to_thread(self.source.close)
        if self.state != MonitorState.error:
            self.state = MonitorState.idle
        log.info("monitoring stopped (session=%s, samples=%d)", self.session_id, self._samples)
        self.session_id = None

    def apply_config(self, config: VisionConfig) -> None:
        self.config = config
        self.source.apply_config(config)
        if self._engine is not None:
            self._engine.config = config

    async def calibrate(self, step: str, seconds: float) -> Calibration:
        if not self.running:
            raise RuntimeError("start monitoring before calibrating")
        return await asyncio.to_thread(self.source.calibrate, step, seconds)

    async def _run(self) -> None:
        assert self._engine is not None
        try:
            while True:
                period = 1.0 / self.config.sample_hz
                t0 = time.monotonic()
                signal = await asyncio.to_thread(self.source.read)
                sample = self._engine.update(signal, time.monotonic())
                self.latest = sample
                self.recent.append(sample)
                self._samples += 1
                await asyncio.sleep(max(0.0, period - (time.monotonic() - t0)))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.state = MonitorState.error
            self.last_error = f"monitor loop failed: {exc}"
            log.exception("monitor loop crashed")

    def status(self) -> VisionStatus:
        hz = None
        if self.running and self._t_start is not None and self._samples > 1:
            hz = round(self._samples / (time.monotonic() - self._t_start), 2)
        return VisionStatus(
            source=self.source.name,
            source_ready=self.source.ready,
            source_detail=self.source.detail,
            monitor=self.state,
            session_id=self.session_id,
            started_at=self.started_at,
            samples_emitted=self._samples,
            effective_hz=hz,
            last_error=self.last_error,
            calibration=self.source.calibration,
            calibrated=self.source.calibrated,
            source_stats=self.source.stats(),
        )
