# Roadmap and status

Status meanings: **Done** = implemented *and* tested · **Partial** · **Not started**.

| Phase | Scope | Status |
|---|---|---|
| 0. Hardware discovery | Laptop specs, storage, Jetson identification | **Partial**: laptop done. Storage decided (Data partition, configurable; graceful when unmounted). LLM runtime decided (llama.cpp). Jetson identified as a Nano (L4T 32.7.5). Data partition mounted + initialised at `/media/$USER/Data/cognibud` (704 GiB free). Nano surveyed: 4 GB RAM, JetPack 4.6.6, install target microSD `/mnt/jetson_data` (17 GB free), no internet so the install is offline. Camera chosen: Lenovo 300 FHD (not plugged in yet). LLM benchmark done 2026-12-03 (see Phase 4 notes): the laptop CPU overheats and throttles to ~0.9–1.1 GHz, which limits model choice |
| 1. Foundation | Monorepo, contracts, backend health/status, vision service + mock, frontend shell, dashboard connection status | **Done** |
| 2. Vision pipeline | Camera source, landmarks, EAR/blink, head pose/gaze, calibration, notes zone; deploy to the Nano | **Partial**: v2 engine deployed and running with autostart (activities, distracted state, phone detection, 3-step calibration, blink hysteresis). The first live test (2026-12-01) found the v1 scoring too lenient, and that's fixed. Not yet done: the **labelled guided test** to verify and tune v2 |
| 3. Sessions + live attention | Sessions, Pomodoro (server-side timing), engagement history in SQLite, alert policy + cooldown, notifications, WebSocket to the UI | **Partial**: implemented; 22 backend tests; browser walkthrough with the real Jetson (1-min Pomodoros: start → alert → break → skip → resume → pause → end → history chart → settings). Not yet done: a full-length real study session by the user, and visual confirmation of Ubuntu desktop notifications |
| 4. RAG Ask mode | Upload, extract, chunk, embed, Chroma, retrieval, local LLM, citations, "not in your material", summarize path | **Done** (user confirmed 2026-12-04 with their own PDF, UMC 743 Option Pricing: answerable question answered, off-topic question refused): implemented; 33 backend tests (11 for Phase 4, with fake models); real-model check 13/13 (9 answerable questions correct and cited, 4 off-topic questions correctly "not in your material"), ~23–28 s per answer, ~2 min per summary; browser walkthrough (upload incl. rejected type, streamed answer, citation → passage, not-in-material, file scope, summary, reload keeps history, delete) with no page errors. The 9B benchmark model was deleted (user OK, 2026-12-03) |
| 5. Quiz | Schema-constrained MCQ generation, validation, grading, results UI | **Done** (user confirmed 2026-12-04: two 5-question quizzes from their own PDF taken end to end): implemented; 7 quiz tests (40 backend tests in total); real model: a 5-question quiz from the sample notes had all 5 answers correct, first question after ~35 s, all 5 after 2 min 42 s; browser walkthrough (resume, feedback, A–D keys, results, history, answering while generating, stop, delete) with no page errors, after fixing 2 UI bugs it found. |
| 6. Voice | Browser push-to-talk → faster-whisper → Ask → Piper → playback | **Partial**: implemented; 5 voice tests (45 backend tests in total) incl. a real round trip (Piper speech → webm/opus → Whisper → exact words); browser walkthrough with a fake microphone (click-to-talk, hold-to-talk, spoken question transcribed exactly, answer read aloud, Listen replay, Stop speaking, silent recording → friendly message, timer/level meter) with no page errors. Speed: ~0.6 s to transcribe a 10 s question, ~0.3 s per spoken sentence. Not yet done: the user trying it with their real microphone and voice |
| 7. Stats + polish | Charts, history, settings UI wired to both services | Not started |
| 8. Hardening + demo | Benchmarks, Jetson autostart, backup network options, demo script | **Partial**: one-command run + auto-start on Jetson plug-in + installer for new computers + code on GitHub (2026-12-04). See Phase 8 notes. |

## Phase 1: what was verified

- `vision`: 11 tests: scoring maths, face gate, smoothing, away timing, mock source reaching every state, API lifecycle, token auth, config validation.
- `backend`: 9 tests (4 foundation + 5 storage: unmounted, no marker, read-only, ready, mounted while running), including **end-to-end with the real vision app in-process**: connection, start/stop monitoring, live samples, vision disabled, vision unreachable (backend stays healthy, returns 503 for commands), and wrong-token reporting.
- `frontend`: strict TypeScript build passes.
- Live run on the laptop: the full stack ran through the Vite proxy. Killing the vision service was detected in about 0.9 s, the backend stayed healthy, and it reconnected about 1 s after restart. Headless-Chrome screenshots of the dashboard were checked in both the online and offline states.

