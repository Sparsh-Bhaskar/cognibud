"""Phase 6: voice. Speech → text (faster-whisper) and text → speech (Piper), all on the laptop.

* Audio from the browser (webm/ogg/mp4/wav) is decoded **in memory** and never written to disk:
  no voice recordings are kept, the same rule as for camera footage.
* Both models are small (~145 MB + ~65 MB), load in well under a second, and are unloaded after
  ``idle_minutes`` without use, like the LLM.
* Work runs in a thread, one job at a time per model, so the event loop stays responsive and the
  (hot, throttling) CPU isn't asked to do two transcriptions at once.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from pydantic import BaseModel, Field

log = logging.getLogger("cognibud.voice")


class VoiceError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class Transcript(BaseModel):
    text: str
    audio_seconds: float
    seconds: float  # processing time


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


# --- audio decoding ---------------------------------------------------------------------------


def decode_audio(data: bytes, rate: int = 16000):
    """Any container/codec PyAV understands → mono float32 numpy array at ``rate`` Hz."""
    import av
    import numpy as np
    from av.audio.resampler import AudioResampler

    parts = []
    try:
        with av.open(io.BytesIO(data)) as container:
            if not container.streams.audio:
                raise VoiceError(400, "no audio track in the recording")
            rs = AudioResampler(format="flt", layout="mono", rate=rate)
            for frame in container.decode(audio=0):
                parts.extend(f.to_ndarray().reshape(-1) for f in rs.resample(frame))
            parts.extend(f.to_ndarray().reshape(-1) for f in rs.resample(None))
    except VoiceError:
        raise
    except Exception as e:  # av raises many different error types for broken input
        raise VoiceError(400, f"could not read the recording ({type(e).__name__})") from e
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)


# --- text cleanup for speaking ----------------------------------------------------------------

_SYMBOLS = {"×": " times ", "÷": " divided by ", "≈": " approximately ", "≤": " less than or equal to ",
            "≥": " greater than or equal to ", "→": " to ", "±": " plus or minus ", "√": " square root of ",
            "σ": " sigma ", "Δ": " delta ", "π": " pi ", "μ": " mu "}


def speakable(text: str) -> str:
    """Strip Markdown/citations so Piper doesn't read out symbols like "asterisk" or "[2]"."""
    t = re.sub(r"```.*?```", " ", text, flags=re.S)
    t = re.sub(r"\[(\d+(?:\s*,\s*\d+)*)\]", "", t)  # citation chips [1] [1, 2]
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)  # [link](url) → link
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)  # headings
    t = re.sub(r"^\s*(?:[-*+•]|\d+[.)])\s+", "", t, flags=re.M)  # list markers
    t = re.sub(r"\\\(|\\\)|\\\[|\\\]|\$", "", t)  # LaTeX delimiters
    t = re.sub(r"\\(?:frac|cdot|times|sqrt|left|right|text|mathrm)\b", " ", t)
    t = t.replace("**", "").replace("__", "").replace("`", "").replace("*", "").replace("_", " ")
    for s, w in _SYMBOLS.items():
        t = t.replace(s, w)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t).strip()
    # a line without final punctuation (e.g. a list item) should still end with a pause
    return "\n".join(line if re.search(r"[.!?:;]$", line) else line + "." for line in t.split("\n") if line.strip())


# --- service ----------------------------------------------------------------------------------


@dataclass
class _Slot:
    """One lazily loaded model with its own lock and idle timer."""

    name: str
    path: Path
    model: object = None
    last_used: float = 0.0
    load_seconds: Optional[float] = None
    error: Optional[str] = None

    def __post_init__(self) -> None:
        self.load_lock = threading.Lock()
        self.busy = asyncio.Semaphore(1)


