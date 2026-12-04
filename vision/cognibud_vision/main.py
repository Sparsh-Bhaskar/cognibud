"""Entry point: ``python -m cognibud_vision.main`` or ``uvicorn cognibud_vision.main:app``."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI

from cognibud_vision import __version__
from cognibud_vision.api.routes import public, router
from cognibud_vision.config import VisionSettings
from cognibud_vision.monitor import Monitor
from cognibud_vision.sources import MockSource
from cognibud_vision.sources.base import SignalSource

log = logging.getLogger("cognibud_vision")


def build_source(settings: VisionSettings) -> SignalSource:
    if settings.source == "mock":
        return MockSource(seed=settings.mock_seed)
    if settings.source == "camera":
        from cognibud_vision.sources.camera import CameraSource

        return CameraSource(
            device=settings.camera_device,
            width=settings.camera_width,
            height=settings.camera_height,
            fourcc=settings.camera_fourcc,
            fps=settings.camera_fps,
            detect_width=settings.detect_width,
            models_dir=settings.models_dir,
            state_dir=settings.state_dir,
            face_score_threshold=settings.face_score_threshold,
        )
    raise ValueError(f"unknown source {settings.source!r}")


def create_app(settings: Optional[VisionSettings] = None, source: Optional[SignalSource] = None) -> FastAPI:
    settings = settings or VisionSettings()
    monitor = Monitor(source or build_source(settings))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not settings.api_token:
            log.warning("COGNIBUD_VISION_API_TOKEN is not set: API is unauthenticated (fine for local dev only)")
        yield
        if monitor.running:
            await monitor.stop()

    app = FastAPI(title="Cognibud Vision", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.monitor = monitor
    app.include_router(public)
    app.include_router(router)
    return app


def run() -> None:
    import uvicorn

    settings = VisionSettings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level=settings.log_level.lower())


if __name__ == "__main__":
    run()
