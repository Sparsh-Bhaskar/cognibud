"""Study sessions, Pomodoro timer, engagement history, alerts, app settings and the live WebSocket."""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect

from app.models import AppSettings
from app.services.sessions import (AlertView, SessionDetail, SessionError, SessionService, SessionView, StartRequest,
                                   TodayStats)

router = APIRouter(prefix="/api", tags=["sessions"])


def get_sessions(request: Request) -> SessionService:
    return request.app.state.sessions


async def _run(coro):
    try:
        return await coro
    except SessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _sync(fn, *args):
    try:
        return fn(*args)
    except SessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/session/current", response_model=Optional[SessionView])
def current(svc: SessionService = Depends(get_sessions)) -> Optional[SessionView]:
    """The running session, or ``null``."""
    return svc.current()


@router.post("/session/start", response_model=SessionView)
async def start(body: StartRequest, svc: SessionService = Depends(get_sessions)) -> SessionView:
    """409 if a session is already running."""
    return await _run(svc.start_session(body))


@router.post("/session/pause", response_model=SessionView)
async def pause(svc: SessionService = Depends(get_sessions)) -> SessionView:
    return await _run(svc.pause())


@router.post("/session/resume", response_model=SessionView)
async def resume(svc: SessionService = Depends(get_sessions)) -> SessionView:
    return await _run(svc.resume())


@router.post("/session/skip", response_model=SessionView)
async def skip(svc: SessionService = Depends(get_sessions)) -> SessionView:
    """End the current focus phase or break early."""
    return await _run(svc.skip())


@router.post("/session/end", response_model=SessionView)
async def end(svc: SessionService = Depends(get_sessions)) -> SessionView:
    return await _run(svc.end_session())


@router.get("/session/history", response_model=List[SessionView])
def history(limit: int = Query(50, ge=1, le=500), svc: SessionService = Depends(get_sessions)) -> List[SessionView]:
    return svc.history(limit)


@router.get("/session/{session_id}", response_model=SessionDetail)
def detail(session_id: str, svc: SessionService = Depends(get_sessions)) -> SessionDetail:
    """Session summary + engagement history (5-s buckets) + its alerts."""
    return _sync(svc.detail, session_id)


@router.get("/engagement/history", response_model=SessionDetail)
def engagement_history(session_id: str, svc: SessionService = Depends(get_sessions)) -> SessionDetail:
    return _sync(svc.detail, session_id)


@router.get("/alerts", response_model=List[AlertView])
def alerts(limit: int = Query(50, ge=1, le=500), svc: SessionService = Depends(get_sessions)) -> List[AlertView]:
    return svc.alerts(limit)


@router.post("/alerts/{alert_id}/ack", response_model=AlertView)
def ack(alert_id: int, svc: SessionService = Depends(get_sessions)) -> AlertView:
    return _sync(svc.acknowledge, alert_id)


@router.get("/stats/today", response_model=TodayStats)
def today(svc: SessionService = Depends(get_sessions)) -> TodayStats:
    return svc.today()


@router.get("/settings", response_model=AppSettings)
def get_app_settings(svc: SessionService = Depends(get_sessions)) -> AppSettings:
    return svc.settings


@router.put("/settings", response_model=AppSettings)
def put_app_settings(body: AppSettings, svc: SessionService = Depends(get_sessions)) -> AppSettings:
    """Pomodoro durations apply to the next session; alert settings apply immediately."""
    return svc.update_settings(body)


@router.websocket("/ws")
async def live(ws: WebSocket) -> None:
    """Server → client events: ``{"type": "session" | "alert" | "phase", "data": ...}``.

    ``session`` is sent on connect and then every second while the backend runs.
    """
    svc: SessionService = ws.app.state.sessions
    await ws.accept()
    q = svc.hub.subscribe()
    try:
        cur = svc.current()
        await ws.send_json({"type": "session", "data": cur.model_dump(mode="json") if cur else None})
        while True:
            await ws.send_json(await q.get())
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        svc.hub.unsubscribe(q)
