#!/usr/bin/env python3
"""Record every engagement sample from the vision service to a JSONL file.

    python3 scripts/record-engagement.py [--minutes 15] [--out FILE]

Stdlib only. Reads COGNIBUD_VISION_URL / COGNIBUD_VISION_TOKEN / COGNIBUD_STORAGE_DIR
from backend/.env. Default output: <storage>/recordings/engagement-<laptop time>.jsonl

Waits for monitoring to be started (e.g. from the dashboard), then fetches samples
with /v1/engagement/recent?after_seq=N so none are missed. Each line is
  {"type": "sample", "received_at": <laptop UTC>, ...EngagementSample}
plus a {"type": "status", ...} line every 5 s (calibration, fps, ...).
Only numbers are recorded, never images. Stop with Ctrl+C.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_env(path: Path) -> dict:
    env = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def main() -> int:
    env = read_env(ROOT / "backend" / ".env")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--minutes", type=float, default=15.0, help="stop after this long (default 15)")
    ap.add_argument("--out", type=Path, help="output .jsonl file")
    ap.add_argument("--url", default=env.get("COGNIBUD_VISION_URL", "http://127.0.0.1:8100"))
    args = ap.parse_args()

    token = env.get("COGNIBUD_VISION_TOKEN", "")
    storage = Path(env.get("COGNIBUD_STORAGE_DIR") or ROOT / "data")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = args.out or storage / "recordings" / f"engagement-{stamp}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    base = args.url.rstrip("/") + "/v1"

    def get(path: str):
        req = urllib.request.Request(base + path, headers={"X-Cognibud-Token": token} if token else {})
        with urllib.request.urlopen(req, timeout=5) as r:
            return None if r.status == 204 else json.load(r)

    stop = False

    def _stop(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    deadline = time.time() + args.minutes * 60
    session_key = None
    last_seq = -1
    n = 0
    last_status = 0.0
    print(f"recording to {out}", flush=True)
    with out.open("a", buffering=1) as f:
        while not stop and time.time() < deadline:
            now_iso = datetime.now(timezone.utc).isoformat()
            try:
                st = get("/status")
            except (urllib.error.URLError, OSError) as exc:
                f.write(json.dumps({"type": "error", "received_at": now_iso, "error": str(exc)}) + "\n")
                time.sleep(2)
                continue
            if time.time() - last_status > 5:
                f.write(json.dumps({"type": "status", "received_at": now_iso, **st}) + "\n")
                last_status = time.time()
            if st.get("monitor") != "running":
                time.sleep(0.5)
                continue
            key = (st.get("session_id"), st.get("started_at"))
            if key != session_key:  # monitoring (re)started: seq numbers reset
                session_key, last_seq = key, -1
                print(f"monitoring session {key[0]} started", flush=True)
            for s in get(f"/engagement/recent?after_seq={last_seq}&limit=600") or []:
                f.write(json.dumps({"type": "sample", "received_at": now_iso, **s}) + "\n")
                last_seq = max(last_seq, s["seq"])
                n += 1
            time.sleep(1.0)
    print(f"stopped: {n} samples in {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
