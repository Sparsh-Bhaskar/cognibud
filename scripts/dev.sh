#!/usr/bin/env bash
# Start the full dev stack: mock vision service, backend, frontend.
# Ctrl+C stops everything. SKIP_VISION=1 starts without the vision service.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Fall back to user-local tool installs (see docs/setup-laptop.md) when they
# are not on PATH, so this works from a fresh terminal.
if ! command -v uv >/dev/null; then
  for d in "$HOME"/.local/opt/uv-*/; do [[ -x "$d/uv" ]] && PATH="$d:$PATH"; done
fi
if ! command -v npm >/dev/null && [[ -x "$HOME/.local/opt/node/bin/npm" ]]; then
  PATH="$HOME/.local/opt/node/bin:$PATH"
fi
export PATH
for tool in uv npm; do
  command -v "$tool" >/dev/null || { echo "error: '$tool' not found (see docs/setup-laptop.md)"; exit 1; }
done

BACKEND_PORT="${COGNIBUD_PORT:-8000}"

# Only start the local mock vision service if the backend points at localhost.
# (When it points at the Jetson, the real service runs there.)
VISION_URL="$(sed -n 's/^COGNIBUD_VISION_URL=//p' "$ROOT/backend/.env" 2>/dev/null | tail -1)"
if [[ -n "$VISION_URL" && "$VISION_URL" != *"127.0.0.1"* && "$VISION_URL" != *"localhost"* ]]; then
  SKIP_VISION=1
  echo "Vision service: $VISION_URL (remote, not starting the local mock)"
fi
ports=(5173 "$BACKEND_PORT"); [[ "${SKIP_VISION:-0}" != "1" ]] && ports+=(8100)
for p in "${ports[@]}"; do
  if ss -ltn "sport = :$p" 2>/dev/null | grep -q LISTEN; then
    echo "error: port $p is already in use. Is Cognibud already running? Find it with: ss -ltnp 'sport = :$p'"
    exit 1
  fi
done

[[ -d "$ROOT/frontend/node_modules" ]] || (cd "$ROOT/frontend" && npm install --no-fund --no-audit)

pids=()
cleanup() { trap - INT TERM EXIT; kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap cleanup INT TERM EXIT

if [[ "${SKIP_VISION:-0}" != "1" ]]; then
  (cd "$ROOT/vision" && exec uv run python -m cognibud_vision.main) & pids+=($!)
fi
(cd "$ROOT/backend" && exec uv run uvicorn app.main:app --host 127.0.0.1 --port "$BACKEND_PORT" --reload) & pids+=($!)
(cd "$ROOT/frontend" && exec npm run dev -- --strictPort) & pids+=($!)

# Report readiness only once the services actually answer.
ready() { curl -fs -o /dev/null --max-time 1 "$1"; }
for _ in $(seq 1 60); do
  if ready "http://127.0.0.1:$BACKEND_PORT/api/health" && ready "http://127.0.0.1:5173/"; then
    echo
    echo "  ✓ Cognibud is running"
    echo "    Dashboard:      http://127.0.0.1:5173"
    echo "    Backend API:    http://127.0.0.1:$BACKEND_PORT/docs"
    if [[ "${SKIP_VISION:-0}" != "1" ]]; then echo "    Vision (mock):  http://127.0.0.1:8100/docs"; else echo "    Vision:         ${VISION_URL:-disabled}"; fi
    echo "    Press Ctrl+C to stop."
    echo
    break
  fi
  sleep 0.5
done

# Keep running if one service dies (e.g. stop the vision service to test resilience).
wait
