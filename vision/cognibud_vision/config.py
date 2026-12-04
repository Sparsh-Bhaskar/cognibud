from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class VisionSettings(BaseSettings):
    """Process-level settings, read from env vars prefixed ``COGNIBUD_VISION_`` or ``vision/.env``.

    Engagement thresholds live in ``VisionConfig`` (contracts) and are tunable at runtime via the API.
    """

    model_config = SettingsConfigDict(env_prefix="COGNIBUD_VISION_", env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8100
    # Shared secret the laptop sends as X-Cognibud-Token. Empty = auth disabled (dev only).
    api_token: Optional[str] = None
    # Signal source: "mock" (synthetic, no camera) or "camera".
    source: Literal["mock", "camera"] = "mock"
    mock_seed: Optional[int] = None

    # --- camera source -------------------------------------------------------
    camera_device: str = "0"  # index ("0") or path ("/dev/video0")
    camera_width: int = 640
    camera_height: int = 480
    camera_fourcc: str = "MJPG"
    camera_fps: int = 30
    detect_width: int = 320  # face detection runs on a downscaled frame
    face_score_threshold: float = 0.7
    # Folder with face_detection_yunet_2023mar.onnx and lbfmodel.yaml
    models_dir: Path = Path("models")
    # Where per-user calibration is persisted (None = memory only)
    state_dir: Optional[Path] = None
    log_level: str = "INFO"
