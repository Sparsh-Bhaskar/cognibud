#!/usr/bin/env python3
"""Replay a guided-test recording through the *current* scoring logic.

Rebuilds each recorded sample's signal (face, eye openness, head pose, phone
detector result) and re-runs pose/notes/phone rules + the EngagementEngine, so
threshold changes can be checked against real labelled data without a new test.

Approximations: eye openness is the recorded (already aggregated) value, and the
phone detector result repeated in consecutive samples is treated as fresh.

Usage (from the repo root):
  vision/.venv/bin/python scripts/replay-test.py <test-*.jsonl> [--screen-yaw Y --screen-pitch P --notes-pitch N]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "vision"), str(ROOT / "contracts")]

from cognibud_contracts import Calibration, EyeRefs, VisionConfig  # noqa: E402
from cognibud_vision.engagement import EngagementEngine  # noqa: E402
from cognibud_vision.metrics.gaze import angle_diff, gaze_score  # noqa: E402
from cognibud_vision.sources.base import RawSignal  # noqa: E402
from cognibud_vision.sources.camera import is_notes_pose, phone_hit  # noqa: E402

# Same expectations as the guided test on the Attention page.
EXPECTED = {
    "screen": {"focused"}, "screen_2": {"focused", "decreasing"}, "screen_3": {"focused", "decreasing"},
    "screen_4": {"focused", "decreasing"}, "reading": {"focused", "decreasing"}, "writing": {"focused", "decreasing"},
    "turned_left": {"low", "distracted", "decreasing"}, "turned_right": {"low", "distracted", "decreasing"},
    "phone": {"distracted", "low", "decreasing"}, "eyes_closed": {"low", "decreasing"}, "away": {"away", "low"},
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--screen-yaw", type=float, default=0.0)
    ap.add_argument("--screen-pitch", type=float, default=0.0)
    ap.add_argument("--notes-pitch", type=float, default=None)
    ap.add_argument("--config", default="{}", help="JSON overrides for VisionConfig")
    args = ap.parse_args()

    cfg = VisionConfig(**json.loads(args.config))
    notes = EyeRefs(ear=0.3, pitch_deg=args.notes_pitch, yaw_deg=args.screen_yaw) if args.notes_pitch is not None else None
    cal = Calibration(ear_open=0.3, yaw_deg=args.screen_yaw, pitch_deg=args.screen_pitch, notes=notes, version=3,
                      steps_done=["screen"] + (["notes"] if notes else []))
    rows = [json.loads(line) for line in open(args.file)]
    samples = [r for r in rows if r.get("type") == "sample"]
    eng = EngagementEngine(cfg)
    last_hit = None
    out = defaultdict(list)
    for r in samples:
        t = datetime.fromisoformat(r["ts"].replace("Z", "+00:00")).timestamp()
        face = r["face_present"]
        yaw, pitch = r.get("head_yaw_deg"), r.get("head_pitch_deg")
        gaze = notes_pose = pitch_rel = None
        if face:
            if yaw is None or pitch is None:
                gaze, notes_pose = 0.0, False  # profile view
            else:
                gaze = gaze_score(yaw, pitch, cal.yaw_deg, cal.pitch_deg, cfg.yaw_tolerance_deg,
                                  cfg.pitch_tolerance_deg, cfg.gaze_falloff_deg)
                notes_pose = is_notes_pose(yaw, pitch, cal, cfg)
                pitch_rel = angle_diff(pitch, cal.pitch_deg)
        dbg = r.get("debug") or {}
        if "phone_score" in dbg and phone_hit(dbg["phone_score"], dbg.get("phone_dy"), cfg):
            last_hit = t
        phone = last_hit is not None and t - last_hit <= cfg.phone_hold_seconds
        sig = RawSignal(face_present=face, eye_openness=r.get("eye_openness") if face else None,
                        gaze_on_screen=gaze, notes_pose=bool(notes_pose), pitch_rel_deg=pitch_rel,
                        head_yaw_deg=yaw, head_pitch_deg=pitch, phone_visible=phone)
        s = eng.update(sig, t)
        out[r["label"]].append((s.state.value, s.activity.value))

    print(f"{'phase':13} {'n':>4}  {'ok':>4}  states / activities")
    for label, v in out.items():
        n = len(v)
        st, ac = Counter(x[0] for x in v), Counter(x[1] for x in v)
        exp = EXPECTED.get(label)
        ok = f"{100 * sum(st[k] for k in exp) / n:3.0f}%" if exp else "   -"
        fmt = lambda c: ", ".join(f"{k} {100 * x / n:.0f}%" for k, x in c.most_common(4))  # noqa: E731
        print(f"{label:13} {n:4d}  {ok}  {fmt(st)}  |  {fmt(ac)}")


if __name__ == "__main__":
    main()
