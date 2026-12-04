#!/usr/bin/env bash
# Install Cognibud's laptop side on a (new) Linux x86-64 machine. No sudo needed.
#
#   git clone https://github.com/<you>/cognibud && cd cognibud
#   scripts/install.sh [--storage DIR] [--yes] [--skip-models]
#
#   --storage DIR   put the big files (AI models, uploads, search index) in DIR, e.g. a folder on a
#                   second partition. Default: the project's own data/ folder.
#   --yes           don't ask before downloading (it still prints what it downloads)
#   --skip-models   set up everything except the AI model downloads (~3.4 GB)
#
# What it does (each step is skipped when already done, so it is safe to run again):
#   1. tools: uv (Python manager) and Node.js, into ~/.local/opt (checksums verified)
#   2. backend/.env: storage folder, Jetson address and its access token
#   3. Python + JavaScript packages, and builds the dashboard
#   4. AI models + llama.cpp runtime (checksums verified)
#   5. the background service, app-menu icon and (if you want) auto-start on Jetson plug-in
# Needs: ~16 GB RAM recommended, ~5 GB free disk, curl, tar, xz.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/backend/.env"
OPT="$HOME/.local/opt"
JETSON_HOST="${JETSON_HOST:-nvidia@192.168.55.1}"
JETSON_BASE="${JETSON_BASE:-/mnt/jetson_data/cognibud}"
VISION_URL_DEFAULT="http://${JETSON_HOST#*@}:8100"

UV_VERSION=0.13.10
UV_SHA=bf65ac1a0af10f92c522d91ac096c7c0a39657647b155577e7836c2cbbb4526c
NODE_VERSION=v26.13.1
NODE_SHA=5c063e46bab0fbc1c17cc445d7ff129cbdcd0471be6ed83b6ab864f8143bc864
LLAMA_BUILD=b12948
LLAMA_SHA=27b7dc99d1a8b3a896588328c41c5f16fa67dc9386304162468f2cd6507f70b8
HF=https://huggingface.co
# path under models/ | url | size in bytes | sha256 (empty: size check only)
MODELS=(
  "llm/Qwen3.5-4B-Q4_K_M.gguf|$HF/ggml-org/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-Q4_K_M.gguf|3032091584|217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14"
  "embed/nomic-embed-text-v1.5.Q8_0.gguf|$HF/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.Q8_0.gguf|146146432|3e24342164b3d94991ba9692fdc0dd08e3fd7362e0aacc396a9a5c54a544c3b7"
  "stt/faster-whisper-base.en/model.bin|$HF/Systran/faster-whisper-base.en/resolve/main/model.bin|145216508|2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef"
  "stt/faster-whisper-base.en/config.json|$HF/Systran/faster-whisper-base.en/resolve/main/config.json|2227|"
  "stt/faster-whisper-base.en/tokenizer.json|$HF/Systran/faster-whisper-base.en/resolve/main/tokenizer.json|2128466|"
  "stt/faster-whisper-base.en/vocabulary.txt|$HF/Systran/faster-whisper-base.en/resolve/main/vocabulary.txt|422309|"
  "tts/en_US-lessac-medium.onnx|$HF/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx|63201294|5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f"
  "tts/en_US-lessac-medium.onnx.json|$HF/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json|4885|"
)

STORAGE="" YES=0 SKIP_MODELS=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --storage) STORAGE="${2:?--storage needs a folder}"; shift 2 ;;
    --yes) YES=1; shift ;;
    --skip-models) SKIP_MODELS=1; shift ;;
    *) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
  esac
done

