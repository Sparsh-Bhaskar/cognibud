"""Entry point: ``python -m app.main`` or ``uvicorn app.main:app --reload``."""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api import documents, quiz, sessions, system, vision, voice
from app.config import Settings
from app.db import init_db, make_engine
from app.services.live import DesktopNotifier, EventHub
from app.services.llm import LlamaServer, LocalLLM, ServerSpec, find_llama_server
from app.services.quiz import QuizService
from app.services.rag import RagService, VectorStore
from app.services.sessions import SessionService
from app.services.vision_client import VisionClient
from app.services.voice import VoiceService
from app.storage import check_large_storage, require_storage_path

log = logging.getLogger("cognibud")


def _model_path(settings: Settings, name: str):
    from pathlib import Path

    p = Path(name).expanduser()
    return p if p.is_absolute() else settings.paths.models / p


def mount_dashboard(app: FastAPI, dist: Path) -> bool:
    """Serve the built dashboard (``frontend/dist``) at ``/``: static files, and ``index.html`` for
    any other page path (``/study``, ``/quiz`` …) so the browser's own routing works on reload.

    It is a *fallback* for "not found" on GET, not a route, so every real route wins, including ones
    added later, and ``/api/…`` paths keep their JSON 404. Does nothing if the dashboard isn't built."""
    index = dist / "index.html"
    if not index.is_file():
        return False
    root = dist.resolve()

    @app.exception_handler(StarletteHTTPException)
    async def dashboard_fallback(request: Request, exc: StarletteHTTPException):
        path = request.url.path.lstrip("/")
        if exc.status_code != 404 or request.method not in ("GET", "HEAD") or path == "api" or path.startswith("api/"):
            return await http_exception_handler(request, exc)
        f = (root / path).resolve()
        if path and f.is_file() and f.is_relative_to(root):
            # build files have content hashes in their names, so they can be cached for long
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(f, headers={"Cache-Control": cache})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    log.info("serving the dashboard from %s", root)
    return True


def build_llm(settings: Settings) -> LocalLLM:
    binary = find_llama_server(settings.llama_bin_dir, settings.paths.storage)
    logs = settings.paths.data / "logs"
    threads = ["-t", str(settings.llm_threads)]
    chat = LlamaServer(binary, ServerSpec("chat", _model_path(settings, settings.llm_model), settings.llm_port, [
        *threads, "-c", str(settings.llm_context), "-np", "1", "--reasoning", "off", "--no-webui",
        # keep RAM bounded (defaults allow an 8 GB prompt cache + 32 checkpoints)
        "--cache-ram", str(settings.llm_cache_ram_mb), "--ctx-checkpoints", "4",
    ]), logs)
    embed = LlamaServer(binary, ServerSpec("embed", _model_path(settings, settings.embed_model), settings.embed_port, [
        *threads, "--embedding", "--pooling", "mean", "-c", "2048", "-b", "2048", "-ub", "2048", "--no-webui",
    ]), logs, start_timeout=60)
    return LocalLLM(chat, embed, settings.llm_idle_unload_minutes)


def build_rag(settings: Settings, engine, llm: LocalLLM) -> RagService:
    paths = settings.paths
    cache: dict = {}
    lock = threading.Lock()  # background indexing jobs may open the store concurrently

    def store() -> VectorStore:
        require_storage_path(paths)
        with lock:
            if "store" not in cache:
                try:
                    cache["store"] = VectorStore(paths.chroma)
                except Exception:
                    from chromadb.api.client import SharedSystemClient

                    SharedSystemClient.clear_system_cache()  # don't keep a half-initialised client around
                    raise
            return cache["store"]

    def uploads():
        require_storage_path(paths)
        return paths.uploads

    return RagService(
        engine, uploads, store, llm, llm, model_name=lambda: llm.chat.spec.model.stem,
        k=settings.rag_top_k, min_similarity=settings.rag_min_similarity, chunk_chars=settings.rag_chunk_chars,
    )


def build_voice(settings: Settings, rag: RagService) -> VoiceService:
    def vocabulary():
        # file names (minus extension) help Whisper with course-specific words
        try:
            return [d.filename.rsplit(".", 1)[0] for d in rag.list() if d.status == "ready"]
        except Exception:
            return []

    return VoiceService(
        _model_path(settings, settings.stt_model), _model_path(settings, settings.tts_voice),
        threads=settings.voice_threads, idle_minutes=settings.llm_idle_unload_minutes,
        max_seconds=settings.voice_max_seconds, beam_size=settings.stt_beam_size, vocabulary=vocabulary,
    )


def create_app(
    settings: Optional[Settings] = None, vision_transport: Optional[httpx.AsyncBaseTransport] = None
) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.paths.ensure_local()
        storage = check_large_storage(settings.paths)
        if storage.available:
            log.info("large-data storage OK at %s (%s GB free)", storage.root, storage.free_gb)
        else:
            log.warning("large-data storage unavailable: %s — documents/models features will be disabled", storage.reason)
        app.state.engine = make_engine(settings.paths.db)
        init_db(app.state.engine)
        app.state.vision = None
        if settings.vision_mode == "remote":
            client = VisionClient(
                settings.vision_url,
                token=settings.vision_token,
                poll_seconds=settings.vision_poll_seconds,
                timeout_seconds=settings.vision_timeout_seconds,
                max_backoff_seconds=settings.vision_max_backoff_seconds,
                transport=vision_transport,
            )
            client.start()
            app.state.vision = client
        notifier = DesktopNotifier() if settings.desktop_notifications else None
        app.state.sessions = SessionService(app.state.engine, app.state.vision, EventHub(), notifier)
        app.state.sessions.start()
        app.state.llm = build_llm(settings)
        app.state.llm.start()
        app.state.rag = build_rag(settings, app.state.engine, app.state.llm)
        app.state.rag.resume_pending()
        app.state.quiz = QuizService(app.state.engine, app.state.rag)
        app.state.quiz.recover()
        app.state.voice = build_voice(settings, app.state.rag)
        app.state.voice.start()
        log.info("backend ready; data dir %s; vision=%s", settings.paths.data, settings.vision_mode)
        yield
        await app.state.sessions.close()
        await app.state.quiz.close()
        await app.state.rag.close()
        await app.state.llm.close()
        await app.state.voice.close()
        rec = getattr(app.state, "test_recorder", None)
        if rec is not None and rec.running:
            await rec.stop()
        if app.state.vision is not None:
            await app.state.vision.close()
        app.state.engine.dispose()

    app = FastAPI(title="Cognibud", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(system.router)
    app.include_router(vision.router)
    app.include_router(sessions.router)
    app.include_router(documents.router)
    app.include_router(quiz.router)
    app.include_router(voice.router)
    mount_dashboard(app, settings.dashboard_dir)
    return app


app = create_app()


def run() -> None:
    import uvicorn

    settings = Settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(app, host=settings.host, port=settings.port, log_level=settings.log_level.lower())


if __name__ == "__main__":
    run()
