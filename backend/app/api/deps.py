from __future__ import annotations

from typing import Optional

from fastapi import Request

from app.config import Settings
from app.services.vision_client import VisionClient


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_vision(request: Request) -> Optional[VisionClient]:
    return request.app.state.vision
