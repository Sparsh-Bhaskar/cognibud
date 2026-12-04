#!/usr/bin/env bash
# Build an offline install bundle for the Jetson Nano and deploy the vision service.
#
#   scripts/jetson-deploy.sh bundle    # laptop: download aarch64 Python/uv/wheels, build local wheels
#   scripts/jetson-deploy.sh push      # copy bundle + models to the Nano (rsync over SSH)
#   scripts/jetson-deploy.sh install   # on the Nano (via SSH): create venv offline, write run script
#   scripts/jetson-deploy.sh all       # all three
#
# The Nano has no internet, so everything is fetched on the laptop. Nothing is
# installed system-wide on the Nano and nothing goes on its (nearly full) eMMC.
#
# Environment:
#   JETSON_HOST     user@host of the Nano (default: nvidia@192.168.55.1, the USB device-mode link)
#   JETSON_SSH      ssh command without the host (default: "ssh"). Key auth recommended.
#   JETSON_BASE     install dir on the Nano (default: /mnt/jetson_data/cognibud). Must exist and be
#                   writable by the SSH user (one-time: sudo mkdir -p DIR && sudo chown nvidia: DIR).
#   BUNDLE_DIR      laptop bundle dir (default: $COGNIBUD_STORAGE_DIR/jetson-bundle, else data/jetson-bundle)
#   MODELS_SRC      vision models on the laptop (default: $COGNIBUD_STORAGE_DIR/models/vision)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if ! command -v uv >/dev/null; then for d in "$HOME"/.local/opt/uv-*/; do [[ -x "$d/uv" ]] && PATH="$d:$PATH"; done; fi

UV_VERSION="0.13.10"
PY_RELEASE="20261124"
PY_VERSION="3.12.16"
PY_FILE="cpython-${PY_VERSION}+${PY_RELEASE}-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz"
UV_FILE="uv-aarch64-unknown-linux-musl.tar.gz"
# manylinux_2_17 wheels run on the Nano's glibc 2.27.
PLATFORM_TAGS=(--platform manylinux2014_aarch64 --platform manylinux_2_17_aarch64)

# shellcheck disable=SC1091
[[ -f "$ROOT/backend/.env" ]] && STORAGE="$(sed -n 's/^COGNIBUD_STORAGE_DIR=//p' "$ROOT/backend/.env" | tail -1)" || STORAGE=""
BUNDLE_DIR="${BUNDLE_DIR:-${STORAGE:-$ROOT/data}/jetson-bundle}"
MODELS_SRC="${MODELS_SRC:-${STORAGE:-$ROOT/data}/models/vision}"
JETSON_HOST="${JETSON_HOST:-nvidia@192.168.55.1}"
JETSON_SSH="${JETSON_SSH:-ssh}"
JETSON_BASE="${JETSON_BASE:-/mnt/jetson_data/cognibud}"

fetch() {  # url dest — download once (resumable, retried)
  if [[ -s "$2" ]]; then return 0; fi
  curl -fL --retry 5 --retry-all-errors --retry-delay 2 -C - -sS -o "$2.part" "$1"
  mv "$2.part" "$2"
}

