import math

import cv2
import numpy as np
import pytest

from cognibud_contracts import Calibration, EyeRefs, VisionConfig

from cognibud_vision.metrics import BlinkDetector, eye_aspect_ratio, eye_openness, gaze_score, mean_ear
from cognibud_vision.metrics.eyestate import EyeStateModel, eye_patches, train
from cognibud_vision.metrics.keypoint_pose import keypoint_pose
from cognibud_vision.metrics.gaze import angle_diff
from cognibud_vision.metrics.head_pose import LANDMARK_IDX, MODEL_POINTS, camera_matrix, head_pose
from cognibud_vision.sources.camera import (FrameResult, aggregate, calibration_warnings, is_notes_pose, phone_crop_box,
                                            phone_hit)


def eye(width=30.0, height=10.0, x0=0.0, y0=0.0):
    """Six points p1..p6 of an eye with the given opening."""
    h = height / 2
    return np.array([
        (x0, y0), (x0 + width / 3, y0 - h), (x0 + 2 * width / 3, y0 - h),
        (x0 + width, y0), (x0 + 2 * width / 3, y0 + h), (x0 + width / 3, y0 + h),
    ])


def test_ear_formula():
    assert eye_aspect_ratio(eye(30, 10)) == pytest.approx((10 + 10) / (2 * 30))
    assert eye_aspect_ratio(eye(30, 0)) == 0.0
    assert eye_aspect_ratio(np.zeros((6, 2))) == 0.0  # degenerate, no div by zero


def test_mean_ear_uses_both_eyes():
    lm = np.zeros((68, 2))
    lm[36:42] = eye(30, 12)
    lm[42:48] = eye(30, 6, x0=60)
    assert mean_ear(lm) == pytest.approx((12 / 30 + 6 / 30) / 2)


def test_eye_openness_relative_to_baseline():
    assert eye_openness(0.30, 0.30, 0.55) == 1.0
    assert eye_openness(0.35, 0.30, 0.55) == 1.0  # clamped
    assert eye_openness(0.165, 0.30, 0.55) == 0.0  # at the closed level
    assert eye_openness(0.2325, 0.30, 0.55) == pytest.approx(0.5)


def test_blink_hysteresis_and_sustained_closure():
    b = BlinkDetector(shut_below=0.3, open_above=0.6, max_seconds=0.5)
    t = 0.0
    events = []
    for o in [0.9, 0.9, 0.1, 0.2, 0.9]:  # ~0.13 s shut at 15 fps
        events.append(b.update(o, t))
        t += 1 / 15
    assert events == [False, False, False, False, True] and b.blinks == 1
    # Noise around a single threshold (0.25 <-> 0.45) is NOT a stream of blinks.
    for o in [0.25, 0.45, 0.25, 0.45, 0.25, 0.45]:
        b.update(o, t)
        t += 1 / 15
    assert b.blinks == 1 and b.shut
    b.update(0.9, t)  # reopened after ~0.4 s → counts once
    assert b.blinks == 2
    # Eyes shut for 1 s: sustained closure, not a blink.
    for _ in range(15):
        b.update(0.1, t)
        t += 1 / 15
    assert b.closed_for(t) > 0.9
    assert b.update(0.9, t) is False and b.blinks == 2
    # Losing the face mid-blink discards it.
    b.update(0.1, t); b.update(None, t + 0.05)
    assert b.update(0.9, t + 0.1) is False


def test_keypoint_pose_yaw_and_pitch():
    # Frontal face: nose centred between the eyes, ~55% of the way to the mouth.
    frontal = [100, 100, 160, 100, 130, 133, 110, 160, 150, 160]
    yaw, pitch, (el, er) = keypoint_pose(frontal)
    assert abs(yaw) < 1 and abs(pitch) < 3 and el[0] < er[0]
    # Head turned towards the image's right: nose moves right, closer to the right-hand eye.
    yaw, _, _ = keypoint_pose([100, 100, 160, 100, 150, 133, 110, 160, 150, 160])
    assert yaw > 30
    yaw, _, _ = keypoint_pose([100, 100, 160, 100, 108, 133, 110, 160, 150, 160])
    assert yaw < -40
    # Profile: nose beyond the eye → clamps at 90°, no crash.
    assert keypoint_pose([100, 100, 160, 100, 175, 133, 110, 160, 150, 160])[0] == pytest.approx(90, abs=0.1)
    # Eye order from the detector doesn't matter.
    assert keypoint_pose([160, 100, 100, 100, 150, 133, 110, 160, 150, 160])[0] > 30
    # Tilted down: nose tip moves towards the mouth line.
    _, pitch, _ = keypoint_pose([100, 100, 160, 100, 130, 148, 110, 160, 150, 160])
    assert pitch > 20
    assert keypoint_pose([100, 100, 101, 100, 100, 133, 110, 160, 150, 160]) is None  # degenerate


