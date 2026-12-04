from cognibud_contracts import Activity, AttentionState, VisionConfig

from cognibud_vision.engagement import EngagementEngine, attention_factor, classify_state
from cognibud_vision.sources import MockSource, RawSignal

SCREEN = RawSignal(face_present=True, eye_openness=0.95, gaze_on_screen=0.95)
NO_FACE = RawSignal(face_present=False)
TURNED = RawSignal(face_present=True, eye_openness=0.9, gaze_on_screen=0.1)
NOTES = RawSignal(face_present=True, eye_openness=0.6, gaze_on_screen=0.4, notes_pose=True)
SHUT = RawSignal(face_present=True, eye_openness=0.05, gaze_on_screen=0.95)
PHONE = RawSignal(face_present=True, eye_openness=0.9, gaze_on_screen=0.6, phone_visible=True)


def run(engine, signal, seconds, t, hz=5):
    s = None
    for _ in range(int(seconds * hz)):
        s = engine.update(signal, t)
        t += 1 / hz
    return s, t


def test_attention_factor_rules():
    assert attention_factor(Activity.screen, SCREEN) > 0.9
    assert attention_factor(Activity.looking_away, TURNED) < 0.15  # can now reach "low"
    assert attention_factor(Activity.notes, NOTES) >= 0.85  # notes = engaged, despite lower gaze/eyes
    for a in (Activity.phone, Activity.absent, Activity.eyes_closed):
        assert attention_factor(a, SCREEN) == 0.0


def test_classify_state_priorities():
    cfg = VisionConfig()
    assert classify_state(0.9, cfg) is AttentionState.focused
    assert classify_state(0.6, cfg) is AttentionState.decreasing
    assert classify_state(0.3, cfg) is AttentionState.low
    assert classify_state(0.9, cfg, away_seconds=5) is AttentionState.away
    assert classify_state(0.9, cfg, looking_away_seconds=25) is AttentionState.distracted
    assert classify_state(0.9, cfg, looking_away_seconds=24) is AttentionState.focused
    assert classify_state(0.9, cfg, phone_seconds=5, phone_visible=True) is AttentionState.distracted
    # Phone in view while the face is lost: distracted, not away.
    assert classify_state(0.0, cfg, away_seconds=9, phone_seconds=9, phone_visible=True) is AttentionState.distracted


def test_focused_then_head_turn_becomes_low_then_distracted():
    eng = EngagementEngine(VisionConfig(), session_id="s1")
    s, t = run(eng, SCREEN, 10, 0.0)
    assert s.state is AttentionState.focused and s.activity is Activity.screen
    s, t = run(eng, TURNED, 5, t)
    assert s.activity is Activity.looking_away and s.state is AttentionState.low  # quick drop, not yet distracted
    s, t = run(eng, TURNED, 21, t)
    assert s.state is AttentionState.distracted and s.looking_away_seconds >= 25
    s, t = run(eng, SCREEN, 5, t)
    assert s.state is AttentionState.focused and s.looking_away_seconds == 0


def test_short_glance_away_is_not_distracted():
    eng = EngagementEngine(VisionConfig())
    _, t = run(eng, SCREEN, 10, 0.0)
    s, t = run(eng, TURNED, 3, t)
    assert s.state is not AttentionState.distracted
    s, t = run(eng, SCREEN, 4, t)
    assert s.state is AttentionState.focused


def test_reading_notes_stays_focused():
    eng = EngagementEngine(VisionConfig())
    _, t = run(eng, SCREEN, 5, 0.0)
    s, t = run(eng, NOTES, 60, t)
    assert s.activity is Activity.notes and s.state is AttentionState.focused


def test_eyes_closed_vs_blink():
    eng = EngagementEngine(VisionConfig())
    _, t = run(eng, SCREEN, 10, 0.0)
    s, t = run(eng, SHUT, 1, t)  # 1 s: could still be a long blink
    assert s.activity is Activity.screen
    s, t = run(eng, SHUT, 2, t)
    assert s.activity is Activity.eyes_closed and s.eyes_closed_seconds >= 1.0
    s, t = run(eng, SHUT, 2, t)
    assert s.state is AttentionState.low
    s, t = run(eng, SCREEN, 5, t)
    assert s.state is AttentionState.focused and s.eyes_closed_seconds == 0


