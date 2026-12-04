#!/usr/bin/env bash
# Cognibud: one command for the whole app on the laptop.
# The Jetson's camera service starts by itself when the Jetson boots, so nothing is needed there.
#
#   scripts/cognibud.sh start [--no-browser]  start in the background and open the dashboard
#   scripts/cognibud.sh stop | restart | status | open | logs
#   scripts/cognibud.sh autostart on|off      start automatically when the Jetson is plugged in
#   scripts/cognibud.sh install               (re)write the background service files + app-menu icon
#
# Internal (used by the background services): run, watch.
#
# How it runs: a systemd *user* service (no sudo) runs the backend, which also serves the built
# dashboard, so everything is on one port: http://127.0.0.1:8000 (COGNIBUD_PORT to change).
# Logs: data/logs/cognibud.log. For development with live reload use scripts/dev.sh instead.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SELF="$ROOT/scripts/cognibud.sh"
ENV_FILE="$ROOT/backend/.env"
LOG_DIR="$ROOT/data/logs"
LOG="$LOG_DIR/cognibud.log"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
SVC=cognibud.service
WATCH=cognibud-watch.service

# A setting from backend/.env (the environment wins, like in the backend itself).
setting() {
  local v="${!1:-}"
  [[ -z "$v" && -f "$ENV_FILE" ]] && v="$(sed -n "s/^$1=//p" "$ENV_FILE" | tail -1)"
  v="${v%\"}"; v="${v#\"}"; v="${v%\'}"; v="${v#\'}"
  printf '%s' "${v:-${2:-}}"
}
PORT="$(setting COGNIBUD_PORT 8000)"
URL="http://127.0.0.1:$PORT"
VISION_URL="$(setting COGNIBUD_VISION_URL http://127.0.0.1:8100)"

say() { printf '%s\n' "$*"; }
log() { printf '%s %s\n' "$(date '+%F %T')" "$*"; }
up() { curl -fs -o /dev/null --max-time "${2:-2}" "$1"; }

tools() {
  if ! command -v uv >/dev/null; then
    for d in "$HOME"/.local/opt/uv-*/; do [[ -x "$d/uv" ]] && PATH="$d:$PATH"; done
  fi
  if ! command -v npm >/dev/null && [[ -x "$HOME/.local/opt/node/bin/npm" ]]; then
    PATH="$HOME/.local/opt/node/bin:$PATH"
  fi
  export PATH
  local t; for t in uv npm curl; do
    command -v "$t" >/dev/null || { say "error: '$t' not found. Run scripts/install.sh first."; exit 1; }
  done
}

# The big-data folder lives on a separate partition. If it isn't mounted yet (e.g. right after
# login), ask the desktop's disk service to mount it, as the Files app would. No sudo; it never
# formats or changes partitions. If that fails the app still starts, with AI features offline.
mount_storage() {
  local dir; dir="$(setting COGNIBUD_STORAGE_DIR)"
  [[ -z "$dir" || -d "$dir" ]] && return 0
  if [[ "$dir" =~ ^/media/[^/]+/([^/]+) ]] && [[ -e "/dev/disk/by-label/${BASH_REMATCH[1]}" ]] && command -v udisksctl >/dev/null; then
    log "storage folder missing, mounting the '${BASH_REMATCH[1]}' partition"
    udisksctl mount --no-user-interaction -b "/dev/disk/by-label/${BASH_REMATCH[1]}" || true
    local _; for _ in 1 2 3 4 5; do [[ -d "$dir" ]] && return 0; sleep 1; done
  fi
  [[ -d "$dir" ]] || log "warning: storage folder $dir is not available (is the partition mounted?)"
}

# Rebuild the dashboard when its source is newer than the last build.
build_dashboard() {
  local fe="$ROOT/frontend" index="$ROOT/frontend/dist/index.html"
  if [[ -f "$index" ]] && [[ -z "$(find "$fe/src" "$fe/public" "$fe/index.html" "$fe/package.json" "$fe/vite.config.ts" -newer "$index" -print -quit)" ]]; then
    return 0
  fi
  log "building the dashboard"
  [[ -d "$fe/node_modules" ]] || (cd "$fe" && npm ci --no-fund --no-audit)
  (cd "$fe" && npm run build --silent) || { log "error: dashboard build failed"; return 1; }
}

port_owner() { ss -ltnpH "sport = :$PORT" 2>/dev/null | head -1; }
active() { systemctl --user is-active --quiet "$1"; }

install_units() {
  mkdir -p "$UNIT_DIR" "$APP_DIR" "$LOG_DIR"
  cat > "$UNIT_DIR/$SVC" <<EOF
[Unit]
Description=Cognibud study companion (backend + dashboard on $URL)
After=graphical-session.target

[Service]
Type=simple
ExecStart=$SELF run
Restart=on-failure
RestartSec=5
# The backend shuts its AI model servers down on SIGTERM; give it time.
KillMode=mixed
TimeoutStopSec=30
StandardOutput=append:$LOG
StandardError=append:$LOG
EOF
  cat > "$UNIT_DIR/$WATCH" <<EOF
[Unit]
Description=Cognibud: start when the Jetson is plugged in
PartOf=graphical-session.target
After=graphical-session.target

[Service]
Type=simple
ExecStart=$SELF watch
Restart=always
RestartSec=10
StandardOutput=append:$LOG
StandardError=append:$LOG

[Install]
WantedBy=graphical-session.target
EOF
  cat > "$APP_DIR/cognibud.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Cognibud
Comment=Attention-aware study companion
Exec=$SELF start
Icon=$ROOT/frontend/public/favicon.svg
Terminal=false
Categories=Education;
EOF
  systemctl --user daemon-reload
}

