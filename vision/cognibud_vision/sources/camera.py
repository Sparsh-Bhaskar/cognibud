"""USB (UVC) camera source for the Jetson Nano. OpenCV only (no MediaPipe).

Per frame (worker thread, ~15 fps on the Nano):
  capture 640×480 MJPEG → downscale → YuNet face detection (+5 keypoints)
  → head yaw/pitch from the keypoints (robust to head turns)
  → personal eye open/closed model on HOG eye patches → eye openness
  → LBF 68 landmarks → EAR (reported, as in the spec; not used for decisions
    because it barely changes when this webcam's LBF eyes close)
  → blink detector (hysteresis) · gaze-on-screen score · notes-pose flag

Phone detector (separate thread, ~1 Hz): NanoDet, alternating between the full
frame and a zoomed region around the face and hands (where a phone in use is).

Calibration (screen → closed → notes) trains the personal eye model and sets
the screen and notes head poses.

Privacy: frames and eye patches exist only in memory. Only the most recent
frame is held (for the phone detector) and it is overwritten continuously.
Persisted: calibration numbers and the eye model's weights — never images.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from cognibud_contracts import Calibration, EyeRefs, VisionConfig

from cognibud_vision.metrics.blink import BlinkDetector
from cognibud_vision.metrics.ear import eye_openness, mean_ear, median
from cognibud_vision.metrics.eyestate import EyeStateModel, eye_patches, train
from cognibud_vision.metrics.gaze import angle_diff, gaze_score
from cognibud_vision.metrics.keypoint_pose import keypoint_pose
from cognibud_vision.sources.base import RawSignal

log = logging.getLogger(__name__)

YUNET_FILE = "face_detection_yunet_2023mar.onnx"
LBF_FILE = "lbfmodel.yaml"
NANODET_FILE = "object_detection_nanodet_2022nov.onnx"
CALIBRATION_VERSION = 3
DEFAULT_CALIBRATION = Calibration(ear_open=0.30, yaw_deg=0.0, pitch_deg=0.0, source="default", version=CALIBRATION_VERSION)
STEPS = ["screen", "closed", "notes"]


@dataclass
class FrameResult:
    t: float
    face: bool
    ear: Optional[float] = None
    yaw: Optional[float] = None
    pitch: Optional[float] = None
    openness: Optional[float] = None
    gaze: Optional[float] = None
    notes: bool = False
    pitch_rel: Optional[float] = None
    blink: bool = False
    feats: Any = None  # eye HOG features; only kept while calibrating


def is_notes_pose(yaw: float, pitch: float, cal: Calibration, cfg: VisionConfig) -> bool:
    """Head tilted down towards the desk. Notes often lie to one side, so a wide yaw
    range is allowed while looking down; a sideways turn with the head level is not notes."""
    if not cfg.notes_zone_enabled:
        return False
    dyaw = abs(angle_diff(yaw, cal.yaw_deg))
    dp = angle_diff(pitch, cal.pitch_deg)
    # Clearly looking down (writing to the side: yaw up to ±75° in test #3) allows a wider turn;
    # sideways turns away from the desk kept the head level or raised (pitch ≤ 0 vs screen).
    yaw_limit = cfg.notes_yaw_tolerance_deg + (30 if dp >= 10 else 0)
    if dyaw > yaw_limit:
        return False
    if cal.notes is not None and cal.notes.pitch_deg is not None:
        p_n = angle_diff(cal.notes.pitch_deg, cal.pitch_deg)
        if p_n >= 2 * cfg.notes_pitch_min_deg:  # calibrated notes pose clearly below the screen pose
            return 0.5 * p_n <= dp <= p_n + 20
    return cfg.notes_pitch_min_deg <= dp <= cfg.notes_pitch_max_deg


def phone_hit(score: float, dy: Optional[float], cfg: VisionConfig) -> bool:
    """Does one detector result count as a phone in use?

    Labelled test: false detections (score 0.31-0.42) sat beside the head at eye
    level (dy ~ -0.1); a phone in use was below the face (dy 0.2-0.75, score 0.4-0.52).
    ``dy`` = vertical offset of the phone centre from the face centre, in face heights.
    """
    if score >= cfg.phone_score_anywhere:
        return True
    if score < cfg.phone_score_threshold:
        return False
    return dy is None or dy >= cfg.phone_min_below_face


def aggregate(frames: List[FrameResult], phone: Optional[Tuple[bool, float]] = None) -> RawSignal:
    """Combine the frames of one sampling interval into a single signal."""
    faced = [f for f in frames if f.face]
    blinks = sum(1 for f in frames if f.blink)
    debug: Dict[str, float] = {"frames": float(len(frames))}
    if phone is not None:
        debug["phone_score"] = phone[1]
    phone_visible = phone[0] if phone is not None else None
    if len(faced) * 2 < len(frames):  # face in fewer than half the frames
        return RawSignal(face_present=False, phone_visible=phone_visible, debug=debug)

    def mean(xs: List[Optional[float]]) -> Optional[float]:
        vals = [x for x in xs if x is not None]
        return sum(vals) / len(vals) if vals else None

    return RawSignal(
        face_present=True,
        eye_openness=mean([f.openness for f in faced]),
        gaze_on_screen=mean([f.gaze for f in faced]),
        blink=blinks > 0,
        blinks=blinks,
        ear=mean([f.ear for f in faced]),
        head_yaw_deg=mean([f.yaw for f in faced]),
        head_pitch_deg=mean([f.pitch for f in faced]),
        notes_pose=sum(f.notes for f in faced) * 2 >= len(faced),
        pitch_rel_deg=mean([f.pitch_rel for f in faced]),
        phone_visible=phone_visible,
        debug=debug,
    )


def phone_crop_box(face: Tuple[float, float, float, float], w: int, h: int) -> Optional[Tuple[int, int, int, int]]:
    """Region around the face and hands where a phone in use usually is."""
    fx, fy, fw, fh = face
    x0, x1 = int(max(0, fx - 1.5 * fw)), int(min(w, fx + 2.5 * fw))
    y0, y1 = int(max(0, fy - 0.3 * fh)), int(min(h, fy + 3.5 * fh))
    if x1 - x0 < 64 or y1 - y0 < 64:
        return None
    return x0, y0, x1, y1


class CameraSource:
    name = "camera"

    def __init__(
        self,
        device: str = "0",
        width: int = 640,
        height: int = 480,
        fourcc: str = "MJPG",
        fps: int = 30,
        detect_width: int = 320,
        models_dir: Path = Path("models"),
        state_dir: Optional[Path] = None,
        face_score_threshold: float = 0.7,
        config: Optional[VisionConfig] = None,
    ) -> None:
        self.device = device
        self.width, self.height, self.fourcc, self.fps = width, height, fourcc, fps
        self.detect_width = detect_width
        self.models_dir = Path(models_dir)
        self.state_dir = Path(state_dir) if state_dir else None
        self.face_score_threshold = face_score_threshold
        self.config = config or VisionConfig()

        self._cv2: Any = None
        self._np: Any = None
        self._cap: Any = None
        self._detector: Any = None
        self._facemark: Any = None
        self._nanodet: Any = None
        self._thread: Optional[threading.Thread] = None
        self._phone_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._cond = threading.Condition()
        self._frames: List[FrameResult] = []
        self._calib_buffer: Optional[List[FrameResult]] = None
        self._step_feats: Dict[str, List[Any]] = {}
        self._latest_frame: Any = None  # most recent frame only, for the phone detector
        self._last_face_box: Optional[Tuple[float, float, float, float]] = None
        self._phone: Optional[Tuple[float, bool, float]] = None  # (t, visible, score)
        self._phone_geom: Dict[str, float] = {}
        self._phone_last_hit: Optional[float] = None
        self._calibration, self._eye_model = self._load_state()
        self._blink = self._new_blink()
        self._error: Optional[str] = None
        self._last_frame_t: Optional[float] = None
        self._stats: Dict[str, Any] = {"frames": 0, "faces": 0}
        self._fps_ema: Optional[float] = None

    def _new_blink(self) -> BlinkDetector:
        c = self.config
        return BlinkDetector(c.blink_shut_openness, c.blink_open_openness, c.blink_max_seconds)

    # --- lifecycle --------------------------------------------------------------------
    @property
    def ready(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and self._error is None

    @property
    def detail(self) -> Optional[str]:
        if self._error:
            return self._error
        if not self.ready:
            return f"camera {self.device} closed"
        return f"camera {self.device} {self._stats.get('resolution', '')} · {self._stats.get('analysis_fps', '–')} fps analysed"

    def open(self) -> None:
        import cv2  # lazy: mock-only installs don't need OpenCV
        import numpy as np

        self._cv2, self._np = cv2, np
        yunet, lbf = self.models_dir / YUNET_FILE, self.models_dir / LBF_FILE
        for p in (yunet, lbf):
            if not p.is_file():
                raise FileNotFoundError(f"model file missing: {p}")

        t0 = time.monotonic()
        dev: Any = int(self.device) if self.device.isdigit() else self.device
        cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
        if not cap.isOpened():
            raise RuntimeError(f"cannot open camera {self.device!r} (plugged in? permission to /dev/video*?)")
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*self.fourcc))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        cap.set(cv2.CAP_PROP_FPS, self.fps)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # always analyse a fresh frame
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.release()
            raise RuntimeError(f"camera {self.device!r} opened but returned no frame")
        h, w = frame.shape[:2]
        self.width, self.height = w, h
        dh = int(round(h * self.detect_width / w))

        if self._detector is None:
            self._detector = cv2.FaceDetectorYN.create(str(yunet), "", (self.detect_width, dh), self.face_score_threshold, 0.3, 20)
        else:
            self._detector.setInputSize((self.detect_width, dh))
        if self._facemark is None:
            fm = cv2.face.createFacemarkLBF()
            fm.loadModel(str(lbf))  # ~54 MB; slow on the Nano, so kept loaded across restarts
            self._facemark = fm
        if self._nanodet is None and (self.models_dir / NANODET_FILE).is_file():
            from cognibud_vision.detectors.objects import NanoDet

            self._nanodet = NanoDet(self.models_dir / NANODET_FILE, score_threshold=0.15)

        self._cap = cap
        self._error = None
        self._stop.clear()
        self._blink = self._new_blink()
        self._phone = None
        self._phone_last_hit = None
        with self._cond:
            self._frames = []
        self._stats = {
            "frames": 0, "faces": 0, "resolution": f"{w}x{h}", "detect_size": f"{self.detect_width}x{dh}",
            "open_seconds": round(time.monotonic() - t0, 2), "phone_detector": self._nanodet is not None,
            "eye_model": self._eye_model is not None,
        }
        self._fps_ema = None
        self._last_frame_t = time.monotonic()
        self._thread = threading.Thread(target=self._worker, name="camera-worker", daemon=True)
        self._thread.start()
        if self._nanodet is not None:
            self._phone_thread = threading.Thread(target=self._phone_worker, name="phone-detector", daemon=True)
            self._phone_thread.start()
        log.info("camera %s opened at %dx%d (%.1fs, phone detector: %s, eye model: %s)", self.device, w, h,
                 self._stats["open_seconds"], self._nanodet is not None, self._eye_model is not None)

    def close(self) -> None:
        self._stop.set()
        for t in (self._thread, self._phone_thread):
            if t is not None:
                t.join(timeout=5)
        self._thread = self._phone_thread = None
        if self._cap is not None:
            self._cap.release()
            self._cap = None
        self._latest_frame = None
        with self._cond:
            self._cond.notify_all()

    # --- per-frame analysis (worker thread) ------------------------------------------------
    def _analyse(self, frame: Any, now: float) -> FrameResult:
        cv2, np = self._cv2, self._np
        h, w = frame.shape[:2]
        dw = self.detect_width
        dh = int(round(h * dw / w))
        t0 = time.perf_counter()
        small = cv2.resize(frame, (dw, dh), interpolation=cv2.INTER_AREA)
        _, faces = self._detector.detect(small)
        t1 = time.perf_counter()
        self._stats["detect_ms"] = round((t1 - t0) * 1000, 1)
        if faces is None or len(faces) == 0:
            self._blink.update(None, now)
            return FrameResult(t=now, face=False)

        best = max(faces, key=lambda f: f[2] * f[3])
        scale = w / dw
        x, y, bw, bh = (float(v) * scale for v in best[:4])
        self._last_face_box = (x, y, bw, bh)
        kps = [float(v) * scale for v in best[4:14]]
        cfg, cal = self.config, self._calibration
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # Head pose from detector keypoints.
        yaw = pitch = pitch_rel = None
        gaze: Optional[float] = 0.0  # no usable keypoints = profile view (eyes overlap): not facing the screen
        notes = False
        feats = None
        pose = keypoint_pose(kps)
        if pose is not None:
            yaw, pitch, (eye_l, eye_r) = pose
            gaze = gaze_score(yaw, pitch, cal.yaw_deg, cal.pitch_deg, cfg.yaw_tolerance_deg,
                              cfg.pitch_tolerance_deg, cfg.gaze_falloff_deg)
            notes = is_notes_pose(yaw, pitch, cal, cfg)
            pitch_rel = angle_diff(pitch, cal.pitch_deg)
            feats = eye_patches(gray, eye_l, eye_r, cv2)

        # EAR from LBF (reported; spec metric).
        side = max(bw, bh)
        cx, cy = x + bw / 2, y + bh / 2
        box = np.array([[max(0.0, cx - side / 2), max(0.0, cy - side / 2), side, side]], dtype=np.float32)
        ok, landmarks = self._facemark.fit(gray, box)
        ear = mean_ear(np.asarray(landmarks[0]).reshape(-1, 2)) if ok and landmarks else None
        t2 = time.perf_counter()
        self._stats["landmarks_ms"] = round((t2 - t1) * 1000, 1)

        # Eye openness: personal model when trained and the face is roughly frontal.
        openness = None
        frontal = yaw is not None and abs(angle_diff(yaw, cal.yaw_deg)) <= cfg.yaw_tolerance_deg + 15
        if self._eye_model is not None and feats is not None and frontal:
            openness = self._eye_model.proba_open(feats)
        elif self._eye_model is None and ear is not None:
            openness = eye_openness(ear, cal.ear_open, cfg.eye_closed_fraction)  # rough fallback
        blink = self._blink.update(openness, now)
        self._stats["eyes_ms"] = round((time.perf_counter() - t2) * 1000, 1)
        return FrameResult(t=now, face=True, ear=ear, yaw=yaw, pitch=pitch, openness=openness, gaze=gaze,
                           notes=notes, pitch_rel=pitch_rel, blink=blink, feats=feats)

    def _worker(self) -> None:
        try:
            while not self._stop.is_set():
                ok, frame = self._cap.read()
                now = time.monotonic()
                if not ok or frame is None:
                    if now - (self._last_frame_t or now) > 3.0:
                        raise RuntimeError("camera stopped delivering frames (unplugged?)")
                    time.sleep(0.05)
                    continue
                self._latest_frame = frame  # overwritten every frame; never stored
                result = self._analyse(frame, now)
                dt = now - (self._last_frame_t or now)
                self._last_frame_t = now
                if dt > 0:
                    self._fps_ema = 1 / dt if self._fps_ema is None else 0.9 * self._fps_ema + 0.1 / dt
                self._stats["frames"] += 1
                self._stats["faces"] += int(result.face)
                self._stats["analysis_fps"] = round(self._fps_ema or 0.0, 1)
                with self._cond:
                    if self._calib_buffer is not None:
                        self._calib_buffer.append(result)
                    else:
                        result.feats = None  # eye features are only kept while calibrating
                    self._frames.append(result)
                    self._cond.notify_all()
        except Exception as exc:
            self._error = f"camera worker failed: {exc}"
            log.exception("camera worker crashed")
            with self._cond:
                self._cond.notify_all()

    def _phone_worker(self) -> None:
        from cognibud_vision.detectors.objects import COCO_CELL_PHONE

        use_crop = True
        while not self._stop.is_set():
            cfg = self.config
            frame, face = self._latest_frame, self._last_face_box
            if not cfg.phone_detection_enabled or frame is None:
                self._stop.wait(cfg.phone_check_seconds)
                continue
            h, w = frame.shape[:2]
            crop = phone_crop_box(face, w, h) if (use_crop and face is not None) else None
            ox, oy = (crop[0], crop[1]) if crop else (0, 0)
            img = frame[crop[1]:crop[3], crop[0]:crop[2]] if crop else frame
            use_crop = not use_crop  # alternate zoomed region / full frame
            t0 = time.perf_counter()
            try:
                dets = self._nanodet.detect(img)
            except Exception as exc:  # never let the detector take the face pipeline down
                log.warning("phone detector failed: %s", exc)
                self._stop.wait(5)
                continue
            del frame, img
            elapsed = time.perf_counter() - t0
            phones = [d for d in dets if d.class_id == COCO_CELL_PHONE]
            best = max(phones, key=lambda d: d.score, default=None)
            score = best.score if best else 0.0
            geom: Dict[str, float] = {"phone_crop": 1.0 if crop else 0.0}
            dy = None
            if best is not None and face is not None:
                fx, fy, fw, fh = face
                px, py = ox + (best.box[0] + best.box[2]) / 2, oy + (best.box[1] + best.box[3]) / 2
                dy = (py - (fy + fh / 2)) / fh
                geom.update({"phone_dx": (px - (fx + fw / 2)) / fw, "phone_dy": dy})
            now = time.monotonic()
            hit = best is not None and phone_hit(score, dy, cfg)
            if hit:
                self._phone_last_hit = now
            # The detector misses a held phone in some checks: keep it "in view" for a short hold.
            visible = self._phone_last_hit is not None and now - self._phone_last_hit <= cfg.phone_hold_seconds
            geom["phone_hit"] = 1.0 if hit else 0.0
            self._phone_geom = geom
            self._phone = (now, visible, score)
            self._stats["phone_ms"] = round(elapsed * 1000)
            self._stop.wait(max(0.0, cfg.phone_check_seconds - elapsed))

    # --- consumer side -------------------------------------------------------------------------
    def _fresh_phone(self) -> Optional[Tuple[bool, float]]:
        p = self._phone
        if p is None or not self.config.phone_detection_enabled:
            return None
        t, visible, score = p
        max_age = 3 * self.config.phone_check_seconds + 1.0
        return (visible, score) if time.monotonic() - t <= max_age else None

    def read(self) -> RawSignal:
        deadline = time.monotonic() + 2.0
        with self._cond:
            while not self._frames and self._error is None and time.monotonic() < deadline:
                self._cond.wait(timeout=0.1)
            frames, self._frames = self._frames, []
        if self._error:
            raise RuntimeError(self._error)
        if not frames:
            raise RuntimeError("no camera frames analysed in 2 s")
        phone = self._fresh_phone()
        signal = aggregate(frames, phone)
        if phone is not None:
            signal.debug.update(self._phone_geom)
        return signal

    # --- configuration & calibration -------------------------------------------------------------
    def apply_config(self, config: VisionConfig) -> None:
        self.config = config
        self._blink.shut_below = config.blink_shut_openness
        self._blink.open_above = config.blink_open_openness
        self._blink.max_seconds = config.blink_max_seconds

    @property
    def calibration(self) -> Calibration:
        return self._calibration

    @property
    def calibrated(self) -> bool:
        return self._calibration.source == "calibrated" and "screen" in self._calibration.steps_done

    def calibrate(self, step: str = "screen", seconds: float = 5.0) -> Calibration:
        if not self.ready:
            raise RuntimeError("monitoring is not running")
        if step not in STEPS:
            raise ValueError(f"unknown calibration step {step!r}")
        if step != "screen" and not self.calibrated:
            raise ValueError("do the 'screen' step first")
        with self._cond:
            self._calib_buffer = []
        time.sleep(seconds)
        with self._cond:
            frames, self._calib_buffer = self._calib_buffer or [], None
        faced = [f for f in frames if f.face and f.yaw is not None]
        if not frames or len(faced) < max(5, 0.6 * len(frames)):
            raise ValueError(
                f"face visible in only {len(faced)}/{len(frames)} frames; keep your face in view of the camera"
            )
        ears = sorted(f.ear for f in faced if f.ear is not None) or [self._calibration.ear_open]
        refs = EyeRefs(
            ear=round(ears[int(len(ears) * (0.5 if step == "closed" else 0.6))], 4),
            pitch_deg=round(median([f.pitch for f in faced]), 2),
            yaw_deg=round(median([f.yaw for f in faced]), 2),
            samples=len(faced),
        )
        self._step_feats[step] = [f.feats for f in faced if f.feats is not None]

        if step == "screen":
            prev = self._calibration if self.calibrated else None
            cal = Calibration(ear_open=refs.ear, yaw_deg=refs.yaw_deg or 0.0, pitch_deg=refs.pitch_deg or 0.0,
                              samples=refs.samples, screen=refs,
                              closed=prev.closed if prev else None, notes=prev.notes if prev else None,
                              steps_done=[s for s in (prev.steps_done if prev else []) if s != "screen"],
                              eye_model_accuracy=prev.eye_model_accuracy if prev else None)
        else:
            cal = self._calibration.model_copy(deep=True)
            setattr(cal, step, refs)
        cal.steps_done = sorted(set(cal.steps_done) | {step}, key=STEPS.index)
        cal.created_at = datetime.now(timezone.utc)
        cal.source = "calibrated"
        cal.version = CALIBRATION_VERSION

        # (Re)train the personal eye model whenever open and closed examples are available.
        open_feats = self._step_feats.get("screen", []) + self._step_feats.get("notes", [])
        closed_feats = self._step_feats.get("closed", [])
        if self._step_feats.get("screen") and closed_feats:
            try:
                model = train(open_feats, closed_feats)
                self._eye_model = model
                cal.eye_model_accuracy = round(model.cv_accuracy, 3)
                if self.state_dir:
                    model.save(self.state_dir / "eye_model.json")
            except ValueError as exc:
                log.warning("eye model not trained: %s", exc)
        cal.warnings = calibration_warnings(cal, self._eye_model is not None)
        self._calibration = cal
        self._save_calibration(cal)
        self._stats["eye_model"] = self._eye_model is not None
        return cal

    def _load_state(self) -> Tuple[Calibration, Optional[EyeStateModel]]:
        if not self.state_dir:
            return DEFAULT_CALIBRATION.model_copy(deep=True), None
        p = self.state_dir / "calibration.json"
        cal = None
        if p.is_file():
            try:
                cal = Calibration.model_validate_json(p.read_text())
            except Exception:
                log.warning("ignoring unreadable calibration file %s", p)
        model = EyeStateModel.load(self.state_dir / "eye_model.json")
        if cal is None or cal.version < CALIBRATION_VERSION:
            outdated = cal is not None
            cal = DEFAULT_CALIBRATION.model_copy(deep=True)
            cal.warnings = (["Your calibration is from an older version. Please redo all three steps."]
                            if outdated else []) + calibration_warnings(cal, False)
            return cal, None
        cal.warnings = calibration_warnings(cal, model is not None)
        return cal, model

    def _save_calibration(self, cal: Calibration) -> None:
        if self.state_dir:
            p = self.state_dir / "calibration.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(json.loads(cal.model_dump_json()), indent=2))

    def stats(self) -> Dict[str, Any]:
        s = dict(self._stats)
        p = self._fresh_phone()
        if p is not None:
            s["phone_score"] = round(p[1], 3)
        return s


def calibration_warnings(cal: Calibration, has_eye_model: bool) -> List[str]:
    """Plain-language problems with the calibration that would hurt accuracy."""
    w: List[str] = []
    done = set(cal.steps_done)
    if "screen" not in done:
        w.append("Not calibrated: do step 1 (look at the screen) first.")
    if "closed" not in done:
        w.append("Eyes-closed step not done: closed eyes can't be detected reliably yet.")
    elif not has_eye_model:
        w.append("The eye model could not be trained: redo the eyes-closed step.")
    elif cal.eye_model_accuracy is not None and cal.eye_model_accuracy < 0.9:
        w.append(f"The eye model is only {cal.eye_model_accuracy:.0%} accurate on your calibration: redo the steps "
                 "with steady lighting on your face, eyes fully closed in step 2.")
    if "notes" not in done:
        w.append("Notes step not done: looking down at notes may be mistaken for closed eyes.")
    s, n = cal.screen, cal.notes
    if s and n and n.pitch_deg is not None and s.pitch_deg is not None and n.pitch_deg - s.pitch_deg < 4:
        w.append("Your head barely moved between the screen and notes steps; reading notes will be treated like "
                 "looking at the screen (fine for the score).")
    return w