bundle() {
  mkdir -p "$BUNDLE_DIR/wheels"
  cd "$BUNDLE_DIR"
  echo "→ uv ${UV_VERSION} (aarch64, static musl)"
  fetch "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/${UV_FILE}" "$UV_FILE"
  fetch "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/${UV_FILE}.sha256" "$UV_FILE.sha256"
  sha256sum -c "$UV_FILE.sha256"

  echo "→ Python ${PY_VERSION} (python-build-standalone, aarch64)"
  fetch "https://github.com/astral-sh/python-build-standalone/releases/download/${PY_RELEASE}/${PY_FILE}" "$PY_FILE"
  fetch "https://github.com/astral-sh/python-build-standalone/releases/download/${PY_RELEASE}/SHA256SUMS" "SHA256SUMS.python"
  grep " ${PY_FILE}\$" SHA256SUMS.python | sha256sum -c -

  echo "→ resolving dependency versions for aarch64 / glibc 2.17+"
  printf 'fastapi>=0.110\nuvicorn>=0.29\npydantic>=2.6,<3\npydantic-settings>=2.2\nnumpy>=1.26\nopencv-contrib-python-headless>=4.8\n' > requirements.in
  uv pip compile requirements.in --python-platform aarch64-manylinux_2_17 --python-version 3.12 \
    --only-binary :all: --no-header --no-annotate -q -o requirements.txt

  echo "→ downloading wheels"
  uv run --no-project --python 3.12 --with pip -q -- python -m pip download -q --disable-pip-version-check \
    --only-binary=:all: "${PLATFORM_TAGS[@]}" --python-version 3.12 --implementation cp --abi cp312 \
    -r requirements.txt -d wheels

  echo "→ building cognibud-contracts and cognibud-vision wheels"
  rm -f wheels/cognibud_*.whl
  uv build -q --wheel "$ROOT/contracts" -o wheels
  uv build -q --wheel "$ROOT/vision" -o wheels

  cat > install-on-nano.sh <<'EOF'
#!/bin/sh
# Runs ON the Nano. Offline install into $BASE (no sudo, nothing outside $BASE).
set -eu
BASE="$1"; B="$BASE/bundle"
export UV_CACHE_DIR="$BASE/.uv-cache" UV_NO_CONFIG=1
mkdir -p "$BASE/bin" "$BASE/python" "$BASE/state" "$BASE/logs"
tar -xzf "$B"/uv-aarch64-unknown-linux-musl.tar.gz -C "$BASE/bin" --strip-components=1
rm -rf "$BASE/python/python"
tar -xzf "$B"/cpython-*-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz -C "$BASE/python"
"$BASE/bin/uv" venv -q --clear --python "$BASE/python/python/bin/python3.12" "$BASE/venv"
"$BASE/bin/uv" pip install -q --python "$BASE/venv/bin/python" --offline --no-index --find-links "$B/wheels" \
  --reinstall-package cognibud-vision --reinstall-package cognibud-contracts "cognibud-vision[camera]"
cat > "$BASE/run-vision.sh" <<RUN
#!/bin/sh
# Start the Cognibud vision service. Settings: $BASE/vision.env
cd "$BASE"
set -a; . "$BASE/vision.env"; set +a
exec "$BASE/venv/bin/python" -m cognibud_vision.main
RUN
chmod +x "$BASE/run-vision.sh"
if [ ! -f "$BASE/vision.env" ]; then
  cat > "$BASE/vision.env" <<ENV
# Cognibud vision service settings (see vision/.env.example in the repo)
COGNIBUD_VISION_HOST=192.168.55.1
COGNIBUD_VISION_PORT=8100
COGNIBUD_VISION_API_TOKEN=CHANGE_ME
COGNIBUD_VISION_SOURCE=camera
COGNIBUD_VISION_CAMERA_DEVICE=0
COGNIBUD_VISION_MODELS_DIR=$BASE/models
COGNIBUD_VISION_STATE_DIR=$BASE/state
ENV
  chmod 600 "$BASE/vision.env"
fi
"$BASE/venv/bin/python" -c "import cv2, numpy, fastapi, cognibud_vision; print('installed: python', __import__('sys').version.split()[0], '| opencv', cv2.__version__, '| numpy', numpy.__version__, '| face module', hasattr(cv2, 'face'))"
du -sh "$BASE/venv" "$BASE/python" | sed 's/^/  size: /'
EOF
  chmod +x install-on-nano.sh
  echo "✓ bundle ready: $BUNDLE_DIR ($(du -sh "$BUNDLE_DIR" | cut -f1))"
}

push() {
  [[ -d "$BUNDLE_DIR/wheels" ]] || { echo "error: no bundle at $BUNDLE_DIR (run: $0 bundle)"; exit 1; }
  [[ -f "$MODELS_SRC/face_detection_yunet_2023mar.onnx" && -f "$MODELS_SRC/lbfmodel.yaml" ]] || { echo "error: vision models missing in $MODELS_SRC"; exit 1; }
  $JETSON_SSH "$JETSON_HOST" "test -w '$JETSON_BASE'" || { echo "error: $JETSON_BASE missing or not writable on the Nano. One-time: sudo mkdir -p $JETSON_BASE && sudo chown \$USER: $JETSON_BASE"; exit 1; }
  echo "→ copying bundle and models to the Nano:$JETSON_BASE"
  rsync -a --delete -e "$JETSON_SSH" --exclude '*.part' --exclude 'SHA256SUMS.python' "$BUNDLE_DIR/" "$JETSON_HOST:$JETSON_BASE/bundle/"
  rsync -a -e "$JETSON_SSH" --exclude SHA256SUMS "$MODELS_SRC/" "$JETSON_HOST:$JETSON_BASE/models/"
}

install() {
  echo "→ installing on the Nano (offline)"
  $JETSON_SSH "$JETSON_HOST" "sh '$JETSON_BASE/bundle/install-on-nano.sh' '$JETSON_BASE'"
}

case "${1:-}" in
  bundle) bundle ;;
  push) push ;;
  install) install ;;
  all) bundle; push; install ;;
  *) sed -n '2,17p' "$0"; exit 1 ;;
esac
