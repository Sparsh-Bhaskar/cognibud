import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cognibud_vision.config import VisionSettings
from cognibud_vision.main import create_app as create_vision_app
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import init_db, make_engine
from app.main import create_app
from app.models import AppSettings, PomodoroSettings
from app.services.alerts import AlertPolicy, AlertSettings
from app.services.sessions import SessionError, SessionService, StartRequest
from tests.test_foundation import wait_for


# --- alert policy -------------------------------------------------------------------------

def feed(policy, t0, seconds, score, state, activity="screen", hz=5):
    events, t = [], t0
    for _ in range(int(seconds * hz)):
        e = policy.feed(t, score, state, activity)
        if e:
            events.append((round(t - t0, 1), e))
        t += 1 / hz
    return events, t


def test_low_attention_needs_30_seconds_and_fires_once_per_episode():
    p = AlertPolicy(AlertSettings())
    ev, t = feed(p, 0, 29, 0.3, "low")
    assert ev == []  # short dips never alert
    ev, t = feed(p, t, 120, 0.3, "low")
    assert len(ev) == 1 and ev[0][1].kind == "low_attention" and ev[0][0] < 1.5
    ev, t = feed(p, t, 70, 0.3, "low")  # still low: reminder after repeat_seconds (180 s after the first)
    assert len(ev) == 1


def test_recovery_rearms_but_global_cooldown_applies():
    p = AlertPolicy(AlertSettings())
    ev1, t = feed(p, 0, 31, 0.3, "low")
    _, t = feed(p, t, 6, 0.9, "focused")  # recovered: episode over
    ev2, t = feed(p, t, 10, 0.2, "distracted", "phone")  # 16 s after the first alert: cooldown blocks
    assert len(ev1) == 1 and ev2 == []
    ev3, t = feed(p, t, 60, 0.2, "distracted", "phone")
    assert len(ev3) == 1 and ev3[0][1].kind == "distracted" and ev3[0][1].reason == "phone"


def test_distracted_alerts_immediately_and_away_after_a_minute():
    p = AlertPolicy(AlertSettings())
    ev, _ = feed(p, 0, 2, 0.4, "distracted", "looking_away")
    assert ev[0][0] == 0 and ev[0][1].reason == "looking_away"

    p = AlertPolicy(AlertSettings())
    ev, _ = feed(p, 0, 70, 0.0, "away", "absent")
    assert len(ev) == 1 and ev[0][1].kind == "away" and 59 <= ev[0][0] <= 61


def test_reason_reflects_dominant_activity_and_can_be_disabled():
    p = AlertPolicy(AlertSettings())
    ev, _ = feed(p, 0, 31, 0.2, "low", "eyes_closed")
    assert ev[0][1].reason == "eyes_closed" and "eyes" in ev[0][1].message
    p = AlertPolicy(AlertSettings(enabled=False))
    assert feed(p, 0, 100, 0.1, "low")[0] == []


# --- session timer ------------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


@pytest.fixture
def svc_factory(tmp_path):
    engine = make_engine(tmp_path / "t.db")
    init_db(engine)
    clock = Clock()

    def make():
        return SessionService(engine, vision=None, clock=clock)

    return make, clock


def run(coro):
    return asyncio.run(coro)


def test_pomodoro_cycle_with_auto_break_and_manual_focus(svc_factory):
    make, clock = svc_factory
    svc = make()
    v = run(svc.start_session(StartRequest(title="Maths")))
    assert v.phase == "focus" and v.phase_remaining == 25 * 60 and v.pomodoro_number == 1 and not v.paused
    with pytest.raises(SessionError):
        run(svc.start_session(StartRequest()))

    clock.advance(minutes=10)
    assert svc.current().phase_remaining == 15 * 60
    clock.advance(minutes=15, seconds=1)
    run(svc.tick())
    v = svc.current()
    assert v.phase == "short_break" and v.pomodoros_completed == 1 and not v.paused  # breaks start on their own
    assert v.focus_seconds == 25 * 60

    clock.advance(minutes=5, seconds=1)
    run(svc.tick())
    v = svc.current()
    assert v.phase == "focus" and v.paused and v.waiting and v.pomodoro_number == 2  # waits for the student
    clock.advance(minutes=3)
    assert svc.current().phase_remaining == 25 * 60  # nothing runs while waiting
    v = run(svc.resume())
    assert not v.paused and v.phase_remaining == 25 * 60


