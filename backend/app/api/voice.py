"""Phase 6 endpoints: speech → text and text → speech (all local)."""

from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import Response

from app.services.voice import SpeakRequest, Transcript, VoiceError, VoiceService

router = APIRouter(prefix="/api/voice", tags=["voice"])
MAX_UPLOAD = 15 * 1024 * 1024  # ~2 min of browser opus audio is well under 2 MB


def _svc(request: Request) -> VoiceService:
    return request.app.state.voice


@router.get("")
def voice_status(request: Request) -> dict:
    return _svc(request).status()


@router.post("/warmup")
async def warmup(request: Request) -> dict:
    try:
        return await _svc(request).warmup()
    except VoiceError as e:
        raise HTTPException(e.status, str(e))


@router.post("/transcribe", response_model=Transcript)
async def transcribe(request: Request, audio: UploadFile = File(...)) -> Transcript:
    data = await audio.read(MAX_UPLOAD + 1)  # kept in memory only; never saved
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "recording is too large")
    try:
        return await _svc(request).transcribe(data)
    except VoiceError as e:
        raise HTTPException(e.status, str(e))
    finally:
        del data


@router.post("/speak", responses={200: {"content": {"audio/wav": {}}}})
async def speak(request: Request, body: SpeakRequest) -> Response:
    try:
        wav = await _svc(request).speak(body.text, body.speed)
    except VoiceError as e:
        raise HTTPException(e.status, str(e))
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})
