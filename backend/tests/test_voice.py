"""Phase 6: voice. Pure helpers always run; the round trip uses the real (small, fast) models when present."""

import io
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.voice import decode_audio, speakable, VoiceError

REAL_MODELS = Settings(_env_file=Path(__file__).resolve().parents[1] / ".env").paths.models  # backend/.env (Data partition); skip if absent
HAVE_MODELS = (REAL_MODELS / "stt/faster-whisper-base.en/model.bin").is_file() and (REAL_MODELS / "tts/en_US-lessac-medium.onnx").is_file()
needs_models = pytest.mark.skipif(not HAVE_MODELS, reason="voice models not installed")


def wav_bytes(samples: np.ndarray, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((samples * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def to_webm(wav: bytes) -> bytes:
    """Re-encode as webm/opus, which is what Chrome's MediaRecorder sends."""
    import av

    out_buf = io.BytesIO()
    with av.open(io.BytesIO(wav)) as src, av.open(out_buf, "w", format="webm") as out:
        st = out.add_stream("libopus", rate=48000)
        st.layout = "mono"
        from av.audio.resampler import AudioResampler

        rs = AudioResampler(format="s16", layout="mono", rate=48000)
        for frame in src.decode(audio=0):
            for f in rs.resample(frame):
                for p in st.encode(f):
                    out.mux(p)
        for p in st.encode(None):
            out.mux(p)
    return out_buf.getvalue()


def test_speakable_strips_markdown_and_citations():
    s = speakable("## Binomial model\n\n- The price moves **up or down** [1].\n- No arbitrage [2, 3]\n\nσ × √t is `volatility`.")
    assert "[" not in s and "*" not in s and "#" not in s and "`" not in s
    assert "Binomial model." in s and "No arbitrage." in s
    assert "sigma" in s and "times" in s and "square root of" in s


def test_decode_audio_reads_wav_and_rejects_junk():
    a = decode_audio(wav_bytes(np.zeros(8000, dtype=np.float32), rate=8000))
    assert a.dtype == np.float32 and abs(len(a) - 16000) < 400  # resampled 8 kHz → 16 kHz
    with pytest.raises(VoiceError) as e:
        decode_audio(b"this is not audio")
    assert e.value.status == 400


@pytest.fixture
def client(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, vision_mode="disabled", models_dir=REAL_MODELS, voice_max_seconds=20)
    with TestClient(create_app(s)) as c:
        yield c


def test_missing_models_report_offline(tmp_path):
    with TestClient(create_app(Settings(_env_file=None, data_dir=tmp_path, vision_mode="disabled"))) as c:
        st = c.get("/api/voice").json()
        assert st["stt"]["problem"] and st["tts"]["problem"] and not st["stt"]["loaded"]
        assert c.post("/api/voice/speak", json={"text": "hello"}).status_code == 503
        r = c.post("/api/voice/transcribe", files={"audio": ("a.wav", wav_bytes(np.zeros(16000, dtype=np.float32)), "audio/wav")})
        assert r.status_code == 503


@needs_models
def test_round_trip_speak_then_transcribe(client):
    sentence = "What are the assumptions of the binomial option pricing model?"
    r = client.post("/api/voice/speak", json={"text": sentence + " [1]"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    with wave.open(io.BytesIO(r.content)) as w:
        assert w.getnframes() / w.getframerate() > 2  # real speech, not silence
    webm = to_webm(r.content)
    t = client.post("/api/voice/transcribe", files={"audio": ("q.webm", webm, "audio/webm")}).json()
    words = t["text"].lower()
    assert "binomial" in words and "option" in words and "assumption" in words, t
    assert t["seconds"] < 15
    assert client.get("/api/voice").json()["stt"]["loaded"] is True


@needs_models
def test_silence_too_long_and_empty(client):
    silent = client.post("/api/voice/transcribe", files={"audio": ("s.wav", wav_bytes(np.zeros(16000 * 2, dtype=np.float32)), "audio/wav")})
    assert silent.status_code == 200 and silent.json()["text"] == ""
    long = client.post("/api/voice/transcribe", files={"audio": ("l.wav", wav_bytes(np.zeros(16000 * 25, dtype=np.float32)), "audio/wav")})
    assert long.status_code == 413
    assert client.post("/api/voice/transcribe", files={"audio": ("e.wav", b"", "audio/wav")}).status_code == 400
    assert client.post("/api/voice/speak", json={"text": "[1] **"}).status_code == 400
    assert client.post("/api/voice/speak", json={"text": ""}).status_code == 422
