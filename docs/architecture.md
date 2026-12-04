# Architecture

## Overview

```
┌──────────── Laptop (Ubuntu 24.04) ─────────────┐            ┌──── Jetson Nano (L4T R32.7.5) ────┐
│                                                 │            │                                    │
│  Browser ──/api──▶ Vite dev proxy ──▶ Backend   │   HTTP     │  Vision service (FastAPI :8100)    │
│                                     (FastAPI    │ ─────────▶ │   camera → landmarks → indicators  │
│                                      :8000)     │  /v1/...   │   → engagement score → state       │
│                                        │        │ X-Cognibud │                                    │
│          SQLite · Chroma · LLM · STT/TTS        │   -Token   │  No frames stored. Metrics only.   │
└─────────────────────────────────────────────────┘            └────────────────────────────────────┘
```

**Rules:**

1. **The browser only talks to the laptop backend.** It never talks to the Jetson. This keeps CORS simple, keeps the Jetson address in one place, and means a camera failure can't break the UI.
2. **The Jetson is optional at runtime.** The backend polls it in the background and caches the result. If the Jetson is down, `/api/status` reports `vision: offline`, and every other feature keeps working. (Tested.)
3. **The vision service computes; the backend decides.** The Jetson produces the score and attention state. The backend decides whether to *alert*, because only it knows about sessions, Pomodoro breaks and cooldowns (Phase 3).
4. **The contract is shared code.** `contracts/` contains the Pydantic models both sides import. The frontend mirrors them in `frontend/src/api/types.ts`.
5. **Everything is configured through env vars.** Nothing hardcodes IP addresses, paths or credentials. All storage paths can be overridden, so models can live on another drive.

## Device split

| Jetson Nano | Laptop |
|---|---|
| Camera capture | Backend API, session/Pomodoro logic, alert policy |
| Face detection + landmarks | React dashboard |
| EAR, blink, eye openness | Document extraction, chunking, embeddings |
| Head pose / approximate gaze | ChromaDB (embedded), SQLite |
| Engagement score, smoothing, state | Local LLM, quiz generation and grading |
| Small REST API | Speech-to-text, text-to-speech (audio I/O in the browser) |

## Engagement model (v3, configurable)

v1 (a weighted sum 0.4·presence + 0.3·eyes + 0.3·gaze) was replaced after the first live test (2026-12-01). With a face visible, it could never drop below ~0.65, so a student looking away for long periods stayed "focused" 80–100% of the time.

**Activity** (what the student appears to be doing), highest priority first:

| Activity | Rule | Counts as |
|---|---|---|
| `phone` | NanoDet sees a phone (score ≥ 0.3, checked ~1×/s) | not engaged |
| `absent` | no face | not engaged |
| `eyes_closed` | personal eye model's open-probability < 0.35 for ≥ 2 s (blinks are shorter) | not engaged |
| `looking_away` | head-on-screen score < 0.5 | partly, by how far away |
| `notes` | head in the calibrated reading/writing pose (down, facing forward) | **engaged** |
| `screen` | otherwise | engaged |

**Score:** `raw = presence_ratio × attention`, where attention is 0 for phone, absent or eyes closed, 1 for notes, and the head-on-screen score otherwise, each multiplied by `0.7 + 0.3 × eye_openness`. It's then smoothed (EMA, α = 0.2 at 5 Hz).

**State:**

| State | Rule |
|---|---|
| `away` | no face for ≥ 5 s, and no phone in view |
| `distracted` | phone in view for ≥ 5 s, or looking away for ≥ **25 s** (`distracted_after_seconds`) |
| `focused` / `decreasing` / `low` | smoothed score ≥ 0.7 / ≥ 0.5 / below |

Short glances only lower the score. Sustained turning away becomes `low` within seconds and `distracted` at 25 s.

**Head direction (v3)** comes from the face detector's 5 keypoints (YuNet): where the nose sits between the eyes (yaw) and between the eye and mouth lines (pitch). In the labelled test, the earlier LBF + solvePnP estimate stayed near 0° during full head turns (median −3°/+9°), because LBF keeps a frontal shape.

