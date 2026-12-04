from __future__ import annotations

from typing import Optional

from cognibud_contracts import CalibrateRequest, Calibration, MonitorStartRequest, VisionStatus
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.services.test_recorder import TestRecorder, TestSummary
from app.storage import StorageCheck, require_large_storage

from app.api.deps import get_vision
from app.services.vision_client import VisionClient, VisionCommandRejected, VisionConnection, VisionUnavailable

router = APIRouter(prefix="/api/vision", tags=["vision"])


@router.get("", response_model=VisionConnection)
def vision_state(vision: Optional[VisionClient] = Depends(get_vision)) -> VisionConnection:
    """Cached connection state + latest engagement sample. Never blocks on the device."""
    if vision is None:
        return VisionConnection(mode="disabled", url=None, connected=False)
    return vision.snapshot()


def _require(vision: Optional[VisionClient]) -> VisionClient:
    if vision is None:
        raise HTTPException(status_code=503, detail="vision service is disabled")
    return vision


# Manual controls for development. In Phase 3 the session service starts/stops
# monitoring automatically with the study session.
@router.post("/monitor/start", response_model=VisionStatus)
async def monitor_start(
    body: MonitorStartRequest, vision: Optional[VisionClient] = Depends(get_vision)
) -> VisionStatus:
    try:
        return await _require(vision).start_monitoring(body.session_id)
    except VisionUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/monitor/stop", response_model=VisionStatus)
async def monitor_stop(vision: Optional[VisionClient] = Depends(get_vision)) -> VisionStatus:
    try:
        return await _require(vision).stop_monitoring()
    except VisionUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/calibrate", response_model=Calibration)
async def calibrate(body: CalibrateRequest, vision: Optional[VisionClient] = Depends(get_vision)) -> Calibration:
    """Blocks for ``seconds`` while the student holds the pose for ``body.step``."""
    try:
        return await _require(vision).calibrate(body.step, body.seconds)
    except VisionCommandRejected as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except VisionUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# --- guided attention test (records labelled samples for tuning) -------------------
class LabelRequest(BaseModel):
    label: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_\-]+$")


def _recorder(request: Request, vision: Optional[VisionClient], storage: StorageCheck) -> TestRecorder:
    rec = getattr(request.app.state, "test_recorder", None)
    if rec is None:
        rec = TestRecorder(_require(vision), request.app.state.settings.paths.storage / "recordings")
        request.app.state.test_recorder = rec
    return rec


@router.post("/test/start", response_model=TestSummary)
async def test_start(
    request: Request,
    vision: Optional[VisionClient] = Depends(get_vision),
    storage: StorageCheck = Depends(require_large_storage),
) -> TestSummary:
    return await _recorder(request, vision, storage).start()


@router.post("/test/label", response_model=TestSummary)
async def test_label(
    body: LabelRequest,
    request: Request,
    vision: Optional[VisionClient] = Depends(get_vision),
    storage: StorageCheck = Depends(require_large_storage),
) -> TestSummary:
    try:
        return _recorder(request, vision, storage).set_label(body.label)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/test/stop", response_model=TestSummary)
async def test_stop(
    request: Request,
    vision: Optional[VisionClient] = Depends(get_vision),
    storage: StorageCheck = Depends(require_large_storage),
) -> TestSummary:
    return await _recorder(request, vision, storage).stop()


@router.get("/test", response_model=TestSummary)
def test_state(request: Request) -> TestSummary:
    rec = getattr(request.app.state, "test_recorder", None)
    return rec.summary() if rec else TestSummary(file="", running=False)