class VoiceService:
    def __init__(
        self,
        stt_model: Path,
        tts_voice: Path,
        threads: int = 4,
        idle_minutes: float = 15.0,
        max_seconds: float = 120.0,
        beam_size: int = 5,
        vocabulary: Optional[Callable[[], List[str]]] = None,
    ) -> None:
        self.stt = _Slot("stt", stt_model)
        self.tts = _Slot("tts", tts_voice)
        self.threads, self.max_seconds, self.beam_size = threads, max_seconds, beam_size
        self.idle_seconds = idle_minutes * 60
        self.vocabulary = vocabulary  # e.g. file names, so course terms are recognised better
        self._watch: Optional[asyncio.Task] = None

    def start(self) -> None:
        self._watch = asyncio.create_task(self._idle_loop())

    async def close(self) -> None:
        if self._watch:
            self._watch.cancel()
        self.stt.model = self.tts.model = None

    async def _idle_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            for s in (self.stt, self.tts):
                if s.model is not None and not s.busy.locked() and time.monotonic() - s.last_used > self.idle_seconds:
                    log.info("unloading idle %s model", s.name)
                    s.model = None

    # --- loading ------------------------------------------------------------------------------
    def problem(self, slot: _Slot) -> Optional[str]:
        if slot.name == "stt" and not (slot.path / "model.bin").is_file():
            return f"speech-to-text model not found: {slot.path}"
        if slot.name == "tts" and not slot.path.is_file():
            return f"voice model not found: {slot.path}"
        return None

    def _load(self, slot: _Slot):
        with slot.load_lock:
            if slot.model is not None:
                return slot.model
            if (p := self.problem(slot)) is not None:
                raise VoiceError(503, p)
            t0 = time.monotonic()
            try:
                if slot.name == "stt":
                    from faster_whisper import WhisperModel

                    slot.model = WhisperModel(str(slot.path), device="cpu", compute_type="int8", cpu_threads=self.threads)
                else:
                    from piper_tts import PiperVoice

                    slot.model = PiperVoice.load(slot.path)
            except Exception as e:
                slot.error = f"{type(e).__name__}: {e}"
                raise VoiceError(503, f"could not load the {slot.name} model: {slot.error}") from e
            slot.load_seconds = round(time.monotonic() - t0, 2)
            slot.error = None
            log.info("%s model loaded in %.2fs", slot.name, slot.load_seconds)
            return slot.model

    async def warmup(self) -> dict:
        for s in (self.stt, self.tts):
            s.last_used = time.monotonic()
            await asyncio.to_thread(self._load, s)
        return self.status()

    # --- speech → text ------------------------------------------------------------------------
    def _transcribe(self, data: bytes) -> Transcript:
        t0 = time.monotonic()
        audio = decode_audio(data)
        secs = len(audio) / 16000
        if secs > self.max_seconds:
            raise VoiceError(413, f"recording is too long ({secs:.0f} s, max {self.max_seconds:.0f} s)")
        if secs < 0.3:
            return Transcript(text="", audio_seconds=round(secs, 2), seconds=round(time.monotonic() - t0, 2))
        model = self._load(self.stt)
        words = [w for w in (self.vocabulary() if self.vocabulary else []) if w][:20]
        prompt = ("Study questions about: " + ", ".join(words) + ".") if words else None
        segments, _ = model.transcribe(
            audio, language="en", beam_size=self.beam_size, vad_filter=True,
            condition_on_previous_text=False, initial_prompt=prompt,
        )
        text = " ".join(s.text.strip() for s in segments).strip()
        return Transcript(text=text, audio_seconds=round(secs, 2), seconds=round(time.monotonic() - t0, 2))

    async def transcribe(self, data: bytes) -> Transcript:
        if not data:
            raise VoiceError(400, "empty recording")
        async with self.stt.busy:
            self.stt.last_used = time.monotonic()
            try:
                return await asyncio.to_thread(self._transcribe, data)
            finally:
                self.stt.last_used = time.monotonic()

    # --- text → speech ------------------------------------------------------------------------
    def _speak(self, text: str, speed: float) -> bytes:
        from piper_tts import SynthesisConfig

        voice = self._load(self.tts)
        clean = speakable(text)
        if not clean:
            raise VoiceError(400, "nothing to say")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(voice.config.sample_rate)
            for chunk in voice.synthesize(clean, SynthesisConfig(length_scale=1.0 / speed)):
                w.writeframes(chunk.audio_int16_bytes)
        return buf.getvalue()

    async def speak(self, text: str, speed: float = 1.0) -> bytes:
        async with self.tts.busy:
            self.tts.last_used = time.monotonic()
            try:
                return await asyncio.to_thread(self._speak, text, speed)
            finally:
                self.tts.last_used = time.monotonic()

    # --- status -------------------------------------------------------------------------------
    def status(self) -> dict:
        def one(s: _Slot) -> dict:
            return {"model": s.path.name, "loaded": s.model is not None, "problem": self.problem(s),
                    "error": s.error, "load_seconds": s.load_seconds}

        return {"stt": one(self.stt), "tts": one(self.tts), "max_seconds": self.max_seconds,
                "idle_unload_minutes": self.idle_seconds / 60}