def test_phone_becomes_distracted_after_grace_period():
    eng = EngagementEngine(VisionConfig())
    _, t = run(eng, SCREEN, 5, 0.0)
    s, t = run(eng, PHONE, 3, t)
    assert s.activity is Activity.phone and s.state is not AttentionState.distracted and s.phone_visible
    s, t = run(eng, PHONE, 3, t)
    assert s.state is AttentionState.distracted
    # Detector has no fresh result (None): the last known value is kept.
    s, t = run(eng, RawSignal(face_present=True, eye_openness=0.9, gaze_on_screen=0.9), 1, t)
    assert s.activity is Activity.phone
    s, t = run(eng, RawSignal(face_present=True, eye_openness=0.9, gaze_on_screen=0.9, phone_visible=False), 4, t)
    assert s.activity is Activity.screen and s.state is not AttentionState.distracted


def test_phone_detection_can_be_disabled():
    eng = EngagementEngine(VisionConfig(phone_detection_enabled=False))
    s, _ = run(eng, PHONE, 10, 0.0)
    assert s.activity is not Activity.phone and s.phone_visible is None


def test_leaving_becomes_away():
    eng = EngagementEngine(VisionConfig())
    _, t = run(eng, SCREEN, 10, 0.0)
    s, t = run(eng, NO_FACE, 2, t)
    assert s.activity is Activity.absent and s.state is not AttentionState.away
    s, t = run(eng, NO_FACE, 4, t)
    assert s.state is AttentionState.away and s.eye_openness is None


def test_seq_blinks_and_activity_duration():
    eng = EngagementEngine(VisionConfig())
    eng.update(RawSignal(True, 0.9, 0.9, blink=True, blinks=1), 0.0)
    s = eng.update(RawSignal(True, 0.9, 0.9, blink=True, blinks=2), 0.2)
    assert s.seq == 1 and s.blink_count == 3
    s = eng.update(SCREEN, 1.2)
    assert s.activity_seconds >= 1.0


def test_mock_reaches_every_activity_and_state():
    now = [0.0]
    src = MockSource(seed=7, clock=lambda: now[0])
    src.open()
    eng = EngagementEngine(VisionConfig())
    states, activities = set(), set()
    for _ in range(int(120 * 5 * 2)):  # two cycles at 5 Hz
        s = eng.update(src.read(), now[0])
        states.add(s.state)
        activities.add(s.activity)
        now[0] += 0.2
    assert {AttentionState.focused, AttentionState.low, AttentionState.distracted, AttentionState.away} <= states
    assert {Activity.screen, Activity.notes, Activity.looking_away, Activity.phone, Activity.eyes_closed, Activity.absent} <= activities


def test_eyes_closed_needs_longer_when_looking_down():
    """Eyelids drop while reading: low openness with the head down is not 'eyes closed' at once."""
    down_shut = RawSignal(face_present=True, eye_openness=0.1, gaze_on_screen=0.9, pitch_rel_deg=8.0)
    eng = EngagementEngine(VisionConfig())
    _, t = run(eng, SCREEN, 5, 0.0)
    s, t = run(eng, down_shut, 6, t)
    assert s.activity is not Activity.eyes_closed
    s, t = run(eng, down_shut, 6, t)  # > 10 s: dozing off over the desk
    assert s.activity is Activity.eyes_closed


def test_noisy_eye_model_uses_window_average():
    """Alternating open/closed frames (mean 0.5+) are not eyes closed; a mostly-closed mix is."""
    eng = EngagementEngine(VisionConfig())
    _, t = run(eng, SCREEN, 5, 0.0)
    for i in range(30):
        s = eng.update(RawSignal(True, 1.0 if i % 2 else 0.1, 0.9), t); t += 0.2
    assert s.activity is Activity.screen
    for i in range(30):
        s = eng.update(RawSignal(True, 0.9 if i % 3 == 0 else 0.1, 0.9), t); t += 0.2
    assert s.activity is Activity.eyes_closed


def test_short_glitch_does_not_reset_looking_away_timer():
    eng = EngagementEngine(VisionConfig())
    _, t = run(eng, SCREEN, 5, 0.0)
    _, t = run(eng, TURNED, 15, t)
    _, t = run(eng, SCREEN, 1, t)  # 1-s detector glitch mid-turn
    s, t = run(eng, TURNED, 11, t)
    assert s.state is AttentionState.distracted


def test_face_lost_over_notes_stays_notes_then_away():
    eng = EngagementEngine(VisionConfig())
    _, t = run(eng, SCREEN, 5, 0.0)
    _, t = run(eng, NOTES, 5, t)
    s, t = run(eng, NO_FACE, 4, t)
    assert s.activity is Activity.notes and s.state is AttentionState.focused
    s, t = run(eng, NO_FACE, 6, t)  # > 8 s grace: really gone
    assert s.activity is Activity.absent and s.state is AttentionState.away