## Phase 2: what was verified

- 26 vision tests: EAR formula, eye openness, blink vs sustained closure, **head-pose angles and signs recovered from synthetically projected faces**, gaze score + notes zone, frame aggregation, calibration API, config validation.
- On the Nano: offline install (Python 3.12, OpenCV 5.1 with `face` module), camera at 30 fps, analysis at 15–20 fps, ~1.2 cores, ~190 MB RAM, 29 °C.
- End to end: browser → laptop backend → Nano over USB, with the token. Start/stop from the dashboard switches the camera and the privacy indicator. An empty room correctly gives "Away". One real calibration (41 face frames) was recorded and persisted.

### First live test (2026-12-01, unlabelled, 16 min)

- Detection was solid: face in 97% of frames at the desk, analysed at 15 fps.
- v1 scoring was **too lenient**. Head turns were "focused" 80% of the time, head-down/eyes-half-shut periods 100%. Blinks were over-counted (38/min).
- Replaying the recording through a gated formula fixed head turns (low 66% / decreasing 25%). That led to v2.

### v2 on the Nano (measured 2026-12-01)

15 fps analysis, phone detector 156–189 ms per run at 1 Hz, **~1.8 of 4 cores**, 219 MB RAM, 30 °C. The phone detector fired on a real phone in view (score 0.48–0.58).

### Labelled guided test #1 (2026-12-02, v2): failed for head turns, phone and eyes closed

| Step | Detected | Cause |
|---|---|---|
| screen / reading | focused ✓ | — |
| writing | focused 59% | small head movement when writing |
| turned left/right | focused 84–100% ✗ | LBF + solvePnP yaw stayed ~0° during full turns |
| phone | focused 100% ✗ | phone score ≤ 0.38, detected in only 12% of samples |
| eyes closed | focused 100% ✗ | EAR closed ≈ open (0.316 vs 0.325); the screen step wasn't redone, so no eye signal had a reference |
| away | low 54% / away 16% ✓ | — |

Also found: the recorder included the vision service's 2-minute backlog in the first phase. Fixed.

### v3 changes (deployed 2026-12-02)

- Head pose from YuNet keypoints.
- Personal eye-state model trained at calibration.
- Phone detection on a zoomed crop, threshold 0.3.
- Outdated calibrations rejected.

**Needs guided test #2:** redo all 3 calibration steps, then run the test.

### Labelled guided test #2 (2026-12-03, v3)
File: `recordings/test-20261203-155357.jsonl`. Calibration: all 3 steps, eye model 99.6% (cross-validated
on calibration frames; optimistic).
- Head turns: yaw now follows the head (±90° when turned) → looking_away 81%/53%. Failures: in profile
  the keypoints overlap, pose = None, which was scored as "screen"; 1-s glitches reset the 25-s timer
  so "distracted" never fired.
- Phone: false detections beside the head at eye level (dy ≈ −0.1, score 0.31–0.42) during screen
  phases (42%); real phone below the face (dy 0.2–0.75, score 0.40–0.52) but only every ~2 s.
- Reading/writing: notebook was to the lower left (yaw −11…−48°, pitch +7…+30° vs screen); the
  calibrated notes pose barely differed from the screen pose, so notes fell back to a narrow cone.
  Face lost for 1–3 s when bent over → "absent". Eyelids drooping while reading looked "closed".
- Eyes closed: per-frame eye model noisy (2-s mean 0.35–0.7 while closed vs ≥ 0.59 open at screen).

### v4 changes (deployed 2026-12-03) — replayed on test #2 with `scripts/replay-test.py`
- Profile view (no keypoint pose) = not facing the screen. Looking-away / phone timers ignore gaps < 3 s.
- Phone counts only below the face (dy ≥ 0.2) unless score ≥ 0.55; held 2.5 s after a detection.
- Notes = head ≥ 6° below the screen pose with up to ±50° yaw; face lost while on notes stays notes 8 s.
- Eyes: 2-s average openness < 0.55 for 1 s; when the head is tilted down, 10 s.
- Backend start/stop timeout 2 s → 20 s (camera open takes ~3 s after a Nano reboot; the 2-s timeout
  made the Attention page abort calibration).
- Replay result vs. test #2 (% samples in an expected state): screen 54→100, reading 51→100,
  writing 23→82, turned L/R 93/68→88/90 (now reaches distracted), phone 70→76 (distracted 57%),
  eyes_closed 15→47, screen_2/3/4 87/46/100→91/37/100, away 70→70. screen_3 suffers from the phone
  being picked up early and the distracted state carried over from the turn.
- Not yet confirmed by a fresh live test. Eyes closed remains the weakest signal.

