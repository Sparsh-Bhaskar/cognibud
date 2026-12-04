"""Phase 4 endpoints: study material, Ask mode (streamed), summaries, local model status."""

from __future__ import annotations

import json
import logging
from typing import AsyncIterator, List

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from app.services.llm import LLMUnavailable, LocalLLM
from app.services.rag import AskRequest, AskView, DocumentView, RagError, RagService
from app.storage import require_large_storage

log = logging.getLogger("cognibud.api.documents")
router = APIRouter(prefix="/api", tags=["documents"])


def get_rag(request: Request) -> RagService:
    return request.app.state.rag


def get_llm(request: Request) -> LocalLLM:
    return request.app.state.llm


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, RagError):
        return HTTPException(exc.status, str(exc))
    if isinstance(exc, LLMUnavailable):
        return HTTPException(503, f"Local model unavailable: {exc}")
    return HTTPException(500, str(exc))


def _sse(event: str, data) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


async def _stream(agen: AsyncIterator[dict]) -> StreamingResponse:
    """Run the first step before responding, so setup errors become normal HTTP errors."""
    try:
        first = await agen.__anext__()
    except StopAsyncIteration:
        first = None
    except (RagError, LLMUnavailable) as exc:
        raise _http(exc)

    async def body():
        if first is not None:
            yield _sse(first["event"], first["data"])
        try:
            async for ev in agen:
                yield _sse(ev["event"], ev["data"])
        except Exception as exc:  # mid-stream: report in-band
            log.exception("stream failed")
            msg = f"Local model unavailable: {exc}" if isinstance(exc, LLMUnavailable) else str(exc) or exc.__class__.__name__
            yield _sse("error", {"detail": msg})

    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --- documents ----------------------------------------------------------------------


@router.get("/documents", response_model=List[DocumentView])
def list_documents(rag: RagService = Depends(get_rag)) -> List[DocumentView]:
    return rag.list()


@router.post("/documents", response_model=DocumentView, status_code=201, dependencies=[Depends(require_large_storage)])
async def upload(request: Request, file: UploadFile = File(...), rag: RagService = Depends(get_rag)) -> DocumentView:
    limit = request.app.state.settings.max_upload_mb * 1024 * 1024
    data = bytearray()
    while chunk := await file.read(1024 * 1024):
        data += chunk
        if len(data) > limit:
            raise HTTPException(413, f"file is larger than {request.app.state.settings.max_upload_mb} MB")
    try:
        return await rag.upload(file.filename or "upload", bytes(data))
    except RagError as exc:
        raise _http(exc)


@router.delete("/documents/{doc_id}", status_code=204)
async def delete_document(doc_id: str, rag: RagService = Depends(get_rag)) -> None:
    try:
        await rag.delete(doc_id)
    except RagError as exc:
        raise _http(exc)


@router.get("/documents/{doc_id}/summary")
def get_summary(doc_id: str, rag: RagService = Depends(get_rag)) -> dict:
    try:
        d = rag.get(doc_id)
    except RagError as exc:
        raise _http(exc)
    return {"summary": d.summary, "model": d.summary_model, "created_at": d.summary_at.isoformat() if d.summary_at else None}


@router.post("/documents/{doc_id}/summary", dependencies=[Depends(require_large_storage)])
async def summarize(doc_id: str, refresh: bool = Query(False), rag: RagService = Depends(get_rag)) -> StreamingResponse:
    return await _stream(rag.summarize(doc_id, refresh=refresh))


# --- ask ----------------------------------------------------------------------------------


@router.post("/ask", dependencies=[Depends(require_large_storage)])
async def ask(body: AskRequest, rag: RagService = Depends(get_rag)) -> StreamingResponse:
    """Server-sent events: ``sources`` → ``token``… → ``done`` (the saved answer), or ``error``."""
    return await _stream(rag.ask(body))


@router.get("/ask/history", response_model=List[AskView])
def ask_history(limit: int = Query(50, ge=1, le=500), rag: RagService = Depends(get_rag)) -> List[AskView]:
    return rag.history(limit)


@router.delete("/ask/history")
def clear_ask_history(rag: RagService = Depends(get_rag)) -> dict:
    return {"deleted": rag.clear_history()}


# --- local model --------------------------------------------------------------------------


@router.get("/llm")
def llm_status(llm: LocalLLM = Depends(get_llm)) -> dict:
    return llm.status()


@router.post("/llm/warmup")
async def llm_warmup(llm: LocalLLM = Depends(get_llm)) -> dict:
    """Load the answer model now (e.g. when the Ask page opens), so the first question is faster."""
    try:
        await llm.chat.ensure()
    except LLMUnavailable as exc:
        raise _http(exc)
    return llm.status()