def test_eye_state_model_learns_and_reports_accuracy(tmp_path):
    rng = np.random.default_rng(1)
    centre_open, centre_closed = rng.normal(0, 1, 64), rng.normal(0, 1, 64)
    open_f = [centre_open + rng.normal(0, 0.8, 64) for _ in range(80)]
    closed_f = [centre_closed + rng.normal(0, 0.8, 64) for _ in range(40)]
    m = train(open_f, closed_f)
    assert m.cv_accuracy > 0.95 and m.n_open == 80 and m.n_closed == 40
    assert m.proba_open(centre_open) > 0.9 and m.proba_open(centre_closed) < 0.1
    m.save(tmp_path / "m.json")
    m2 = EyeStateModel.load(tmp_path / "m.json")
    assert m2.proba_open(centre_open) == pytest.approx(m.proba_open(centre_open), abs=1e-5)
    # Indistinguishable classes → accuracy near chance, which calibration reports as a warning.
    same = [rng.normal(0, 1, 64) for _ in range(60)]
    assert train(same[:40], same[40:]).cv_accuracy < 0.8
    with pytest.raises(ValueError):
        train(open_f[:5], closed_f)


def test_eye_patches_from_real_image_shape():
    img = (np.random.default_rng(0).integers(0, 255, (480, 640))).astype(np.uint8)
    f = eye_patches(img, (300, 200), (360, 200), cv2)
    assert f is not None and f.shape == (648,)
    assert eye_patches(img, (300, 200), (305, 200), cv2) is None  # eyes too close (tiny face)
    assert eye_patches(img, (2, 2), (60, 2), cv2) is None  # out of frame


def test_phone_crop_box():
    assert phone_crop_box((300, 100, 80, 100), 640, 480) == (180, 70, 500, 450)
    assert phone_crop_box((0, 470, 10, 10), 640, 480) is None


def test_notes_pose_detection():
    cal = Calibration(ear_open=0.34, yaw_deg=2, pitch_deg=8, steps_done=["screen", "notes"], version=3,
                      notes=EyeRefs(ear=0.26, pitch_deg=26, yaw_deg=0))
    cfg = VisionConfig()
    assert not is_notes_pose(2, 9, cal, cfg)      # at the screen
    assert is_notes_pose(0, 24, cal, cfg)         # reading notes
    assert is_notes_pose(5, 40, cal, cfg)         # writing, head further down
    assert is_notes_pose(-40, 24, cal, cfg)       # notebook to the side (labelled test: yaw -30..-48)
    assert is_notes_pose(-70, 24, cal, cfg)       # clearly looking down, far to the side (test #3)
    assert not is_notes_pose(90, 24, cal, cfg)    # head down but turned fully sideways
    assert not is_notes_pose(70, 12, cal, cfg)    # only slightly down and turned far: not notes
    assert not is_notes_pose(-90, -8, cal, cfg)   # head turned, level: looking away, not notes
    assert not is_notes_pose(0, 24, cal, VisionConfig(notes_zone_enabled=False))
    # Uncalibrated (or barely different) notes pose: generic 6–45° below the screen pose.
    cal2 = Calibration(ear_open=0.3, pitch_deg=8, steps_done=["screen"])
    assert is_notes_pose(0, 25, cal2, cfg) and not is_notes_pose(0, 12, cal2, cfg)


def test_calibration_warnings():
    s = EyeRefs(ear=0.34, pitch_deg=8)
    ok = Calibration(ear_open=0.34, pitch_deg=8, screen=s, closed=EyeRefs(ear=0.33), notes=EyeRefs(ear=0.26, pitch_deg=25),
                     steps_done=["screen", "closed", "notes"], eye_model_accuracy=0.97)
    assert calibration_warnings(ok, True) == []
    assert any("could not be trained" in x for x in calibration_warnings(ok, False))
    low = ok.model_copy(update={"eye_model_accuracy": 0.7, "notes": EyeRefs(ear=0.3, pitch_deg=9)})
    w = calibration_warnings(low, True)
    assert any("70% accurate" in x for x in w) and any("barely moved" in x for x in w)
    assert len(calibration_warnings(Calibration(ear_open=0.3, screen=s, steps_done=["screen"]), False)) == 2


