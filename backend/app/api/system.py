from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from cognibud_contracts import HealthResponse, ModuleState, ModuleStatus, SystemStatus
from fastapi import APIRouter, Depends, Request

from app import __version__
from app.api.deps import get_settings, get_vision
from app.config import Settings
from app.db import check_db
from app.storage import check_large_storage, check_local_storage
from app.services.vision_client import VisionClient

router = APIRouter(prefix="/api", tags=["system"])

# Modules that exist in the plan but are not implemented yet. Reported as
# "planned" so the UI never shows them as working.
PLANNED: dict = {}


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness only: the process is up. Use /api/status for module details."""
    return HealthResponse(service="cognibud-backend", version=__version__, time=datetime.now(timezone.utc))


def _database_status(request: Request) -> ModuleStatus:
    try:
        check_db(request.app.state.engine)
        return ModuleStatus(name="Database", state=ModuleState.ok, detail="SQLite")
    except Exception as exc:
        return ModuleStatus(name="Database", state=ModuleState.error, detail=str(exc))


def _local_storage_status(settings: Settings) -> ModuleStatus:
    c = check_local_storage(settings)
    if not c.available:
        return ModuleStatus(name="Local storage", state=ModuleState.error, detail=c.reason)
    low = c.free_gb is not None and c.free_gb < settings.low_disk_warning_gb
    return ModuleStatus(
        name="Local storage",
        state=ModuleState.degraded if low else ModuleState.ok,
        detail=f"{c.free_gb} GB free on system disk" + (" (low)" if low else ""),
        info=c.model_dump(),
    )


def _large_storage_status(settings: Settings) -> ModuleStatus:
    c = check_large_storage(settings.paths)
    name = "Data storage"
    if not c.available:
        return ModuleStatus(name=name, state=ModuleState.offline, detail=c.reason, info=c.model_dump())
    low = c.free_gb is not None and c.free_gb < settings.low_disk_warning_gb
    where = "Data partition" if c.external else "local fallback (COGNIBUD_STORAGE_DIR not set)"
    return ModuleStatus(
        name=name,
        state=ModuleState.degraded if (low or not c.external) else ModuleState.ok,
        detail=f"{c.free_gb} GB free · {where}",
        info=c.model_dump(),
    )


@router.get("/storage")
def storage(settings: Settings = Depends(get_settings)) -> dict:
    """Where data lives and whether the large-data drive is usable right now."""
    return {
        "local": check_local_storage(settings).model_dump(),
        "large": check_large_storage(settings.paths).model_dump(),
    }


@router.get("/status", response_model=SystemStatus)
def status(
    request: Request,
    settings: Settings = Depends(get_settings),
    vision: Optional[VisionClient] = Depends(get_vision),
) -> SystemStatus:
    modules = {
        "backend": ModuleStatus(name="Backend API", state=ModuleState.ok, detail=f"v{__version__}"),
        "database": _database_status(request),
        "storage_local": _local_storage_status(settings),
        "storage_data": _large_storage_status(settings),
        "vision": vision.module_status()
        if vision
        else ModuleStatus(name="Vision service", state=ModuleState.disabled, detail="COGNIBUD_VISION_MODE=disabled"),
    }
    svc = getattr(request.app.state, "sessions", None)
    if svc is not None:
        cur = svc.current()
        modules["sessions"] = ModuleStatus(
            name="Sessions & Pomodoro", state=ModuleState.ok,
            detail=f"session running ({cur.phase.replace('_', ' ')})" if cur else "no session running",
            info={"desktop_notifications": bool(svc.notifier and svc.notifier.available),
                  "live_clients": svc.hub.subscribers},
        )
    llm = getattr(request.app.state, "llm", None)
    if llm is not None:
        st = llm.status()
        problem = st["chat"]["problem"] or st["embed"]["problem"]
        err = st["chat"]["error"] or st["embed"]["error"]
        modules["llm"] = ModuleStatus(
            name="Local LLM",
            state=ModuleState.offline if problem else ModuleState.degraded if err else ModuleState.ok,
            detail=problem or err or (f"{st['chat']['model']} · " + ("loaded" if st["chat"]["running"] else "loads on first question")),
            info=st,
        )
    rag = getattr(request.app.state, "rag", None)
    if rag is not None:
        docs = rag.list()
        ready = sum(d.status == "ready" for d in docs)
        modules["documents"] = ModuleStatus(
            name="Documents & RAG", state=ModuleState.ok,
            detail=f"{ready} file{'s' if ready != 1 else ''} ready" + (f", {len(docs) - ready} other" if len(docs) > ready else ""),
        )
    qz = getattr(request.app.state, "quiz", None)
    if qz is not None:
        recent = qz.list(50)
        making = any(z.status == "generating" for z in recent)
        modules["quiz"] = ModuleStatus(
            name="Quiz", state=ModuleState.ok,
            detail="making a quiz…" if making else f"{len(recent)} quiz{'zes' if len(recent) != 1 else ''} so far",
        )
    vc = getattr(request.app.state, "voice", None)
    if vc is not None:
        st = vc.status()
        problem = st["stt"]["problem"] or st["tts"]["problem"]
        err = st["stt"]["error"] or st["tts"]["error"]
        loaded = st["stt"]["loaded"] or st["tts"]["loaded"]
        modules["voice"] = ModuleStatus(
            name="Voice (STT/TTS)",
            state=ModuleState.offline if problem else ModuleState.degraded if err else ModuleState.ok,
            detail=problem or err or ("loaded" if loaded else "loads when you use the mic"),
            info=st,
        )
    for key, (name, detail) in PLANNED.items():
        modules[key] = ModuleStatus(name=name, state=ModuleState.planned, detail=detail)
    return SystemStatus(
        service="cognibud-backend", version=__version__, time=datetime.now(timezone.utc), modules=modules
    )
