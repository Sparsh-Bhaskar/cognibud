# Cognibud: Complete Project Guide

*A local, privacy-first, attention-aware study companion.*
Last updated: 2026-12-04

Read this file in the terminal with: `less ~/projects/cognibud/docs/PROJECT-GUIDE.md`
(arrow keys to scroll, `/word` to search, `q` to quit).

---

## Contents

1. What Cognibud is
2. Running the demo (start, open, stop)
3. A demo script you can follow
4. The big picture: how the parts fit together
5. Hardware and where everything lives
6. Part by part: how each feature works
   - 6.1 Jetson vision service (attention detection)
   - 6.2 Laptop backend
   - 6.3 Study sessions, Pomodoro timer and alerts
   - 6.4 Study Assistant: Ask your notes (RAG)
   - 6.5 Summaries
   - 6.6 Quiz
   - 6.7 Voice (speak your question, hear the answer)
   - 6.8 The local AI model runtime
   - 6.9 The dashboard (each page)
7. Privacy and security
8. Configuration
9. Folder map
10. Testing
11. Measured performance
12. Troubleshooting
13. Known limitations
14. Project status and what's next
15. Glossary

---

## 1. What Cognibud is

Cognibud helps a student study better, **without sending anything to the internet**.

It has two halves:

- **A camera on a Jetson Nano** watches how attentive the student is: looking at the screen, reading notes, looking away, on the phone, eyes closed, or gone. It sends only **numbers** (a score and a state), never video.
- **A study app on the laptop** runs focus sessions (Pomodoro timer), raises gentle alerts when attention drops, and has an AI study assistant that works only with the student's own notes:
  - **Ask**: questions about uploaded PDFs, slides and documents, answered with sources.
  - **Summaries** of each file.
  - **Quizzes**: multiple-choice questions generated from the material.
  - **Voice**: ask out loud, hear the answer.
  - **Productivity history**: charts of past sessions.

**Key design choices**

| Choice | Why |
|---|---|
| Everything runs locally | Privacy. No cloud accounts, no costs, works offline. |
| Camera work on the Jetson, AI on the laptop | The Nano is good at small vision models. The laptop has the RAM for a language model. |
| Only numbers leave the camera | No video or images are stored or sent anywhere. |
| AI answers only from your files | It cites its sources and says "not in your material" instead of making things up. |
| Small, fast models | The laptop CPU overheats and slows down, so everything is tuned to be light. |

---

## 2. Running the demo

### Before you start (checklist)

1. **Jetson Nano** powered on and connected to the laptop with the **USB cable**. The webcam is plugged into the Nano.
   The vision service starts by itself when the Nano boots (about 1 minute).
2. **Data partition mounted.** Open the "Data" drive once in the Files app if it isn't mounted.
   (Models, uploads and the search index live there.)
3. Close heavy apps. The laptop runs hot, and the AI model needs about 3 GB of RAM.

### Start everything

**Easiest: plug in the Jetson.** Auto-start is on (`scripts/cognibud.sh autostart on`), so when the
Jetson finishes booting (about 1 minute) Cognibud starts by itself, a notification says
"Jetson connected", and the dashboard opens in your browser. Unplugging it shows "Jetson disconnected";
Study, Quiz and Voice keep working, and camera monitoring pauses.

**By hand** (or click **Cognibud** in the app menu, which does the same):

```
cd ~/projects/cognibud
scripts/cognibud.sh start
```

