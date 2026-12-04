"""Client for the vision service (Jetson or mock).

Runs a background poll loop so the rest of the app always has a cached view of
the camera module and never blocks on it. If the vision service is down, the
loop backs off and keeps retrying; nothing else in the app is affected.

Polling at ~1 Hz is enough for the foundation. Phase 3 can switch the data
path to a WebSocket stream without changing this class's public surface.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Optional

import httpx
from cognibud_contracts import (
    VISION_API_VERSION,
    Calibration,
    EngagementSample,
    ModuleState,
    ModuleStatus,
    MonitorState,
    VisionHealth,
    VisionStatus,
)
from pydantic import BaseModel

log = logging.getLogger(__name__)


class VisionUnavailable(RuntimeError):
    pass


class VisionCommandRejected(RuntimeError):
    """The vision service understood the request but refused it (e.g. no face visible)."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class VisionConnection(BaseModel):
    mode: str
    url: Optional[str]
    connected: bool
    last_ok: Optional[datetime] = None
    last_error: Optional[str] = None
    latency_ms: Optional[float] = None
    health: Optional[VisionHealth] = None
    status: Optional[VisionStatus] = None
    latest: Optional[EngagementSample] = None
    clock_offset_s: Optional[float] = None  # vision device clock minus laptop clock


class VisionClient:
    def __init__(
        self,
        base_url: str,
        token: Optional[str] = None,
        poll_seconds: float = 1.0,
        timeout_seconds: float = 2.0,
        max_backoff_seconds: float = 10.0,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.poll_seconds = poll_seconds
        self.max_backoff = max_backoff_seconds
        headers = {"X-Cognibud-Token": token} if token else {}
        self._http = httpx.AsyncClient(
            base_url=f"{self.base_url}/{VISION_API_VERSION}",
            headers=headers,
            timeout=timeout_seconds,
            transport=transport,
        )
        self.connected = False
        self.last_ok: Optional[datetime] = None
        self.last_error: Optional[str] = None
        self.latency_ms: Optional[float] = None
        self.health: Optional[VisionHealth] = None
        self.status: Optional[VisionStatus] = None
        self.latest: Optional[EngagementSample] = None
        self.clock_offset_s: Optional[float] = None
        self._task: Optional[asyncio.Task] = None
        self._wake = asyncio.Event()

    # --- lifecycle -------------------------------------------------------------
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="vision-client")

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        await self._http.aclose()

    # --- polling ----------------------------------------------------------------
    async def poll_once(self) -> None:
        t0 = time.perf_counter()
        try:
            if not self.connected or self.health is None:
                sent = datetime.now(timezone.utc)
                r = await self._http.get("/health")
                r.raise_for_status()
                self.health = VisionHealth.model_validate(r.json())
                # The Nano has no internet/NTP, so its clock can drift badly. The
                # backend therefore timestamps stored data with its own clock and
                # only reports the offset.
                received = datetime.now(timezone.utc)
                midpoint = sent + (received - sent) / 2
                self.clock_offset_s = round((self.health.time - midpoint).total_seconds(), 1)
                if abs(self.clock_offset_s) > 60:
                    log.warning("vision device clock is off by %.0f s", self.clock_offset_s)
            r = await self._http.get("/status")
            r.raise_for_status()
            self.status = VisionStatus.model_validate(r.json())
            if self.status.monitor == MonitorState.running:
                r = await self._http.get("/engagement/latest")
                r.raise_for_status()
                self.latest = EngagementSample.model_validate(r.json()) if r.status_code == 200 else None
            else:
                self.latest = None
        except Exception as exc:
            if self.connected:
                log.warning("vision service lost: %s", _describe(exc))
            self.connected = False
            self.health = None
            self.latest = None
            self.last_error = _describe(exc)
            raise
        if not self.connected:
            log.info("vision service connected at %s", self.base_url)
        self.connected = True
        self.last_error = None
        self.last_ok = datetime.now(timezone.utc)
        self.latency_ms = round((time.perf_counter() - t0) * 1000, 1)

    async def _loop(self) -> None:
        backoff = self.poll_seconds
        while True:
            try:
                await self.poll_once()
                backoff = self.poll_seconds
            except asyncio.CancelledError:
                raise
            except Exception:
                backoff = min(self.max_backoff, max(self.poll_seconds, backoff * 2))
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass

    # --- commands -----------------------------------------------------------------
    async def _command(self, path: str, json: Optional[dict] = None, timeout: float = 20.0) -> VisionStatus:
        # Starting opens the camera and loads models on the Nano: ~3-5 s, longer just after boot.
        try:
            r = await self._http.post(path, json=json or {}, timeout=timeout)
        except httpx.HTTPError as exc:
            raise VisionUnavailable(_describe(exc)) from exc
        if r.status_code >= 400:
            raise VisionUnavailable(f"vision service returned {r.status_code}: {r.text[:200]}")
        self.status = VisionStatus.model_validate(r.json())
        self._wake.set()  # refresh cached state promptly
        return self.status

    async def start_monitoring(self, session_id: Optional[str] = None) -> VisionStatus:
        return await self._command("/monitor/start", {"session_id": session_id})

    async def stop_monitoring(self) -> VisionStatus:
        return await self._command("/monitor/stop")

    async def recent(self, after_seq: int, limit: int = 600) -> list:
        r = await self._http.get("/engagement/recent", params={"after_seq": after_seq, "limit": limit})
        r.raise_for_status()
        return r.json()

    async def calibrate(self, step: str, seconds: float) -> Calibration:
        try:
            r = await self._http.post("/calibrate", json={"step": step, "seconds": seconds}, timeout=seconds + 10)
        except httpx.HTTPError as exc:
            raise VisionUnavailable(_describe(exc)) from exc
        if r.status_code in (409, 422):
            raise VisionCommandRejected(r.json().get("detail", r.text), r.status_code)
        if r.status_code >= 400:
            raise VisionUnavailable(f"vision service returned {r.status_code}: {r.text[:200]}")
        self._wake.set()
        return Calibration.model_validate(r.json())

    # --- views ------------------------------------------------------------------------
    def snapshot(self) -> VisionConnection:
        return VisionConnection(
            mode="remote",
            url=self.base_url,
            connected=self.connected,
            last_ok=self.last_ok,
            last_error=self.last_error,
            latency_ms=self.latency_ms,
            health=self.health,
            status=self.status if self.connected else None,
            latest=self.latest,
            clock_offset_s=self.clock_offset_s,
        )

    def module_status(self) -> ModuleStatus:
        if not self.connected:
            return ModuleStatus(
                name="Vision service",
                state=ModuleState.offline,
                detail=self.last_error or "not connected yet",
                info={"url": self.base_url},
            )
        s = self.status
        degraded = s is not None and (s.monitor == MonitorState.error or s.last_error)
        return ModuleStatus(
            name="Vision service",
            state=ModuleState.degraded if degraded else ModuleState.ok,
            detail=(s.last_error if degraded and s else None) or f"source={self.health.source if self.health else '?'}",
            info={
                "url": self.base_url,
                "latency_ms": self.latency_ms,
                "monitor": s.monitor.value if s else None,
                "source": self.health.source if self.health else None,
            },
        )


def _describe(exc: Exception) -> str:
    if isinstance(exc, httpx.ConnectError):
        return "connection refused / host unreachable"
    if isinstance(exc, httpx.TimeoutException):
        return "timed out"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return f"{type(exc).__name__}: {exc}"
