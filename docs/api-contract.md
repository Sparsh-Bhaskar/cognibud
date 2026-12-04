# API contract

The source of truth is `contracts/cognibud_contracts/`. Each service also serves interactive docs at `/docs`.

## Vision service (Jetson) — `/v1`

Auth: when `COGNIBUD_VISION_API_TOKEN` is set, every endpoint except `/v1/health` needs the header `X-Cognibud-Token: <token>`.

| Method | Path | Body → Response | Notes |
|---|---|---|---|
| GET | `/v1/health` | → `VisionHealth` | Public. Version, uptime, source (`mock`/`camera`). |
| GET | `/v1/status` | → `VisionStatus` | Monitor state, session id, effective Hz, last error. |
| GET | `/v1/engagement/latest` | → `EngagementSample`, or **204** if there are no samples yet | |
| GET | `/v1/engagement/recent?after_seq=N&limit=100` | → `EngagementSample[]` | Lets the backend fill gaps after it falls behind. |
| POST | `/v1/monitor/start` | `{session_id?}` → `VisionStatus` | Idempotent for the same session. **503** if the source can't open (for example, no camera). |
| POST | `/v1/monitor/stop` | → `VisionStatus` | |
| POST | `/v1/calibrate` | `{step: screen\|closed\|notes, seconds: 2..15}` → `Calibration` | Blocks for `seconds`. `screen` must be done first. **409** if monitoring isn't running. **422** if the face was visible in <60% of frames or the step is invalid. Persisted on the device. Response includes `warnings`. |
| GET | `/v1/config` | → `VisionConfig` | Includes gaze tolerance, notes zone and eye thresholds. |
| PUT | `/v1/config` | `VisionConfigUpdate` (partial) → `VisionConfig` | **422** if the result is invalid (for example, low > focused threshold). |

### `EngagementSample`

```json
{
  "ts": "2026-11-30T17:20:53.459Z",   // Jetson clock, UTC
  "seq": 412,                           // resets when monitoring starts
  "session_id": "s-1",
  "face_present": true,
  "eye_openness": 0.91,                 // 0..1, null without face
  "gaze_on_screen": 0.84,               // 0..1, null without face
  "presence_ratio": 1.0,                // face ratio over last 10 s
  "blink_count": 37,
  "ear": 0.27,                          // camera source only, else null
  "head_yaw_deg": 3.5,                  // + = turned to image right
  "head_pitch_deg": 8.1,                // + = tilted down
  "score_raw": 0.92,
  "score_smoothed": 0.88,
  "state": "focused",                   // focused | decreasing | low | distracted | away | unknown
  "away_seconds": 0.0,
  "activity": "notes",                  // screen | notes | looking_away | phone | eyes_closed | absent | unknown
  "activity_seconds": 12.4,
  "phone_visible": false,               // null = detection off / no fresh result
  "eyes_closed_seconds": 0.0,
  "looking_away_seconds": 0.0,
  "debug": {"ear": 0.27, "dark": 0.21, "open_ear": 0.93, "phone_score": 0.02}   // tuning only
}
```

Breaking changes need a new API version (`/v2`) and an update to `VISION_API_VERSION`.

## Laptop backend — `/api`

Implemented (Phase 1):

| Method | Path | Notes |
|---|---|---|
| GET | `/api/health` | Liveness only. |
| GET | `/api/status` | `SystemStatus`: backend, database, storage, vision, plus planned modules marked `planned`. |
| GET | `/api/vision` | Cached connection state + latest sample. Never blocks on the Jetson. |
| POST | `/api/vision/monitor/start` | Development control. **503** if vision is disabled or offline. In Phase 3, sessions take this over. |
| POST | `/api/vision/monitor/stop` | Development control. |
| POST | `/api/vision/calibrate` | Proxies `/v1/calibrate` (`{step, seconds}`). Passes through the 409/422 messages. |
| POST | `/api/vision/test/start` · `/test/label {label}` · `/test/stop` | Guided test recording (labelled samples → `<storage>/recordings/test-*.jsonl`). `stop` returns a per-phase summary. **503** if large storage is unavailable. |
| GET | `/api/vision/test` | Current guided-test summary. |

`GET /api/vision` also returns `clock_offset_s` (device clock minus laptop clock).

