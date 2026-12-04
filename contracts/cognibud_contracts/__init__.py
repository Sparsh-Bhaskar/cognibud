"""Shared contracts for Cognibud services.

Anything that crosses the laptop <-> Jetson boundary is defined here so both
sides validate against the same models. Bump ``VISION_API_VERSION`` on any
breaking change to the vision API.
"""

from cognibud_contracts.system import HealthResponse, ModuleState, ModuleStatus, SystemStatus
from cognibud_contracts.vision import (
    VISION_API_VERSION,
    Activity,
    AttentionState,
    CalibrateRequest,
    Calibration,
    EngagementSample,
    EyeRefs,
    MonitorStartRequest,
    MonitorState,
    VisionConfig,
    VisionConfigUpdate,
    VisionHealth,
    VisionStatus,
)

__all__ = [
    "VISION_API_VERSION",
    "Activity",
    "EyeRefs",
    "AttentionState",
    "CalibrateRequest",
    "Calibration",
    "EngagementSample",
    "HealthResponse",
    "ModuleState",
    "ModuleStatus",
    "MonitorStartRequest",
    "MonitorState",
    "SystemStatus",
    "VisionConfig",
    "VisionConfigUpdate",
    "VisionHealth",
    "VisionStatus",
]
