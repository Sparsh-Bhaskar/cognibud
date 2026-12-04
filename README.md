# Cognibud

A local, privacy-first, attention-aware study companion.

- A **Jetson Nano** with a webcam estimates whether you're engaged: present, looking at the screen or your notes, eyes open, no phone. It sends **numbers only**; no video is stored or sent.
- The **laptop** runs everything else, fully offline:
  - Pomodoro study sessions with gentle alerts
  - **Ask your notes**: answers from your own PDFs/slides, with citations
  - summaries and multiple-choice **quizzes**
  - **voice** questions and spoken answers
  - a dashboard with your study history

No cloud services: the AI models (Qwen3.5-4B via llama.cpp, nomic embeddings, faster-whisper, Piper) run on the laptop's CPU.

> **Status:** Phases 0–6 built. Ask, summaries and quiz are confirmed with real documents; voice is being tested with a real microphone. See [docs/roadmap.md](docs/roadmap.md).

## Quick start

On a Linux x86-64 laptop (~16 GB RAM recommended, ~5 GB free disk), no sudo needed:

```bash
git clone https://github.com/Sparsh-Bhaskar/cognibud.git
cd cognibud
scripts/install.sh          # tools, packages, AI models (~3.4 GB, asks first), app icon, auto-start
scripts/cognibud.sh start   # opens http://127.0.0.1:8000
```

With auto-start on, **plugging in the Jetson starts Cognibud and opens the dashboard**.
Other commands: `scripts/cognibud.sh stop | restart | status | logs | autostart on|off`.
The Jetson side is set up once with `scripts/jetson-deploy.sh` (see [docs/setup-jetson.md](docs/setup-jetson.md)).

## How it fits together

```
Browser ──► Laptop backend (FastAPI, :8000) ──► Jetson vision service (:8100, over USB)
            serves the dashboard, sessions,        camera → face/eyes/head/phone → engagement score
            Ask/quiz/voice, local AI models         (token-protected API, numbers only)
```

## Repository layout

```
contracts/   Shared Pydantic models: the laptop <-> Jetson API contract
vision/      Attention-monitoring service (runs on the Jetson; has a mock source for laptop dev)
backend/     FastAPI app (laptop): sessions, RAG, quiz, voice, serves the built dashboard
frontend/    React + TypeScript + Vite + Tailwind dashboard
scripts/     cognibud.sh (run), install.sh (set up), dev.sh (development), jetson-deploy.sh, test tools
docs/        Project guide, architecture, API contract, setup guides, hardware record, roadmap
data/        Runtime data (gitignored): database, logs
```

## Development

```bash
scripts/dev.sh                        # backend with live reload + Vite dashboard on :5173
backend/.venv/bin/python -m pytest -q backend/tests
(cd vision && .venv/bin/python -m pytest -q)
(cd frontend && npx tsc -b && npx vite build)
```

## Documentation

- **[Project guide](docs/PROJECT-GUIDE.md)**: everything in plain language, including a demo script
- [Architecture](docs/architecture.md) · [API contract](docs/api-contract.md)
- [Laptop setup](docs/setup-laptop.md) · [Jetson setup](docs/setup-jetson.md)
- [Hardware record](docs/hardware.md) · [Roadmap & status](docs/roadmap.md)