It runs in the background (closing the terminal doesn't stop it) and opens:

| What | Link |
|---|---|
| **Dashboard (the app)** | http://127.0.0.1:8000 |
| Study Assistant | http://127.0.0.1:8000/study |
| Quiz | http://127.0.0.1:8000/quiz |
| Attention (camera, calibration) | http://127.0.0.1:8000/attention |
| Productivity (history) | http://127.0.0.1:8000/productivity |
| Settings | http://127.0.0.1:8000/settings |
| Backend API explorer | http://127.0.0.1:8000/docs |

The backend serves the dashboard itself, so everything is one server on one port (fewer processes on a
hot CPU). If the dashboard's code changed, `start` rebuilds it first (about 30 s).

| Command | What it does |
|---|---|
| `scripts/cognibud.sh start` | start (if not running) and open the dashboard; `--no-browser` to skip opening it |
| `scripts/cognibud.sh stop` | stop it, including the AI model servers |
| `scripts/cognibud.sh restart` | stop + start |
| `scripts/cognibud.sh status` | is it running, is the Jetson reachable, is auto-start on |
| `scripts/cognibud.sh logs` | follow the log (`data/logs/cognibud.log`); `Ctrl+C` leaves the log view only |
| `scripts/cognibud.sh autostart on` / `off` | start automatically when the Jetson is plugged in |

**How auto-start works:** two small *user* services (no sudo) in `~/.config/systemd/user/`:
`cognibud.service` runs the app; `cognibud-watch.service` checks every 3 seconds whether the Jetson's
camera service answers, and starts the app when it appears. They start when you log in, so this survives
reboots. If the Data partition isn't mounted yet, the app mounts it the way the Files app would.

**For development** (live reload while editing code) use `bash scripts/dev.sh` instead: dashboard on
http://127.0.0.1:5173, `Ctrl+C` stops it. Stop the background app first (`scripts/cognibud.sh stop`),
since both use port 8000.

### Installing on another computer

On any Linux laptop (x86-64, ~16 GB RAM recommended, ~5 GB free disk), no sudo needed:

```
git clone https://github.com/Sparsh-Bhaskar/cognibud.git
cd cognibud
scripts/install.sh                          # or: scripts/install.sh --storage /media/$USER/Data/cognibud
```

It installs the tools (uv, Node.js) into `~/.local/opt`, the Python and JavaScript packages, builds the
dashboard, downloads the AI models (~3.4 GB, listed with sizes and confirmed before downloading, each
file checked against its checksum), asks for the Jetson's access token (it can copy it from the Jetson
over SSH; you type the Jetson password, which isn't saved), and sets up the app-menu icon and
auto-start. Running it again only does what's missing.

### Quick health check

The **Dashboard → System modules** card should show every module as **ok**:
backend, database, storage (system + Data), vision, sessions, local LLM, documents, quiz, voice.
From the terminal:

```
curl -s 127.0.0.1:8000/api/status | python3 -m json.tool | grep -E '"(name|state|detail)"'
```

### Is the Jetson OK?

```
ping -c 2 192.168.55.1                       # cable link
curl -s 127.0.0.1:8000/api/vision | head -c 300   # backend's view: "connected": true
```

If the Jetson isn't reachable: check the USB cable, wait a minute after power-on, then see section 12.

---

## 3. A demo script you can follow (about 10 minutes)

1. **Dashboard** (`/`): show the **Connections** card (Jetson connected over USB) and **System modules** (all green). Point out that everything runs on this laptop and the Nano.
2. **Attention** (`/attention`):
   - Click **Start monitoring**. Show the live state changing as you:
     - look at the screen → **Focused**
     - look down at a notebook → still **Focused** (activity "notes": reading or writing counts as studying)
     - turn your head away → the score drops, and after ~25 s it becomes **Distracted**
     - hold up a phone → **phone** activity, then **Distracted** after ~5 s
     - leave the chair → **Away** after ~5 s
   - Mention **calibration**: a 3-step, ~15-second personal setup (screen, eyes closed, notes) that teaches the system *your* face and eyes.
   - Mention **privacy**: the sidebar shows when the camera is on, and only numbers leave the Nano.
3. **Start a study session**: click **Start studying** on the Dashboard (or Productivity page). The Pomodoro timer starts, and the camera turns on automatically during focus time.
   For the demo, set short times in **Settings** first (e.g. 2-minute focus, 1-minute break).
   Look away for 30 s and an **alert** appears (toast, sound and a desktop notification).
4. **Study Assistant** (`/study`):
   - Show the uploaded PDF (e.g. the option pricing notes), or drag in a new PDF/Word/PowerPoint file.
   - Ask: *"What are the assumptions of the binomial model?"* The answer streams in with **[1] [2] source chips**. Click one to see the exact passage.
   - Ask something unrelated: *"What is photosynthesis?"* It says it's **not in your material**. That shows it doesn't invent answers.
   - Click **Summarise** on a file (takes ~2 min on this laptop, so start it early or show a cached one).
5. **Quiz** (`/quiz`): create a 5-question quiz. The first question appears in ~30 s, and you can answer while the rest are generated. Each answer shows right/wrong, an explanation and the source passage. Finish with the results screen.
6. **Productivity** (`/productivity`): today's focus time, session history, and the engagement chart for a session.
7. (Optional, still being tested) **Voice**: click the 🎤 next to Ask, speak, click again. The answer is read aloud.

**Tip:** the first AI answer after a while takes ~5 s longer while the model loads. Click into the question box early; that pre-loads it.

---

## 4. The big picture

```
┌──────────────────────── Laptop (Ubuntu, CPU only) ─────────────────────────┐        ┌──────── Jetson Nano ────────┐
│                                                                            │        │                             │
│  Browser (React dashboard, :8000)                                          │        │  Webcam                     │
│      │  /api/... (HTTP + WebSocket + streamed answers)                     │        │    │                        │
│      ▼                                                                     │  USB   │    ▼                        │
│  Backend (FastAPI, :8000) ──────── polls every second ─────────────────────┼───────▶│  Vision service (:8100)     │
│      │                                                                     │ cable  │   face → head pose → eyes   │
│      ├─ Sessions / Pomodoro / alerts ── SQLite (data/cognibud.db)          │        │   → phone check → score     │
│      ├─ Documents → text → chunks → embeddings → Chroma (search index)     │        │   → state (focused, ...)    │
│      ├─ Ask / Summary / Quiz ──▶ llama-server (Qwen3.5-4B, :8180)          │        │                             │
│      │                          llama-server (nomic embeddings, :8181)     │        │  Sends numbers only.        │
│      └─ Voice ──▶ faster-whisper (speech→text) + Piper (text→speech)       │        │  No video stored or sent.   │
└────────────────────────────────────────────────────────────────────────────┘        └─────────────────────────────┘
```

**Rules the design follows**

1. **The browser only talks to the laptop backend**, never to the Jetson. The Jetson's address lives in one place (backend config).
2. **The Jetson is optional.** If it's off, the camera features show "offline" and everything else keeps working.
3. **The Jetson computes, the laptop decides.** The Nano says "the student looks distracted". The backend decides whether to *alert*, because only it knows about sessions, breaks and cooldowns.
4. **One shared contract.** The data formats are defined once (`contracts/`) and used by both sides.
5. **All settings come from environment variables** (`COGNIBUD_*`). No hardcoded IPs, paths or passwords.

**Laptop ↔ Jetson link:** the USB cable gives a private point-to-point network: Jetson `192.168.55.1`, laptop `192.168.55.100`. No Wi-Fi needed, so campus Wi-Fi restrictions don't matter. Requests carry a secret token (`X-Cognibud-Token`).

---

## 5. Hardware and where everything lives

### Laptop: Acer Nitro 5 (i5-11400H, 16 GB RAM)

- The GPU (RTX 3050) driver isn't loaded (Secure Boot), so **everything runs on the CPU**. This was decided on purpose: NVIDIA drivers are left untouched.
- **The CPU overheats** (87–92 °C) and slows to ~1 GHz under load. The vents can't be cleaned, so the software works around it:
  - a 4-billion-parameter model instead of a bigger one
  - small prompts (4 short passages per question)
  - 4 threads (as fast as 6, less heat)
  - streaming answers, so you read while it writes
  - models unload after 15 idle minutes

### Jetson Nano 4 GB (JetPack 4.6.6, offline)

- The Cognibud vision service is installed on the microSD at `/mnt/jetson_data/cognibud` and runs as the systemd service **`cognibud-vision`** (starts on boot).
- It uses ~1.8 of 4 CPU cores and ~220 MB RAM, and analyses 15–23 frames per second.
- It has **no clock battery**, so its clock resets after power loss. The laptop measures the difference and corrects timestamps, so this doesn't break anything.

### Storage

| What | Where | Size |
|---|---|---|
| Code, Python/Node environments | `~/projects/cognibud` (system disk) | ~1.5 GB |
| App database (sessions, history, quizzes, Ask history) | `~/projects/cognibud/data/cognibud.db` | small |
| AI answer model (Qwen3.5-4B, Q4_K_M) | `/media/$USER/Data/cognibud/models/llm/` | 3.0 GB |
| Embedding model (nomic-embed-text v1.5) | `.../models/embed/` | 146 MB |
| Speech-to-text model (faster-whisper base.en) | `.../models/stt/` | 141 MB |
| Voice (Piper en_US-lessac-medium) | `.../models/tts/` | 61 MB |
| Vision models (copies for deployment) | `.../models/vision/` | small |
| llama.cpp runtime (CPU build b12948) | `/media/$USER/Data/cognibud/runtime/` | ~50 MB |
| Uploaded study files | `/media/$USER/Data/cognibud/uploads/` | your files |
| Search index (Chroma) | `/media/$USER/Data/cognibud/chroma/` | small |
| Guided-test recordings (numbers only) | `/media/$USER/Data/cognibud/recordings/` | small |
| Offline Jetson install bundle | `/media/$USER/Data/cognibud/jetson-bundle/` | — |

The Data folder is only used if it contains a marker file `.cognibud-storage` (created by `scripts/init-storage.sh`). If the drive isn't mounted, the app reports it instead of quietly filling up the system disk.

---

## 6. Part by part

### 6.1 Jetson vision service (attention detection)

**Code:** `vision/cognibud_vision/` · **Runs on:** Jetson Nano, port 8100 · **API:** `/v1/...`

#### What happens to every camera frame

```
camera (640×480, 30 fps)
  → face detection (YuNet, on a 320×240 copy)          → is someone there? where are the eyes, nose, mouth?
  → head direction from the 5 face keypoints           → yaw (left/right) and pitch (up/down) in degrees
  → eye patches → personal eye model                   → how open are the eyes (0–1)?
  → every ~1 s: phone detector (NanoDet)               → is a phone in the hand?
  → combine into an activity, a score and a state (5 times per second)
```

The frames themselves are thrown away immediately. Only the results are kept, in a ~2-minute memory buffer.

#### Activities (what the student seems to be doing)

Checked in this priority order:

| Activity | How it's detected | Counts as studying? |
|---|---|---|
| `phone` | Phone detected **below the face** (in the hand), or anywhere with high confidence. Held 2.5 s after the last detection. | No |
| `absent` | No face found | No |
| `eyes_closed` | 2-second average eye openness below 0.55 for 1 s (10 s if the head is tilted down, because eyelids droop while reading) | No |
| `looking_away` | Head turned away from both the screen and the notes area | Partly (the score drops with the angle) |
| `notes` | Head ≥ 6° below the screen position (up to ±50° to the side; ±80° if clearly looking down). If the face is briefly lost while bent over notes, it still counts as notes for 8 s. | **Yes** |
| `screen` | Facing the screen | Yes |

#### Score and state

- **Score (0–1)** = how much of the last 10 s a face was present × attention for the current activity, adjusted slightly by eye openness. It's smoothed so it doesn't jump around.
- **State**, shown in the app:

| State | Rule |
|---|---|
| **Focused** | score ≥ 0.7 |
| **Attention decreasing** | score 0.5–0.7 |
| **Low attention** | score < 0.5 |
| **Distracted** | phone in view for ≥ 5 s, **or** looking away for ≥ 25 s |
| **Away** | no face for ≥ 5 s (and no phone) |

Short glitches (< 3 s) don't reset the looking-away or phone timers, so a one-second detection hiccup can't hide a long distraction.

These rules follow your engagement definition:
- reading or writing notes (head down) = engaged
- eyes closed = not engaged
- phone = not engaged
- head turned left or right for ~25–30 s = distracted

#### Calibration (personal setup)

Done once from the **Attention** page, with spoken prompts and beeps:

1. **Screen** (5 s): look at the screen. Required, and done first.
2. **Eyes closed** (4 s).
3. **Notes** (6 s): read or write as you normally do.

From this it learns your normal head position for the screen and for your notes, and trains a **personal eye open/closed model** on your own eyes. This is what lets it tell "eyes closed" apart from "looking down at notes". It reports the model's accuracy (last calibration: 99.6%) and warns if a step looks unreliable. The calibration is saved on the Nano and survives reboots.

#### Guided test (for tuning)

The Attention page has a labelled test: it tells you what to do step by step (look at the screen, read, write, turn left, turn right, use the phone, close your eyes, leave) and records the detected numbers (no video) to `recordings/test-*.jsonl`. `scripts/replay-test.py` replays a recording through new detection rules offline, so changes can be checked without asking you to repeat the test.

**Latest result (guided test #3, engine v4/v4.1): passed 10 of 11 steps.** The weak spot is **eyes closed**: detected for the first part, but in the last ~3 s of a 15-s eyes-closed test the eye model drifts back to "open". Improving it is deferred.

#### Models used on the Nano

| Model | Job |
|---|---|
| YuNet (OpenCV) | Face detection + 5 keypoints (eyes, nose, mouth corners) |
| LBF facemark | 68 face landmarks, used for the EAR eye measure (reported, not used for decisions) |
| NanoDet | Phone detection |
| Personal eye model (logistic regression on HOG features) | Eyes open or closed, trained during calibration |

#### Managing the Jetson

```
ssh nvidia@192.168.55.1                          # password: ask the owner (never stored)
sudo systemctl status cognibud-vision            # is it running?
sudo systemctl restart cognibud-vision
journalctl -u cognibud-vision -n 50              # recent logs
sudo date -u -s @<laptop's `date +%s`>           # fix the clock after power loss
```

Updating the code on the Nano (it's offline, so files are pushed over the cable):
`scripts/jetson-deploy.sh bundle | push | install` (see `docs/setup-jetson.md`).

### 6.2 Laptop backend

**Code:** `backend/app/` · **Runs on:** laptop, port 8000 · **Tech:** Python 3.12, FastAPI, SQLModel/SQLite

| File | Job |
|---|---|
| `main.py` | Starts everything and wires the services together; also serves the built dashboard (`frontend/dist`) so the app is one server on port 8000 |
| `config.py` | All settings (`COGNIBUD_*` environment variables / `backend/.env`) |
| `models.py` | Database tables: sessions, engagement buckets, alerts, settings, documents, Ask history, quizzes |
| `storage.py` | Checks the Data partition is mounted, writable and marked |
| `services/vision_client.py` | Talks to the Jetson every second; handles disconnects and reconnects; measures the clock difference |
| `services/sessions.py` | Study sessions and the Pomodoro timer; saves engagement history |
| `services/alerts.py` | Decides when to alert |
| `services/live.py` | Pushes live updates to the browser (WebSocket) and sends Ubuntu desktop notifications |
| `services/llm.py` | Starts and stops the local AI model servers |
| `services/extract.py` | Reads text out of PDF, Word, PowerPoint, text and Markdown files |
| `services/rag.py` | Uploads, the search index, Ask and summaries |
| `services/quiz.py` | Quiz generation and checking |
| `services/voice.py` | Speech-to-text and text-to-speech |
| `api/*.py` | The web endpoints (full list in `docs/api-contract.md`, or open http://127.0.0.1:8000/docs) |

### 6.3 Study sessions, Pomodoro timer and alerts

**Pomodoro** (defaults, changeable in Settings): **25 min focus → 5 min break**, and a **15 min long break every 4 focus periods**. Breaks start automatically. After a break, focus waits for you to press Resume (configurable).

- **The timer runs on the backend**, not in the browser tab. Closing the tab or restarting the backend doesn't lose the session.
- **The camera turns on only during focus time** (and turns off in breaks and when paused). The timer works even without the Jetson.
- **Engagement history** is saved as 5-second summaries: average score, time in each state, main activity. No images. Each session gets totals: focus time, % focused, alerts.

**Alerts** (one per "episode" of poor attention):

| Trigger | Default |
|---|---|
| Low attention (score < 0.5) continuously | 30 s |
| Jetson reports **Distracted** (phone or long look-away) | immediately |
| Away from the desk | 60 s |
| Reminder if the same episode continues | every 180 s |
| Minimum gap between any two alerts | 60 s |
| Good attention needed to end an episode | 5 s |
| During breaks | never |

Alerts appear as a **toast with a sound** in the dashboard, and as an **Ubuntu desktop notification** (can be turned off in Settings).

### 6.4 Study Assistant: Ask your notes (RAG)

"RAG" (retrieval-augmented generation) means: first **find** the relevant parts of your files, then let the AI **answer using only those parts**.

#### When you upload a file

```
file (PDF / DOCX / PPTX / TXT / MD, up to 100 MB)
  → saved to the Data partition (duplicate files are detected and refused)
  → text extracted, page by page / slide by slide
  → split into passages of ≤ 900 characters (with a little overlap)
  → each passage turned into an "embedding" (a list of numbers that captures its meaning)
     by the nomic-embed model
  → stored in Chroma, a local search index
```

Scanned PDFs (pictures of pages, no real text) are refused with a clear message: there's no OCR.

#### When you ask a question

1. The question is turned into an embedding too.
2. Chroma finds the **4 most similar passages** (optionally only from the files you ticked).
3. **Off-topic check:** if no passage is at least 50% similar, or the AI itself decides the passages don't answer the question, you get **"Not in your study material"**, not a made-up answer.
4. Otherwise the passages are numbered [1]–[4] and sent with your question to the AI model, with strict instructions: answer only from these, cite them, plain text formulas.
5. The answer **streams** word by word. **Source chips** [1] [2] link to the exact passage (file and page/slide).
6. Question and answer are saved in the Ask history.

Real-model check: **13/13** on test questions (9 answered correctly with citations, 4 off-topic questions refused). About **23–28 s per answer** on this laptop.

### 6.5 Summaries

Click **Summarise** next to a file. Long files are summarised in parts of ~10,000 characters, then the part summaries are combined. The result is saved, so the second time is instant. Takes ~2 min for a typical lecture PDF.

### 6.6 Quiz

1. Choose the files and the number of questions (1–20).
2. The backend picks passages, spread across files and topics, preferring ones not used before.
3. For each question, the AI must reply in a strict **JSON format** (enforced by a grammar inside llama.cpp, so the output is always well-formed): question, 4 options, correct option, explanation.
4. Every question is **checked** before you see it:
   - exactly 4 different, non-empty options; no "all of the above"
   - the question must be **grounded**: at least 55% similar to the passage it came from (no off-topic questions)
   - **not a duplicate** of an earlier question (rejected above 92% similarity)
   - phrases like "According to the text, …" are removed
   - Bad questions are discarded and retried, with a limit.
5. **Options are shuffled on the server**, and the correct answer is **hidden from the browser** until you answer, so it can't be peeked at.
6. When you answer you see right/wrong, the explanation and the source passage. At the end: your score and a review.

Questions appear one by one (~30 s each). You can start answering immediately, or stop generation early and keep what's made. Only one quiz is generated at a time.

### 6.7 Voice (speak your question, hear the answer)

*Status: built and tested with a simulated microphone. Real-microphone testing is still pending; you noted it may not be working right yet.*

1. Click the **🎤** button next to Ask (click again to send, or hold while talking and release).
2. The browser records audio and sends it to the backend. **It's processed in memory and never saved.**
3. **faster-whisper** (`base.en` model) turns speech into text: ~0.6 s for a 10-second question. Your file names are given as hints so course terms are recognised better.
4. The text goes through the normal Ask.
5. While the answer streams, it's cut into sentences, and **Piper** (a natural local voice) speaks each one (~0.3 s to prepare a sentence), so speech starts before the answer is finished.
6. Every answer has a **🔊 Listen** button; **Stop speaking** cuts it off. A checkbox can make typed answers spoken too.

Larger speech model available if recognition is poor: `small.en` (~480 MB, ~3× slower). Not downloaded.

### 6.8 The local AI model runtime

- **llama.cpp** (`llama-server`, CPU build) runs two servers, both on `127.0.0.1` only (not reachable from the network):
  - **chat** (port 8180): **Qwen3.5-4B**, 4-bit quantised (Q4_K_M, 3 GB). "Thinking mode" is turned off, because it would cost minutes of CPU per answer.
  - **embed** (port 8181): **nomic-embed-text v1.5**, for search.
- They **start on first use** (~4 s) and **unload after 15 idle minutes** to free ~2.5 GB RAM.
- Memory is capped (prompt cache 512 MB, context 6,144 tokens).
- Measured speed on the hot CPU: reads prompts at ~20–44 tokens/s, writes at **~6 tokens/s**. A bigger 9B model was tested (4 tokens/s, too slow) and deleted.
- Logs: `data/logs/llama-chat.log`, `data/logs/llama-embed.log`.

### 6.9 The dashboard (each page)

**Tech:** React + TypeScript + Vite + Tailwind CSS · **Code:** `frontend/src/`

| Page | What's on it |
|---|---|
| **Dashboard** `/` | Greeting, **study session card** (Start studying, timer, pause/skip/end), **Connections** (Jetson link and latency), **Live engagement** (score, state, activity), **System modules** (health of every part) |
| **Study Assistant** `/study` | Upload area and file list (tick files to narrow questions, Summarise, delete), summary card, Ask chat with streamed answers, source chips, history, mic button |
| **Quiz** `/quiz` | New quiz form, quiz history, taking a quiz (keys A–D work), feedback with explanation and source, results |
| **Attention** `/attention` | Live camera state, **Start monitoring** (camera test without a session), **calibration** (3 steps with voice cues), **guided test** (**Start test**) |
| **Productivity** `/productivity` | Study session card, today's totals, session history, per-session engagement chart and alerts |
| **Settings** `/settings` | Pomodoro lengths and auto-start, alert thresholds and cooldowns, desktop notifications, alert sound |

The sidebar always shows whether **camera monitoring is on**.

---

## 7. Privacy and security

- **No video or images** are stored or sent anywhere. The Nano analyses each frame in memory and only sends numbers.
- **No voice recordings** are stored. Audio is converted to text in memory and dropped.
- **No internet** is needed or used at runtime. No cloud AI, no accounts, no telemetry (Chroma's telemetry is switched off).
- The AI servers listen only on `127.0.0.1` (this laptop).
- The Jetson API requires a **secret token** (in `backend/.env` and on the Nano; never printed or committed).
- No passwords, IPs or machine paths in the code. Everything is configured via `COGNIBUD_*` settings.
- Your files stay on the Data partition. Deleting a file in the app removes it and its search entries.
- The **public GitHub repo** has only code and docs. `backend/.env` (token), the database, logs, your uploads, the models and the session notes are excluded by `.gitignore`. Commits use your GitHub no-reply email.

---

## 8. Configuration

All laptop settings live in **`backend/.env`** (private, not shared). Every option, with explanations, is listed in `backend/.env.example`. The most important ones:

| Setting | Meaning | Current |
|---|---|---|
| `COGNIBUD_STORAGE_DIR` | Big-data folder | `/media/$USER/Data/cognibud` |
| `COGNIBUD_VISION_URL` | Where the Jetson is | `http://192.168.55.1:8100` |
| `COGNIBUD_VISION_TOKEN` | Shared secret with the Jetson | (private) |
| `COGNIBUD_VISION_MODE` | `remote` or `disabled` | `remote` |
| `COGNIBUD_LLM_MODEL` | AI answer model file | `llm/Qwen3.5-4B-Q4_K_M.gguf` |
| `COGNIBUD_LLM_THREADS` | CPU threads for the AI | 4 |
| `COGNIBUD_LLM_IDLE_UNLOAD_MINUTES` | Free RAM after this idle time | 15 |
| `COGNIBUD_RAG_TOP_K` | Passages per question | 4 |
| `COGNIBUD_RAG_MIN_SIMILARITY` | Off-topic cut-off | 0.5 |
| `COGNIBUD_STT_MODEL` / `COGNIBUD_TTS_VOICE` | Voice models | base.en / lessac-medium |
| `COGNIBUD_DESKTOP_NOTIFICATIONS` | Ubuntu notifications | true |
| `COGNIBUD_PORT` | Port of the app (used by `scripts/cognibud.sh`) | 8000 |
| `COGNIBUD_DASHBOARD_DIR` | Built dashboard the backend serves | `frontend/dist` |

Pomodoro and alert settings are changed in the app (**Settings** page) and saved in the database.
Jetson settings (camera, API token) are in `/mnt/jetson_data/cognibud/vision.env` on the Nano (private, chmod 600). Detection thresholds have defaults in `contracts/cognibud_contracts/vision.py` (`VisionConfig`). See `docs/setup-jetson.md`.

---

## 9. Folder map

```
cognibud/
├── contracts/          Shared data formats (Pydantic) used by the Jetson and the laptop
├── vision/             Jetson vision service
│   └── cognibud_vision/
│       ├── sources/      camera + mock (simulated) source
│       ├── metrics/      head pose, eye openness, blinks, EAR, gaze
│       ├── detectors/    phone detector
│       ├── engagement/   activity → score → state rules
│       ├── monitor.py    the main loop
│       └── api/          REST endpoints (/v1/...)
├── backend/            Laptop backend (FastAPI)
│   ├── app/            (see section 6.2)
│   ├── tests/          47 automated tests
│   ├── .env            private settings (not shared)
│   └── .env.example    every setting explained
├── frontend/           React dashboard
│   └── src/
│       ├── pages/        Dashboard, Study, Quiz, Attention, Productivity, Settings
│       ├── components/   layout, charts, Markdown renderer, voice recorder/speaker
│       └── api/          backend client + types
├── scripts/
│   ├── cognibud.sh         start/stop/status/auto-start (the normal way to run it)
│   ├── install.sh          set up on a new computer
│   ├── dev.sh              development mode with live reload
│   ├── init-storage.sh     prepare the Data partition folder
│   ├── jetson-deploy.sh    package and install the vision service on the Nano
│   ├── record-engagement.py, replay-test.py   record/replay attention data for tuning
│   └── rag-eval.py         check Ask answers with the real model
├── data/               app database + logs (system disk)
└── docs/
    ├── PROJECT-GUIDE.md    this file
    ├── architecture.md     design details, engagement model
    ├── api-contract.md     every endpoint
    ├── roadmap.md          phase status, test results, design notes
    ├── hardware.md         hardware findings
    ├── setup-laptop.md, setup-jetson.md   installation
    └── session-context.md  hand-over notes for a new Claude session (kept on this laptop only, not on GitHub)
```

---

## 10. Testing

```
# backend (47 tests: foundation, storage, sessions, alerts, RAG, quiz, voice, dashboard serving)
backend/.venv/bin/python -m pytest -q backend/tests

# vision (40 tests: scoring maths, head pose, eyes, blinks, phone rules, API)
cd vision && .venv/bin/python -m pytest -q

# frontend (type check + production build)
cd frontend && npx tsc -b && npx vite build
```

- AI features are tested with **fake models** in the automated tests (fast and repeatable), and separately with the **real model** (`scripts/rag-eval.py`: 13/13).
- Voice tests use the **real** speech models: text → speech → browser-style audio → text, checking the words match.
- Every phase was also walked through in a real (headless) Chrome browser, with screenshots checked and page errors recorded.
- The vision engine was checked with **labelled guided tests** in front of the real camera (test #3: 10/11 steps passed).

---

## 11. Measured performance

| What | Time / load |
|---|---|
| Jetson analysis | 15–23 frames/s, ~1.8 of 4 cores, ~220 MB RAM; updates 5×/s |
| Laptop ↔ Jetson | ~1 ms ping over USB; backend polls every 1 s |
| AI model load | ~4 s (first question after idle) |
| Ask answer | ~23–28 s (streams from the start) |
| Summary | ~2 min per lecture PDF (then cached) |
| Quiz | ~30 s per question; first question after ~35 s |
| Speech → text | ~0.6 s for a 10-s question |
| Text → speech | ~0.3 s per sentence |
| RAM while AI is loaded | ~2.5 GB |

---

## 12. Troubleshooting

| Problem | What to do |
|---|---|
| "port 8000 is already used by another program" | Usually the dev stack (`scripts/dev.sh`) is running. Stop it (`Ctrl+C` in its terminal), then `scripts/cognibud.sh start`. |
| `start` says "did not start" | It prints the last log lines; the full log is `data/logs/cognibud.log` (`scripts/cognibud.sh logs`). |
| Plugging in the Jetson does nothing | `scripts/cognibud.sh status`: auto-start must be **on**, and the Jetson reachable (it needs ~1 min to boot). `systemctl --user status cognibud-watch` shows the watcher. |
| Dashboard looks out of date after a code change | `scripts/cognibud.sh restart` (it rebuilds the dashboard when its source changed). Then reload the page. |
| Vision shows **offline** | `ping 192.168.55.1`. Check the USB cable and that the Nano is on (wait ~1 min after boot). Then `ssh nvidia@192.168.55.1 sudo systemctl restart cognibud-vision`. |
| Camera won't start / "camera closed" | Normal when idle; it opens on Start (~3 s). If it fails: replug the webcam into the Nano, restart the service. |
| Attention looks wrong | Redo **calibration** on the Attention page (all 3 steps, good lighting, face the camera). |
| Storage **unavailable** | Mount the Data drive (open it in Files). If it's read-only, Windows Fast Startup left it "dirty"; see `docs/setup-laptop.md`. |
| Local model unavailable | Check the model file exists in `.../models/llm/`, and see `data/logs/llama-chat.log`. |
| Answers very slow | The CPU is hot. Close other apps, keep the laptop on a hard surface, wait between heavy tasks. |
| Upload refused | Only PDF, DOCX, PPTX, TXT, MD. Scanned PDFs have no text (no OCR). Duplicates are refused. |
| No desktop notifications | Check Settings → Notifications, and Ubuntu's Do Not Disturb. |
| Mic doesn't work | Allow the microphone in the browser (icon left of the address bar). Use `127.0.0.1` or `localhost` in the URL. |
| Jetson log times look wrong | Its clock reset (no battery). Harmless; fix with the `date` command in section 6.1. |

---

## 13. Known limitations

- **Eyes-closed detection** is the weakest signal: it can drift back to "open" after ~10 s with the eyes shut.
- A **phone below the camera's view** (e.g. in the lap) looks like reading notes.
- "Gaze" means **head direction**, not where the eyes point.
- Sitting **more than ~1.5 m away** makes face detection unreliable.
- The laptop CPU **overheats**, so AI answers take ~25 s. A working GPU driver would make them much faster (deliberately not touched).
- **Scanned PDFs** aren't supported (no OCR).
- **Voice** is not yet confirmed with a real microphone.
- **Auto-start** is tested with the Jetson already connected at login; unplugging and replugging it by hand is still to be confirmed.
- `scripts/install.sh` supports **Linux x86-64** only (not Windows/macOS).

---

## 14. Project status and what's next

| Phase | What | Status |
|---|---|---|
| 0 | Hardware discovery (incl. AI model benchmark) | Done |
| 1 | Foundation: repo, contracts, backend, vision service, dashboard shell | **Done** |
| 2 | Vision pipeline on the Jetson (calibration, activities, phone, eyes) | Partial: running; guided test 10/11; eyes-closed weak |
| 3 | Sessions, Pomodoro, alerts, history | Partial: works; waiting on a full 25-min real session + desktop-notification check |
| 4 | Ask your notes (RAG) + summaries | **Done** (confirmed with your own PDF) |
| 5 | Quiz | **Done** (confirmed with your own PDF) |
| 6 | Voice | Partial: built and simulated-mic tested; real-mic test pending |
| 7 | Stats + polish (more charts, settings for both devices) | Not started |
| 8 | Hardening + demo | Partial: one-command start (`scripts/cognibud.sh`), auto-start on Jetson plug-in, installer for a new computer (`scripts/install.sh`), code on GitHub |

Detailed results and design notes for each phase: `docs/roadmap.md`.

---

## 15. Glossary

| Term | Meaning |
|---|---|
| **Jetson Nano** | A small NVIDIA computer for AI at the edge; here it runs the camera analysis. |
| **FastAPI** | The Python web framework used for both the backend and the Jetson service. |
| **React / Vite** | The web technology for the dashboard / the tool that serves it during development. |
| **SQLite** | A small file-based database (`data/cognibud.db`). |
| **Pomodoro** | Study in focused blocks (25 min) with short breaks. |
| **YuNet** | A small, fast face-detection model. |
| **Yaw / pitch** | Head turned left/right / tilted up/down, in degrees. |
| **EAR** | Eye aspect ratio: eye height ÷ width from landmarks, a classic blink measure. |
| **HOG + logistic regression** | A simple, fast image-feature method + classifier; used for the personal eye model. |
| **NanoDet** | A small object detector; here used to spot phones. |
| **Calibration** | Teaching the system your normal screen pose, notes pose and eyes. |
| **LLM** | Large language model: the AI that writes answers (here Qwen3.5-4B). |
| **llama.cpp** | Software that runs LLMs efficiently on a normal CPU. |
| **GGUF / Q4_K_M** | The model file format / a 4-bit compression that makes the model ~4× smaller with little quality loss. |
| **Token** | A piece of a word; AI speed is measured in tokens per second. |
| **Embedding** | A list of numbers representing the meaning of a text; similar meanings give similar numbers. |
| **Chroma** | A local database that searches embeddings by similarity. |
| **RAG** | Retrieval-augmented generation: find relevant passages first, then answer from them. |
| **Chunk / passage** | A short piece (≤ 900 characters) of a document, the unit that gets searched. |
| **Cosine similarity** | How alike two embeddings are (1 = same meaning). |
| **JSON schema / grammar** | A strict output format the AI is forced to follow (used for quiz questions). |
| **SSE (server-sent events)** | How the answer is streamed to the browser piece by piece. |
| **WebSocket** | A live connection used to push session updates and alerts to the dashboard. |
| **faster-whisper** | A fast local speech-to-text model. |
| **Piper** | A fast local text-to-speech voice. |
| **systemd** | Linux's service manager; it starts the vision service on the Nano at boot. |