### Labelled guided test #3 (2026-12-03, v4 live)
File: `recordings/test-20261203-160940.jsonl`. Passed 10 of 11 steps: screen 100, reading 100, writing 67,
turned L/R 90/94 (reaches distracted), screen_2/3/4 63/80/100, phone 87 (distracted 64%), away 75.
eyes_closed 37%: the first ~3 s the phone was still in hand (correctly "phone"); while eyes were shut
(~5 s) they were detected as closed; the last ~3 s the eye model read "open" (in both tests #2 and #3).
v4.1: notes also when clearly looking down (≥ 10°) with yaw up to ±80°; face found without head
direction right after notes stays notes. Replay: writing 54→84% (test #3), 82→86% (test #2), others unchanged.

### Phase 3 design decisions (2026-12-03)
- Timer is server-side in SQLite (wall-clock based): survives closed tabs and backend restarts.
- Camera runs only in focus phases that aren't paused; the timer works without the Jetson.
- Engagement stored as 5-s buckets (score, time per state, main activity) + per-session totals. No images.
- Alert policy (backend): one alert per poor-attention episode (low < 0.5 for 30 s, Jetson "distracted",
  or away ≥ 60 s), reminder after 180 s if it continues, ≥ 60 s between any alerts, nothing in breaks.
- Delivery: WebSocket toast + sound in the dashboard, plus Ubuntu `notify-send` (switchable).

## Known gaps / tech debt

- The frontend TS types are hand-mirrored from the Pydantic contracts. They could be generated from OpenAPI later.
- The backend polls the vision service at 1 Hz; the UI gets session state, alerts and phase changes over `/api/ws` (pushed messages aren't throttled in background tabs).
- Study sessions start/stop the camera automatically (focus phases only). The manual "Test the camera" button remains for calibration and testing when no session is running.
- Faces smaller than ~40 px at the 320 px detection scale (sitting >1.5 m away) are detected unreliably. Possible fix: region-of-interest tracking, to be tuned after the guided test.
- No frontend unit tests yet. Vitest will be added once there's logic beyond display.
- `git` is not installed, so the repo isn't under version control yet.

### Phase 4 notes (2026-12-03)

**Installed (all on the Data partition unless noted):** llama.cpp b12948 CPU build (59 MB, `runtime/`), nomic-embed-text v1.5 Q8_0 (146 MB), Qwen3.5-4B Q4_K_M (3.0 GB), Qwen3.5-9B Q4_K_M (5.7 GB, benchmark candidate, unused). Python packages (chromadb, pypdf, python-docx, python-pptx, python-multipart): +377 MB in `backend/.venv` on the system disk.

**Benchmark.** The CPU (i5-11400H) is thermally throttled: 87–89 °C at idle, ~0.9–1.1 GHz under load (normal 2.7–4.5 GHz). The user can't clean the vents, so we work around it.

| Model | Prompt reading | Writing |
|---|---|---|
| Qwen3.5-4B Q4_K_M | 20–44 tok/s | 6.3 tok/s |
| Qwen3.5-9B Q4_K_M | ~30 tok/s | 4.0 tok/s |

4 threads are as fast as 6 and produce less heat, so 4 is the default. **Chosen: 4B.**

**Workarounds for the slow CPU:**
- The model reads 4 passages of ≤900 characters per question (~250–500 prompt tokens), so answers take ~20–30 s.
- Answers stream word by word.
- The model loads when the user clicks into the question box (3–4 s) and unloads after 15 idle minutes.
- Thinking mode is off.

**Memory:** the llama-server defaults allow an 8 GB prompt cache and 32 checkpoints. They're capped (`--cache-ram 512`, `--ctx-checkpoints 4`, context 6144), so the answer model uses ~2.5 GB of working memory plus the 2.9 GB model file in the reclaimable page cache.

**"Not in your material":**
1. If no passage reaches cosine similarity 0.5, the answer is "not found" without calling the model.
2. Otherwise the model is told to reply with a sentinel when the passages don't answer the question; the sentinel is held back from the stream and turned into the same message.

Questions on close topics that the notes don't cover (meiosis, kinetic energy, photosynthesis) were correctly refused, even though retrieval similarity was 0.65–0.75.

**Summaries:** files up to ~10,000 characters are summarised in one pass. Longer files are summarised part by part, then the parts are combined (progress shown). Summaries are cached per file.

**Privacy:** both llama-servers listen on 127.0.0.1 only, Chroma telemetry is off, and no embedding model is ever downloaded by Chroma (vectors are always supplied).

**Re-run the real-model check:** `backend/.venv/bin/python scripts/rag-eval.py --url <isolated backend> [--summary]`.

### Phase 5 notes (2026-12-03)

- **One question per model call,** from one passage (≥250 characters), using llama.cpp `json_schema` (grammar-constrained), so the output always parses. Each question takes ~25–35 s on the throttled CPU and appears as soon as it's made, so the student can start after the first.
- **Passages** are spread round-robin over the chosen files. Passages not used in earlier quizzes come first.
- **Validation before a question is shown:**
  - 4 distinct options, no "all/none of the above", valid answer index.
  - The correct answer must be grounded in its passage: embedding similarity of question + answer to the passage ≥ 0.55.
  - It must not be a near-duplicate of an earlier question in the same quiz (≥ 0.92).
  - Rejected questions are retried with another passage, up to count × 2 + 4 attempts. If the material is too short the quiz ends as `partial` with a message.
- **Options are shuffled on the server** (the model nearly always puts the answer first). The answer, explanation and passage are only sent after the student answers.
- **Wording clean-up:** "According to the text, …" is stripped from questions.
- **Known limit (small model):** wrong options are sometimes weak (only one word differs), and sometimes arguably also true. That's why each answer shows the source passage.
- **Only one quiz is made at a time.** The model has one slot; a question asked on the Ask page while a quiz is being made waits for the current question to finish (≤ ~35 s).

### Phase 6 notes (2026-12-04)

- **Models** (Data partition, ~200 MB): `models/stt/faster-whisper-base.en` (CTranslate2 int8, 141 MB) and `models/tts/en_US-lessac-medium.onnx` (Piper, 61 MB). Python packages faster-whisper + piper-tts added ~260 MB to `backend/.venv`. User approved the download (~500 MB) on 2026-12-04.
- **Measured on the hot CPU**: 12 s of speech → text in ~1 s (0.6 s for a 10 s question); each spoken sentence is ready in ~0.3 s. Voice adds ~1–2 s on top of the ~25 s answer. The first question after the LLM was unloaded can be slower because the 3 GB model is read from the NTFS partition (CPU-heavy) at the same time.
- **Privacy**: recordings are decoded in memory (PyAV) and dropped; nothing is written to disk.
- **faster-whisper 1.2.1 + av 19** clash in faster-whisper's own decoder (`metadata_errors` argument), so the backend decodes audio itself and passes a numpy array.
- **Speaking while streaming**: the browser splits the streamed answer into sentences (first piece as soon as it ends, then ≥ 60 characters) and plays them in order, preparing the next while one plays. Markdown, `[n]` citations and LaTeX are stripped server-side (`speakable`).
- **UI**: mic button next to Ask (click to talk / click to send, or hold while talking). Voice questions are always answered aloud; a checkbox makes typed answers spoken too; every answer has 🔊 Listen. Starting a recording stops any speech, so the mic doesn't pick up the laptop speakers.
- File names of ready documents are given to Whisper as a hint (`initial_prompt`) so course words are recognised better.
- Possible upgrade if recognition is weak with the user's voice/accent: `small.en` (~480 MB, ~3× slower, still only a few seconds).

### Phase 8 notes (2026-12-04, started early at the user's request)
- **Code on GitHub** (public): github.com/Sparsh-Bhaskar/cognibud, one commit per file. Secrets (`backend/.env`), runtime data, models and the personal session notes are gitignored; personal paths in docs replaced by `$USER`.
- **One server for the demo:** the backend serves the built dashboard (`frontend/dist`) as a fallback for "not found" GETs, so every real route wins and `/api/...` keeps JSON 404s. `tests/test_dashboard.py` (2 tests; 47 backend tests pass).
- **`scripts/cognibud.sh`** start/stop/restart/status/logs: a systemd *user* service (no sudo), log in `data/logs/cognibud.log`, rebuilds the dashboard when its source is newer, mounts the Data partition via udisks if needed. Tested: refuses when port 8000 is taken; start in ~3 s; `stop` also stops llama-server (ports 8000/8180/8181 freed); all pages 200, all 10 modules ok.
- **Auto-start on Jetson plug-in (option A):** `cognibud-watch.service` polls the vision `/v1/health` every 3 s; on appear → start app, notification, open browser; on disappear → notification only. Enabled with `cognibud.sh autostart on`. Tested with the Jetson connected at enable time (up in ~1 s). **Not yet tested:** physical unplug/replug and a reboot.
- **Installer for another computer (option C):** `scripts/install.sh` installs uv + Node into `~/.local/opt`, writes `backend/.env` (storage, Jetson URL, token copied over SSH or pasted), installs packages, builds the dashboard, downloads models + llama.cpp with sizes shown and SHA-256 checked, sets up the services. Tested in an isolated copy with a separate HOME: tools downloaded and verified, small model files downloaded and byte-identical, big ones detected as present, the installed copy started with LLM/voice/quiz ok; a second run redid nothing (3 s). Not tested on a second physical computer.
- Not chosen: running the whole app on the Jetson (option B); the Nano's 4 GB can't host the AI model next to the camera pipeline.
