"""Health/status models shared by the laptop backend (and reused by the frontend's TS types)."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str
    version: str
    time: datetime


class ModuleState(str, Enum):
    """Honest availability of a module.

    ``planned`` means "not implemented yet" — never report a planned module as ok.
    """

    ok = "ok"
    degraded = "degraded"
    offline = "offline"
    disabled = "disabled"
    planned = "planned"
    error = "error"


class ModuleStatus(BaseModel):
    name: str
    state: ModuleState
    detail: Optional[str] = None
    info: Dict[str, Any] = Field(default_factory=dict)


class SystemStatus(BaseModel):
    service: str
    version: str
    time: datetime
    modules: Dict[str, ModuleStatus]
