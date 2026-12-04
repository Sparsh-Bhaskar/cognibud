from __future__ import annotations

import hmac
import time
from datetime import datetime, timezone
from typing import List, Optional

from cognibud_contracts import (
    CalibrateRequest,
    Calibration,
    EngagementSample,
    MonitorStartRequest,
    VisionConfig,
    VisionConfigUpdate,
    VisionHealth,
    VisionStatus,
)
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import ValidationError

from cognibud_vision import __version__
from cognibud_vision.monitor import Monitor

STARTED = time.monotonic()


def get_monitor(request: Request) -> Monitor:
    return request.app.state.monitor


def require_token(request: Request, x_cognibud_token: Optional[str] = Header(default=None)) -> None:
    expected = request.app.state.settings.api_token
    if expected and not (x_cognibud_token and hmac.compare_digest(x_cognibud_token, expected)):
        raise HTTPException(status_code=401, detail="missing or invalid X-Cognibud-Token")


public = APIRouter(prefix="/v1")
router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)])


@public.get("/health", response_model=VisionHealth)
def health(monitor: Monitor = Depends(get_monitor)) -> VisionHealth:
    return VisionHealth(
        version=__version__,
        time=datetime.now(timezone.utc),
        uptime_seconds=round(time.monotonic() - STARTED, 1),
        source=monitor.source.name,
    )


@router.get("/status", response_model=VisionStatus)
def status(monitor: Monitor = Depends(get_monitor)) -> VisionStatus:
    return monitor.status()


@router.get("/engagement/latest", response_model=EngagementSample, responses={204: {"description": "No sample yet"}})
def latest(monitor: Monitor = Depends(get_monitor)):
    if monitor.latest is None:
        return Response(status_code=204)
    return monitor.latest


@router.get("/engagement/recent", response_model=List[EngagementSample])
def recent(
    after_seq: int = Query(-1, description="Only return samples with seq greater than this"),
    limit: int = Query(100, ge=1, le=600),
    monitor: Monitor = Depends(get_monitor),
) -> List[EngagementSample]:
    items = [s for s in monitor.recent if s.seq > after_seq]
    return items[-limit:]


@router.post("/monitor/start", response_model=VisionStatus)
async def start(body: MonitorStartRequest, monitor: Monitor = Depends(get_monitor)) -> VisionStatus:
    try:
        await monitor.start(body.session_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"could not start monitoring: {exc}") from exc
    return monitor.status()


@router.post("/monitor/stop", response_model=VisionStatus)
async def stop(monitor: Monitor = Depends(get_monitor)) -> VisionStatus:
    await monitor.stop()
    return monitor.status()


@router.post("/calibrate", response_model=Calibration, responses={409: {"description": "Monitoring not running"}, 422: {"description": "Face not visible enough"}})
async def calibrate(body: CalibrateRequest, monitor: Monitor = Depends(get_monitor)) -> Calibration:
    """Blocks for ``seconds`` while the student holds the pose for ``step``:
    "screen" (look normally at the screen; do this first), "closed" (eyes shut),
    "notes" (read/write at the desk)."""
    if not monitor.running:
        raise HTTPException(status_code=409, detail="start monitoring before calibrating")
    try:
        return await monitor.calibrate(body.step, body.seconds)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/config", response_model=VisionConfig)
def get_config(monitor: Monitor = Depends(get_monitor)) -> VisionConfig:
    return monitor.config


@router.put("/config", response_model=VisionConfig)
def put_config(update: VisionConfigUpdate, monitor: Monitor = Depends(get_monitor)) -> VisionConfig:
    merged = monitor.config.model_dump()
    merged.update({k: v for k, v in update.model_dump(exclude_unset=True).items() if v is not None})
    try:
        new = VisionConfig.model_validate(merged)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_url=False, include_context=False, include_input=False)) from exc
    monitor.apply_config(new)
    return new