step() { printf '\n== %s\n' "$*"; }
say() { printf '   %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
ask() {  # ask "question" default(y/n)
  [[ $YES == 1 ]] && return 0
  local a; read -r -p "   $1 [$([[ $2 == y ]] && echo Y/n || echo y/N)] " a || true
  a="${a:-$2}"; [[ "$a" =~ ^[Yy] ]]
}
human() { awk -v b="$1" 'BEGIN { if (b >= 1e9) printf "%.1f GB", b/1e9; else printf "%.0f MB", b/1e6 }'; }
size_of() { stat -L -c %s "$1" 2>/dev/null || echo 0; }

# fetch URL DEST SIZE SHA256: resumable download to DEST.part, verified, then moved into place.
fetch() {
  local url="$1" dest="$2" size="$3" sha="${4:-}"
  mkdir -p "$(dirname "$dest")"
  curl -fL --retry 3 --progress-bar -C - -o "$dest.part" "$url" || die "download failed: $url"
  [[ -z "$size" || "$(size_of "$dest.part")" == "$size" ]] || { rm -f "$dest.part"; die "wrong size for $(basename "$dest"); run again to retry"; }
  if [[ -n "$sha" ]]; then
    say "checking $(basename "$dest")…"
    [[ "$(sha256sum "$dest.part" | cut -c1-64)" == "$sha" ]] || { rm -f "$dest.part"; die "checksum mismatch for $(basename "$dest"); run again to retry"; }
  fi
  mv "$dest.part" "$dest"
}

# set_env KEY VALUE: replace "KEY=…" or "# KEY=…" in backend/.env, or append it.
set_env() {
  local k="$1" v="$2" tmp
  tmp="$(mktemp)"
  awk -v k="$k" -v v="$v" '
    !done && ($0 ~ "^"k"=" || $0 ~ "^# *"k"=") { print k"="v; done=1; next }
    { print } END { if (!done) print k"="v }' "$ENV_FILE" > "$tmp"
  cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
}
get_env() { sed -n "s/^$1=//p" "$ENV_FILE" 2>/dev/null | tail -1; }

# --- 0. checks ------------------------------------------------------------------------------------
step "Checking this computer"
[[ "$(uname -s)-$(uname -m)" == "Linux-x86_64" ]] || die "this installer supports Linux on x86-64 only"
for t in curl tar xz sha256sum awk; do command -v "$t" >/dev/null || die "'$t' is missing (install it with your package manager)"; done
mem_gb=$(awk '/MemTotal/ { printf "%d", $2/1e6 }' /proc/meminfo)
say "RAM: ${mem_gb} GB"
(( mem_gb >= 12 )) || say "warning: under 12 GB RAM. The AI model needs ~4 GB; answers may be slow or fail."
command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1 \
  || say "warning: no systemd user session; use scripts/dev.sh instead of scripts/cognibud.sh."

# --- 1. tools -------------------------------------------------------------------------------------
step "Tools (uv and Node.js, in $OPT)"
need_uv=0 need_node=0
command -v uv >/dev/null || [[ -x "$OPT/uv-$UV_VERSION/uv" ]] || need_uv=1
command -v npm >/dev/null || [[ -x "$OPT/node/bin/npm" ]] || need_node=1
if (( need_uv + need_node )); then
  (( need_uv )) && say "uv $UV_VERSION: ~20 MB download, ~45 MB on disk"
  (( need_node )) && say "Node.js $NODE_VERSION: ~30 MB download, ~190 MB on disk"
  ask "Download these?" y || die "stopped; nothing was downloaded"
  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
  if (( need_uv )); then
    fetch "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz" "$tmp/uv.tgz" "" "$UV_SHA"
    mkdir -p "$OPT/uv-$UV_VERSION" && tar -xzf "$tmp/uv.tgz" -C "$OPT/uv-$UV_VERSION" --strip-components=1
  fi
  if (( need_node )); then
    fetch "https://nodejs.org/dist/$NODE_VERSION/node-$NODE_VERSION-linux-x64.tar.xz" "$tmp/node.txz" "" "$NODE_SHA"
    tar -xJf "$tmp/node.txz" -C "$OPT" && ln -sfn "node-$NODE_VERSION-linux-x64" "$OPT/node"
  fi
fi
command -v uv >/dev/null || PATH="$OPT/uv-$UV_VERSION:$PATH"
command -v npm >/dev/null || PATH="$OPT/node/bin:$PATH"
export PATH
say "✓ uv $(uv --version | cut -d' ' -f2), node $(node --version)"

# --- 2. configuration -----------------------------------------------------------------------------
step "Configuration (backend/.env)"
[[ -f "$ENV_FILE" ]] || { cp "$ROOT/backend/.env.example" "$ENV_FILE"; chmod 600 "$ENV_FILE"; say "created backend/.env"; }
if [[ -n "$STORAGE" ]]; then
  "$ROOT/scripts/init-storage.sh" "$STORAGE" | sed 's/^/   /'
  set_env COGNIBUD_STORAGE_DIR "$(realpath -m "$STORAGE")"
fi
STORE="$(get_env COGNIBUD_STORAGE_DIR)"; STORE="${STORE:-$ROOT/data}"
mkdir -p "$STORE/models"
say "big files go to: $STORE"

if [[ "$(get_env COGNIBUD_VISION_URL)" != "$VISION_URL_DEFAULT" ]] && ask "Use the Jetson camera over USB ($VISION_URL_DEFAULT)?" y; then
  set_env COGNIBUD_VISION_URL "$VISION_URL_DEFAULT"
fi
if [[ "$(get_env COGNIBUD_VISION_URL)" == "$VISION_URL_DEFAULT" && -z "$(get_env COGNIBUD_VISION_TOKEN)" && $YES == 0 ]]; then
  say "The Jetson only answers apps that know its access token."
  token=""
  if curl -fs -o /dev/null --max-time 2 "$VISION_URL_DEFAULT/v1/health" && ask "Copy the token from the Jetson now? (asks for the Jetson's password; it isn't saved)" y; then
    token="$(ssh -o ConnectTimeout=5 "$JETSON_HOST" "sed -n 's/^COGNIBUD_VISION_API_TOKEN=//p' '$JETSON_BASE/vision.env'" | tail -1)" || true
  fi
  [[ -n "$token" ]] || read -r -s -p "   Paste the token (Enter to skip and set it later): " token || true
  echo
  if [[ -n "$token" ]]; then set_env COGNIBUD_VISION_TOKEN "$token"; say "✓ token saved in backend/.env (not in git)"; else say "skipped: set COGNIBUD_VISION_TOKEN in backend/.env later"; fi
  unset token
fi

# --- 3. packages + dashboard ----------------------------------------------------------------------
step "Python and JavaScript packages (~400 MB download the first time, ~850 MB on disk)"
(cd "$ROOT/backend" && uv sync --frozen --quiet) || die "Python packages failed to install"
(cd "$ROOT/frontend" && npm ci --no-fund --no-audit --loglevel=error) || die "JavaScript packages failed to install"
say "building the dashboard…"
(cd "$ROOT/frontend" && npm run build --silent >/dev/null) || die "dashboard build failed"
say "✓ packages installed, dashboard built"

# --- 4. models ------------------------------------------------------------------------------------
step "AI models and runtime (in $STORE)"
todo=() total=0
for m in "${MODELS[@]}"; do
  IFS='|' read -r rel url size sha <<< "$m"
  [[ "$(size_of "$STORE/models/$rel")" == "$size" ]] && continue
  todo+=("$m"); total=$((total + size))
done
llama_dir="$STORE/runtime/llama.cpp-$LLAMA_BUILD"
need_llama=0; [[ -x "$llama_dir/llama-$LLAMA_BUILD/llama-server" ]] || { need_llama=1; total=$((total + 23752053)); }
if (( ${#todo[@]} == 0 && need_llama == 0 )); then
  say "✓ all models present"
elif (( SKIP_MODELS )); then
  say "skipped (--skip-models): $(human $total) still to download. Run this script again later."
else
  for m in "${todo[@]}"; do IFS='|' read -r rel url size sha <<< "$m"; say "$(printf '%-48s %s' "$rel" "$(human "$size")")"; done
  (( need_llama )) && say "$(printf '%-48s %s' "runtime/llama.cpp-$LLAMA_BUILD (CPU build)" "24 MB")"
  free=$(df -B1 --output=avail "$STORE" | tail -1)
  say "total: $(human $total) (free there: $(human "$free"))"
  (( free > total + 500000000 )) || die "not enough free space in $STORE"
  if ask "Download them now?" y; then
    for m in "${todo[@]}"; do
      IFS='|' read -r rel url size sha <<< "$m"; say "↓ $rel"
      fetch "$url" "$STORE/models/$rel" "$size" "$sha"
    done
    if (( need_llama )); then
      say "↓ llama.cpp $LLAMA_BUILD"
      fetch "https://github.com/ggml-org/llama.cpp/releases/download/$LLAMA_BUILD/llama-$LLAMA_BUILD-bin-ubuntu-x64.tar.gz" "$STORE/runtime/llama-$LLAMA_BUILD.tar.gz" 23752053 "$LLAMA_SHA"
      mkdir -p "$llama_dir" && tar -xzf "$STORE/runtime/llama-$LLAMA_BUILD.tar.gz" -C "$llama_dir" && rm -f "$STORE/runtime/llama-$LLAMA_BUILD.tar.gz"
    fi
    say "✓ models ready"
  else
    say "skipped. Study, Quiz and Voice stay offline until you run this script again."
  fi
fi

# --- 5. background service ------------------------------------------------------------------------
step "Background service and app-menu icon"
if systemctl --user show-environment >/dev/null 2>&1; then
  "$ROOT/scripts/cognibud.sh" install | sed 's/^/   /'
  if ask "Start Cognibud automatically when the Jetson is plugged in?" y; then
    "$ROOT/scripts/cognibud.sh" autostart on | sed 's/^/   /'
  fi
fi

step "Done"
say "Start:   scripts/cognibud.sh start      (or 'Cognibud' in the app menu)"
say "Status:  scripts/cognibud.sh status"
say "Guide:   docs/PROJECT-GUIDE.md"