def project(yaw_deg, pitch_deg, w=640, h=480):
    """Image points of the generic face rotated by known angles (our conventions)."""
    yaw, pitch = math.radians(yaw_deg), math.radians(pitch_deg)
    # Face normal must point to: x = sin(yaw)cos(pitch), y = sin(pitch), z = -cos(yaw)cos(pitch).
    ry = np.array([[math.cos(yaw), 0, -math.sin(yaw)], [0, 1, 0], [math.sin(yaw), 0, math.cos(yaw)]])
    rx = np.array([[1, 0, 0], [0, math.cos(pitch), -math.sin(pitch)], [0, math.sin(pitch), math.cos(pitch)]])
    rot = ry @ rx
    normal = rot @ np.array([0, 0, -1.0])
    assert normal[0] == pytest.approx(math.sin(yaw) * math.cos(pitch), abs=1e-9)
    assert normal[1] == pytest.approx(math.sin(pitch), abs=1e-9)  # +pitch = normal points down (+y)
    rvec, _ = cv2.Rodrigues(rot)
    tvec = np.array([0.0, 0.0, 1500.0])
    pts, _ = cv2.projectPoints(MODEL_POINTS, rvec, tvec, camera_matrix(w, h), np.zeros(4))
    lm = np.zeros((68, 2))
    lm[LANDMARK_IDX] = pts.reshape(-1, 2)
    return lm, normal


@pytest.mark.parametrize("yaw,pitch", [(0, 0), (25, 0), (-25, 0), (0, 20), (0, -15), (30, 15)])
def test_head_pose_recovers_known_angles_and_signs(yaw, pitch):
    lm, normal = project(yaw, pitch)
    est = head_pose(lm, 640, 480)
    assert est is not None
    ey, ep = est
    # Expected from the normal vector definition (yaw +right, pitch +down).
    exp_yaw = math.degrees(math.atan2(normal[0], -normal[2]))
    exp_pitch = math.degrees(math.atan2(normal[1], math.hypot(normal[0], normal[2])))
    assert ey == pytest.approx(exp_yaw, abs=2.0)
    assert ep == pytest.approx(exp_pitch, abs=2.0)
    if yaw:
        assert math.copysign(1, ey) == math.copysign(1, yaw)


def test_head_pose_pitch_down_means_nose_moves_down_in_image():
    straight, _ = project(0, 0)
    down, _ = project(0, 20)
    _, p = head_pose(down, 640, 480)
    # Nose tip (idx 30) moves down relative to the eye line when looking down.
    eye_y = lambda lm: (lm[36, 1] + lm[45, 1]) / 2
    assert (down[30, 1] - eye_y(down)) > (straight[30, 1] - eye_y(straight))
    assert p > 10


def test_gaze_score():
    kw = dict(yaw0=0, pitch0=10, yaw_tol=20, pitch_tol=15, falloff=20)
    assert gaze_score(0, 10, **kw) == 1.0
    assert gaze_score(19, 10, **kw) == 1.0
    assert gaze_score(30, 10, **kw) == pytest.approx(0.5)
    assert gaze_score(45, 10, **kw) == 0.0
    assert gaze_score(-45, 10, **kw) == 0.0
    # Looking down at notes (pitch 10+30=40): away unless the notes zone is on.
    assert gaze_score(0, 40, **kw) == pytest.approx(0.25)
    assert gaze_score(0, 40, notes_zone=True, notes_min=12, notes_max=45, **kw) == 1.0
    # Notes zone doesn't excuse turning sideways.
    assert gaze_score(60, 40, notes_zone=True, notes_min=12, notes_max=45, **kw) == 0.0
    assert angle_diff(179, -179) == pytest.approx(-2)


def test_aggregate_interval():
    frames = [
        FrameResult(t=0, face=True, ear=0.3, yaw=0, pitch=10, openness=1.0, gaze=1.0),
        FrameResult(t=0.07, face=True, ear=0.1, yaw=2, pitch=12, openness=0.0, gaze=1.0, blink=True, notes=True),
        FrameResult(t=0.13, face=False),
    ]
    s = aggregate(frames, phone=(True, 0.8))
    assert s.face_present and s.blink and s.blinks == 1
    assert s.eye_openness == pytest.approx(0.5) and s.gaze_on_screen == 1.0
    assert s.head_yaw_deg == pytest.approx(1.0) and s.notes_pose
    assert s.phone_visible is True and s.debug["phone_score"] == 0.8
    no_face = aggregate([FrameResult(t=0, face=False), FrameResult(t=0.1, face=False),
                         FrameResult(t=0.2, face=True, ear=0.3, openness=1, gaze=1)], phone=None)
    assert not no_face.face_present and no_face.phone_visible is None


def test_phone_hit_position_gate():
    cfg = VisionConfig()
    assert not phone_hit(0.42, -0.1, cfg)   # beside the head at eye level: false detection in the test
    assert not phone_hit(0.33, 0.15, cfg)   # hand/pen while writing
    assert phone_hit(0.45, 0.45, cfg)       # phone held below the face
    assert phone_hit(0.6, -0.3, cfg)        # very confident: anywhere
    assert not phone_hit(0.2, 0.5, cfg)     # below the score threshold
    assert phone_hit(0.35, None, cfg)       # no face known: score only