def test_pause_resume_skip_and_end_totals(svc_factory):
    make, clock = svc_factory
    svc = make()
    run(svc.start_session(StartRequest(focus_minutes=10)))
    clock.advance(minutes=4)
    run(svc.pause())
    clock.advance(minutes=30)  # paused time does not count
    assert svc.current().phase_elapsed == 240
    run(svc.resume())
    clock.advance(minutes=1)
    v = run(svc.skip())  # skipped focus: not a completed Pomodoro
    assert v.phase == "short_break" and v.pomodoros_completed == 0 and v.focus_seconds == 300
    clock.advance(minutes=2)
    v = run(svc.end_session())
    assert v.status == "ended" and v.focus_seconds == 300 and v.break_seconds == 120
    assert svc.current() is None
    with pytest.raises(SessionError):
        run(svc.pause())
    hist = svc.history()
    assert len(hist) == 1 and hist[0].focus_seconds == 300
    today = svc.today()
    assert today.sessions == 1 and today.focus_seconds == 300


def test_long_break_every_fourth_pomodoro(svc_factory):
    make, clock = svc_factory
    svc = make()
    run(svc.start_session(StartRequest(focus_minutes=1, short_break_minutes=1, long_break_minutes=2, long_break_every=2)))
    phases = []
    for _ in range(4):
        clock.advance(seconds=125)
        run(svc.tick())
        v = svc.current()
        phases.append(v.phase)
        if v.waiting:
            run(svc.resume())
    assert phases == ["short_break", "focus", "long_break", "focus"]


def test_session_survives_backend_restart(svc_factory):
    make, clock = svc_factory
    svc = make()
    run(svc.start_session(StartRequest()))
    clock.advance(minutes=5)
    svc2 = make()  # new process: state comes from SQLite
    v = svc2.current()
    assert v is not None and v.phase == "focus" and v.phase_elapsed == 300


# --- API ------------------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path, vision_poll_seconds=0.1, vision_max_backoff_seconds=0.2,
                    desktop_notifications=False)


def test_session_api_and_settings_without_camera(settings):
    settings.vision_mode = "disabled"
    with TestClient(create_app(settings)) as c:
        assert c.get("/api/session/current").json() is None
        assert c.post("/api/session/pause").status_code == 404
        s = c.post("/api/session/start", json={"title": "Physics"}).json()
        assert s["title"] == "Physics" and s["phase"] == "focus" and s["monitoring"] is False
        assert c.post("/api/session/start", json={}).status_code == 409
        assert c.post("/api/session/pause").json()["paused"] is True
        assert c.post("/api/session/resume").json()["paused"] is False
        with c.websocket_connect("/api/ws") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "session" and msg["data"]["id"] == s["id"]
        assert c.post("/api/session/end").json()["status"] == "ended"
        assert [h["id"] for h in c.get("/api/session/history").json()] == [s["id"]]
        d = c.get(f"/api/session/{s['id']}").json()
        assert d["buckets"] == [] and d["alerts"] == []
        assert c.get("/api/session/nope").status_code == 404
        assert c.get("/api/stats/today").json()["sessions"] == 1

        cfg = c.get("/api/settings").json()
        cfg["pomodoro"]["focus_minutes"] = 50
        cfg["alerts"]["low_seconds"] = 45
        assert c.put("/api/settings", json=cfg).json()["pomodoro"]["focus_minutes"] == 50
        assert c.get("/api/settings").json()["alerts"]["low_seconds"] == 45
        cfg["pomodoro"]["focus_minutes"] = 0
        assert c.put("/api/settings", json=cfg).status_code == 422
        assert c.post("/api/session/start", json={}).json()["focus_minutes"] == 50


def test_session_drives_camera_and_stores_engagement(settings):
    """Real vision API (mock source) in-process: focus phase → monitoring with the session id,
    samples become 5-s buckets; pause stops the camera."""
    vision_app = create_vision_app(VisionSettings(api_token="tkn", mock_seed=3))
    settings.vision_token = "tkn"
    with TestClient(create_app(settings, vision_transport=httpx.ASGITransport(app=vision_app))) as c:
        wait_for(lambda: c.get("/api/vision").json()["connected"])
        s = c.post("/api/session/start", json={}).json()
        wait_for(lambda: c.get("/api/vision").json()["status"]["session_id"] == s["id"], timeout=5)
        d = wait_for(lambda: (r := c.get(f"/api/session/{s['id']}").json())["buckets"] and r, timeout=15)
        assert d["buckets"][0]["seconds"] >= 5 and 0 <= d["buckets"][0]["avg_score"] <= 1
        cur = c.get("/api/session/current").json()
        assert cur["monitoring"] is True and cur["monitored_seconds"] >= 5 and cur["live"] is not None
        c.post("/api/session/pause")
        wait_for(lambda: c.get("/api/vision").json()["status"]["monitor"] == "idle", timeout=5)
        assert c.get("/api/session/current").json()["monitoring"] is False
        c.post("/api/session/end")
        assert c.get("/api/vision").json()["status"]["monitor"] == "idle"


def test_settings_model_defaults():
    s = AppSettings()
    assert s.pomodoro == PomodoroSettings() and s.alerts.low_score_threshold == 0.5 and s.alerts.low_seconds == 30