### Sessions, alerts, settings (Phase 3)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/session/current` | Running session (`SessionView`) or `null`. |
| POST | `/api/session/start` | `{title?, camera?, focus_minutes?, short_break_minutes?, long_break_minutes?, long_break_every?}`. **409** if one is running. Starts the camera if wanted. |
| POST | `/api/session/pause` · `/resume` · `/skip` · `/end` | **404** without a running session. `skip` ends the current phase (a skipped focus phase isn't a completed Pomodoro). `resume` also starts a phase that is waiting. |
| GET | `/api/session/history?limit=` | Newest first. |
| GET | `/api/session/{id}` | `{session, buckets[5-s engagement], alerts}`. Alias: `/api/engagement/history?session_id=`. |
| GET | `/api/alerts?limit=` · POST `/api/alerts/{id}/ack` | Attention alerts. |
| GET | `/api/stats/today` | Study time, Pomodoros, avg engagement, time attentive/low/away, alerts (local day). |
| GET/PUT | `/api/settings` | `{pomodoro, alerts, camera_during_sessions, desktop_notifications}`. **422** on invalid values. |
| WS | `/api/ws` | Server → client `{"type": "session"\|"alert"\|"phase", "data"}`; `session` on connect and every second. |

### Study material, Ask, summaries, local model (Phase 4)

Endpoints marked * need large storage (**503** if the Data partition is unavailable). Streaming endpoints answer with server-sent events (`text/event-stream`). Setup errors (no files, bad input, model missing) come back as normal HTTP errors before the stream starts; errors in the middle arrive as `event: error`.

| Method | Path | Notes |
|---|---|---|
| GET | `/api/documents` | `DocumentView[]` newest first: `status` processing / ready / error, `progress`, `units` (pages/slides/sections), `chunks`, `has_summary`. |
| POST* | `/api/documents` | Multipart `file`. PDF, .docx, .pptx, .txt, .md. **415** other types, **409** same file already uploaded, **413** over `MAX_UPLOAD_MB`. Indexing runs in the background (poll the list). |
| DELETE | `/api/documents/{id}` | Removes the file, its vectors and its summary. |
| GET | `/api/documents/{id}/summary` | Cached summary or `null`. |
| POST* | `/api/documents/{id}/summary?refresh=` | SSE: `progress {done,total,label}` (long files, part by part) → `token`… → `done {summary, cached, model}`. |
| POST* | `/api/ask` | `{question, document_ids?}` (empty = all ready files). SSE: `sources [SourceView]` → `token`… → `done AskView`. **409** if no file is ready. If nothing relevant is found, or the model says the passages don't answer it, `done.not_in_material` is true and no citation is marked. |
| GET/DELETE | `/api/ask/history` | Saved questions and answers. |
| GET | `/api/llm` | `{chat, embed}`: model file, running, problem, load time. |
| POST | `/api/llm/warmup` | Load the answer model now (the Ask page does this when you click into the question box). |

### Quizzes (Phase 5)

| Method | Path | Notes |
|---|---|---|
| POST* | `/api/quiz` | `{document_ids?, count (1–20)}`. **201** with the quiz in `generating` status; questions are added one by one in the background (poll `GET /api/quiz/{id}`). **409** if no file is ready, or another quiz is still being made. |
| GET | `/api/quiz` | `QuizSummary[]` newest first: generated, answered, correct, finished. |
| GET | `/api/quiz/{id}` | `QuizView`. Until a question is answered, its `answer`, `explanation` and `source_text` are `null` (nothing to peek at). Status: generating / ready / partial (fewer questions than asked) / error / cancelled. |
| POST | `/api/quiz/{id}/check` | `{index, choice (0–3)}` → the graded `QuestionView`, with the correct option, the explanation and the source passage. **409** if already answered. |
| POST | `/api/quiz/{id}/stop` | Stop making more questions; keep the ones already made. |
| DELETE | `/api/quiz/{id}` | Also stops generation. |

### Voice (Phase 6)

All local (faster-whisper for speech → text, Piper for text → speech). Recordings are decoded in memory and never saved.

| Method | Path | Notes |
|---|---|---|
| GET | `/api/voice` | `{stt, tts}`: model, loaded, problem, error, load time; `max_seconds`, `idle_unload_minutes`. |
| POST | `/api/voice/warmup` | Load both voice models now (the Ask page does this when you press the mic). **503** if a model file is missing. |
| POST | `/api/voice/transcribe` | multipart `audio` (webm/ogg/mp4/wav, ≤ 15 MB) → `{text, audio_seconds, seconds}`. `text` is `""` when no speech was heard. **400** unreadable/empty, **413** longer than `max_seconds` (default 120 s). |
| POST | `/api/voice/speak` | `{text (1–4000 chars), speed (0.5–2, default 1)}` → `audio/wav`. Markdown, citation numbers and LaTeX are stripped before speaking. **400** if nothing speakable is left. |

The browser asks by voice like this: record → `transcribe` → the normal `POST /api/ask` stream → the answer is sent to `speak` sentence by sentence while it streams, so playback starts before the answer is finished.