open_browser() { command -v xdg-open >/dev/null && xdg-open "$URL" >/dev/null 2>&1 & }

notify() { command -v notify-send >/dev/null && notify-send -a Cognibud -i "$ROOT/frontend/public/favicon.svg" "Cognibud" "$1" 2>/dev/null || true; }

wait_ready() {
  local _; for _ in $(seq 1 "${1:-240}"); do
    up "$URL/api/health" 1 && return 0
    active "$SVC" || return 1
    sleep 0.5
  done
  return 1
}

cmd_start() {
  local browser=1; [[ "${1:-}" == "--no-browser" ]] && browser=0
  install_units
  if ! active "$SVC"; then
    if [[ -n "$(port_owner)" ]]; then
      say "error: port $PORT is already used by another program:"; say "  $(port_owner)"
      say "Is the dev stack (scripts/dev.sh) running? Stop it first, or set COGNIBUD_PORT."
      exit 1
    fi
    say "Starting Cognibud (the first start may build the dashboard, ~30 s)…"
    systemctl --user start "$SVC"
  fi
  if wait_ready; then
    cmd_status
    if [[ $browser == 1 ]]; then open_browser; fi
  else
    say "error: Cognibud did not start. Last log lines:"; tail -n 20 "$LOG" 2>/dev/null; exit 1
  fi
}

cmd_stop() {
  if active "$SVC"; then systemctl --user stop "$SVC"; say "Cognibud stopped."; else say "Cognibud is not running."; fi
}

cmd_status() {
  if active "$SVC" && up "$URL/api/health"; then
    say "✓ Cognibud is running:  $URL"
  elif active "$SVC"; then
    say "… Cognibud is starting (or not answering yet)."
  else
    say "✗ Cognibud is not running. Start it with: scripts/cognibud.sh start"
  fi
  if up "$VISION_URL/v1/health"; then say "✓ Jetson camera service: $VISION_URL"; else say "✗ Jetson not reachable at $VISION_URL (plugged in and booted?)"; fi
  if systemctl --user is-enabled --quiet "$WATCH" 2>/dev/null; then
    say "✓ Auto-start when the Jetson is plugged in: on"
  else
    say "  Auto-start when the Jetson is plugged in: off (scripts/cognibud.sh autostart on)"
  fi
}

# Foreground: what the background service runs.
cmd_run() {
  tools
  mount_storage
  build_dashboard
  log "starting the backend on $URL"
  cd "$ROOT/backend"
  exec uv run --no-progress uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --no-access-log
}

# Watches for the Jetson's camera service; when it appears, starts Cognibud and opens the dashboard.
cmd_watch() {
  log "watching for the Jetson at $VISION_URL"
  local was=down now
  while true; do
    if up "$VISION_URL/v1/health"; then now=up; else now=down; fi
    if [[ $was == down && $now == up ]]; then
      log "Jetson connected"
      if active "$SVC"; then
        notify "Jetson connected. Camera monitoring is available."
      else
        systemctl --user start "$SVC" || true
        if wait_ready; then notify "Jetson connected. Cognibud is running."; open_browser
        else notify "Jetson connected, but Cognibud failed to start. See data/logs/cognibud.log."; fi
      fi
    elif [[ $was == up && $now == down ]]; then
      log "Jetson disconnected"
      notify "Jetson disconnected. Study and quiz still work; camera monitoring is paused."
    fi
    was=$now
    sleep 3
  done
}

cmd_autostart() {
  install_units
  case "${1:-}" in
    on)  systemctl --user enable --now "$WATCH" >/dev/null 2>&1
         say "✓ Auto-start is on: plugging in the Jetson starts Cognibud and opens the dashboard."
         say "  It keeps working after a reboot (it starts when you log in)." ;;
    off) systemctl --user disable --now "$WATCH" >/dev/null 2>&1 || true
         say "Auto-start is off. Cognibud itself keeps running until: scripts/cognibud.sh stop" ;;
    *)   say "usage: $0 autostart on|off"; exit 1 ;;
  esac
}

case "${1:-}" in
  start) shift; cmd_start "$@" ;;
  stop) cmd_stop ;;
  restart) cmd_stop; cmd_start "${2:-}" ;;
  status) cmd_status ;;
  open) open_browser; say "$URL" ;;
  logs) tail -n 50 -f "$LOG" ;;
  autostart) cmd_autostart "${2:-}" ;;
  install) install_units; say "✓ Background service files and the app-menu icon are installed." ;;
  run) cmd_run ;;
  watch) cmd_watch ;;
  *) sed -n '2,13p' "$SELF" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
