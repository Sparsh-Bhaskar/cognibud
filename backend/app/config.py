from __future__ import annotations

from functools import cached_property
from pathlib import Path
from typing import List, Literal, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Backend settings, from env vars prefixed ``COGNIBUD_`` or ``backend/.env``.

    Two storage roots:

    * ``data_dir`` — small, always-available local data (the app's SQLite DB).
      Lives on the system disk so sessions/Pomodoro work even when the large
      drive is missing.
    * ``storage_dir`` — large data (models, uploaded documents, ChromaDB),
      e.g. on the NTFS "Data" partition. Optional; falls back to ``data_dir``.
      It is only used when it contains the ``.cognibud-storage`` marker (create
      it with ``scripts/init-storage.sh``), so an unmounted partition is
      reported as unavailable instead of silently filling the system disk.
    """

    model_config = SettingsConfigDict(env_prefix="COGNIBUD_", env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    cors_origins: List[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # --- local storage (system disk) ------------------------------------------
    data_dir: Path = REPO_ROOT / "data"
    db_path: Optional[Path] = None  # default: <data_dir>/cognibud.db

    # --- large-data storage (e.g. Data partition) -------------------------------
    storage_dir: Optional[Path] = None  # default: <data_dir>
    uploads_dir: Optional[Path] = None  # default: <storage_dir>/uploads
    chroma_dir: Optional[Path] = None  # default: <storage_dir>/chroma
    models_dir: Optional[Path] = None  # default: <storage_dir>/models
    low_disk_warning_gb: float = 5.0

    # --- vision service (Jetson, or the mock service during development) ------
    vision_mode: Literal["remote", "disabled"] = "remote"
    vision_url: str = "http://127.0.0.1:8100"
    vision_token: Optional[str] = None
    vision_poll_seconds: float = 1.0
    vision_timeout_seconds: float = 2.0
    vision_max_backoff_seconds: float = 10.0

    # --- dashboard ----------------------------------------------------------------
    # The built dashboard (``npm run build``). When it exists the backend serves it, so the
    # app runs as one server on one port (scripts/cognibud.sh). Dev mode uses Vite instead.
    dashboard_dir: Path = REPO_ROOT / "frontend" / "dist"

    # --- notifications ------------------------------------------------------------
    desktop_notifications: bool = True  # allow notify-send (also switchable in the app settings)

    # --- local LLM (llama.cpp) + RAG ------------------------------------------------
    # Folder holding llama-server; default: newest <storage_dir>/runtime/llama.cpp-*/
    llama_bin_dir: Optional[Path] = None
    # Model files: absolute, or relative to <models_dir>.
    llm_model: str = "llm/Qwen3.5-4B-Q4_K_M.gguf"
    embed_model: str = "embed/nomic-embed-text-v1.5.Q8_0.gguf"
    llm_threads: int = 4  # 4 is as fast as 6 here and makes less heat (CPU throttles when hot)
    llm_context: int = 6144  # enough for a question (~1.5k tokens) or a summary part (~3.5k + answer)
    llm_cache_ram_mb: int = 512
    llm_port: int = 8180
    embed_port: int = 8181
    llm_idle_unload_minutes: float = 15.0  # free the model's RAM when unused
    max_upload_mb: int = 100
    # Retrieval: how many passages the model reads per question, and their size.
    # On a slow/hot CPU, answer time is dominated by reading these, so keep them small.
    rag_top_k: int = 4
    rag_chunk_chars: int = 900
    rag_min_similarity: float = 0.5

    # --- voice (Phase 6): faster-whisper + Piper ----------------------------------------
    # Paths: absolute, or relative to <models_dir>.
    stt_model: str = "stt/faster-whisper-base.en"  # folder with model.bin (CTranslate2 format)
    tts_voice: str = "tts/en_US-lessac-medium.onnx"  # Piper voice (+ .onnx.json next to it)
    voice_threads: int = 4
    voice_max_seconds: float = 120.0  # longest recording accepted
    stt_beam_size: int = 5

    @cached_property
    def paths(self) -> "ResolvedPaths":
        def r(p: Path) -> Path:
            return p.expanduser().absolute()

        data = r(self.data_dir)
        storage = r(self.storage_dir) if self.storage_dir else data
        return ResolvedPaths(
            data=data,
            db=r(self.db_path or data / "cognibud.db"),
            storage=storage,
            storage_is_external=self.storage_dir is not None,
            uploads=r(self.uploads_dir or storage / "uploads"),
            chroma=r(self.chroma_dir or storage / "chroma"),
            models=r(self.models_dir or storage / "models"),
        )


class ResolvedPaths:
    def __init__(
        self,
        data: Path,
        db: Path,
        storage: Path,
        storage_is_external: bool,
        uploads: Path,
        chroma: Path,
        models: Path,
    ) -> None:
        self.data, self.db = data, db
        self.storage, self.storage_is_external = storage, storage_is_external
        self.uploads, self.chroma, self.models = uploads, chroma, models

    def ensure_local(self) -> None:
        """Create local dirs only. Large-storage dirs are handled by app.storage."""
        for p in (self.data, self.db.parent):
            p.mkdir(parents=True, exist_ok=True)

    @property
    def large(self) -> dict:
        return {"uploads": self.uploads, "chroma": self.chroma, "models": self.models}

    def as_dict(self) -> dict:
        return {
            "data": str(self.data),
            "db": str(self.db),
            "storage": str(self.storage),
            **{k: str(v) for k, v in self.large.items()},
        }
