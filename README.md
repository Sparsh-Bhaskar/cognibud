# Cognibud

An attention-aware study companion that runs locally. A Jetson with a camera estimates engagement. The laptop runs the study assistant (RAG over your documents, quizzes, voice), Pomodoro sessions and the dashboard.

> **Status: Phase 1 (foundation) done.** The backend, shared contracts, vision service (with a **mock** signal source), and a dashboard showing live backend and vision connection status all work and are tested. No camera, LLM, RAG, quiz, voice or session features exist yet. See [docs/roadmap.md](docs/roadmap.md).

## Repository layout

```
contracts/   Shared Pydantic models: the laptop <-> Jetson API contract
vision/      Attention-monitoring service (Jetson). Mock source for laptop dev.
backend/     FastAPI app (laptop). The only service the browser talks to.
frontend/    React + TypeScript + Vite + Tailwind dashboard
scripts/     dev.sh (starts the stack), more to come (benchmarks, Jetson checks)
docs/        Architecture, API contract, setup guides, hardware record, roadmap
data/        Runtime data (gitignored): SQLite DB, uploads, vectors, models
```

## Quick start (laptop)

Requires `uv` and `node`/`npm` on PATH. See [docs/setup-laptop.md](docs/setup-laptop.md).

```bash
(cd vision   && uv sync)
(cd backend  && uv sync)
(cd frontend && npm install)
scripts/dev.sh
```

- Dashboard: http://127.0.0.1:5173
- Backend API docs: http://127.0.0.1:8000/docs
- Mock vision API docs: http://127.0.0.1:8100/docs

On the dashboard, click **Start test monitoring**. The simulated signals go through focused → glancing away → drowsy → away about every 72 seconds.

## Tests

```bash
(cd vision  && uv run pytest)     # scoring engine, mock source, vision API
(cd backend && uv run pytest)     # health/status, vision offline/online/auth, end-to-end with real vision app in-process
(cd frontend && npm run build)    # type-check + production build
```

## Documentation

- [Architecture](docs/architecture.md)
- [API contract (laptop ↔ Jetson)](docs/api-contract.md)
- [Laptop setup](docs/setup-laptop.md) · [Jetson setup](docs/setup-jetson.md)
- [Hardware record & Phase 0 findings](docs/hardware.md)
- [Roadmap & status](docs/roadmap.md)