**Eye openness (v3)** comes from a **personal eye open/closed model**: logistic regression on HOG features of two 32×32 eye patches, centred on the detector's eye keypoints. It's trained during calibration on *this user's* eyes: open at the screen, open while reading notes, and closed. That's what separates "eyes closed" from "looking down at notes". The model reports cross-validated accuracy, with a warning below 90%. It's only applied while the face is roughly frontal.

EAR (LBF) is still computed and reported, as the spec asks. It isn't used for decisions, because on this webcam it barely changed when the eyes closed: 0.316 closed vs 0.325 open. The v2 "dark ratio" and Haar-eye signals were removed: in the test they didn't separate open from closed eyes reliably.

**Phone (v3):** NanoDet alternates between the full frame and a zoomed crop around the face and hands. Threshold 0.3; at that level other phases had 0.5% false positives.

**Blinks** use hysteresis: shut below 0.3, reopened above 0.6, at most 0.5 s. This avoids the ~38/min over-count seen in the first test.

**Calibration** (`POST /v1/calibrate {step}`), done from the Attention page with voice and beep cues. Calibrations from older formats are rejected and must be redone (`version` field):
1. `screen`: 5 s looking at the screen. Required, and done first.
2. `closed`: 4 s with eyes closed.
3. `notes`: 6 s reading or writing.

Warnings are returned when a step looks unreliable (for example, open and closed eyes look the same).

**Known limitations** (camera-only):
- A phone outside the camera's view (e.g. in the lap) looks like reading notes.
- A phone lying on the desk in view may count as phone use. The phone's position relative to the face is recorded (`debug.phone_dx/dy`) to decide on a near-face rule after the guided test.
- "Gaze" is head orientation, not eye direction.

All thresholds are starting points to tune with the **guided test** (Attention page). It records labelled samples to `<storage>/recordings/test-*.jsonl`.

## Laptop ↔ Jetson link

The Jetson Nano is already reachable **over the USB cable** using L4T USB device mode (Jetson `192.168.55.1`, laptop `192.168.55.100`). That link is point-to-point and avoids Wi-Fi problems such as client isolation on campus networks, so it's the recommended primary link. Same-LAN Wi-Fi and Ethernet also work. Just set `COGNIBUD_VISION_URL`.

Data path: the backend currently polls `/v1/status` and `/v1/engagement/latest` at 1 Hz. If the dashboard needs more frequent updates, Phase 3 can move this to a WebSocket stream without changing the public `VisionClient` interface. `/v1/engagement/recent?after_seq=N` already lets the backend fetch samples it missed, so no history is lost.

## Storage layout (laptop)

| Data | Location | Env override |
|---|---|---|
| SQLite app DB (sessions, history) | system disk: `data/cognibud.db` | `COGNIBUD_DATA_DIR`, `COGNIBUD_DB_PATH` |
| Large-data root | Data partition: `/media/$USER/Data/cognibud` | `COGNIBUD_STORAGE_DIR` |
| ↳ Model files (GGUF, embeddings, STT/TTS) | `<root>/models` | `COGNIBUD_MODELS_DIR` |
| ↳ Uploaded documents | `<root>/uploads` | `COGNIBUD_UPLOADS_DIR` |
| ↳ Chroma vectors | `<root>/chroma` | `COGNIBUD_CHROMA_DIR` |

The large-data root counts as **available** only if it exists, contains the `.cognibud-storage` marker (created by `scripts/init-storage.sh`), and is writable. The app never creates the root itself, so an unmounted partition can't silently fill the system disk. Availability is checked again on every request (`app/storage.py`), so mounting the drive is picked up without a restart. Endpoints that need large storage depend on `require_large_storage` and return 503 when it's unavailable. `/api/status` reports both storage areas, and `/api/storage` gives the details.

## Privacy

- Frames never leave the vision source. Only derived numbers cross the network.
- Nothing about the camera is written to disk on the Jetson. Its in-memory buffer holds about 2 minutes of metrics.
- The sidebar always shows whether monitoring is on, including "(simulated)" for the mock source.
- The vision API requires a shared token (`X-Cognibud-Token`) whenever one is configured. `/v1/health` stays public so connectivity can be checked.
