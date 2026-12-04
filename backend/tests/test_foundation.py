import json
import time
from pathlib import Path

import httpx
import pytest
from cognibud_vision.config import VisionSettings
from cognibud_vision.main import create_app as create_vision_app
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def wait_for(fn, timeout=20.0, interval=0.1):  # generous: the laptop CPU throttles hard when hot
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = fn()
        if result:
            return result
        time.sleep(interval)
    raise AssertionError("condition not met in time")


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path, vision_poll_seconds=0.1, vision_max_backoff_seconds=0.2)


def test_health_and_status_with_vision_disabled(settings):
    settings.vision_mode = "disabled"
    with TestClient(create_app(settings)) as c:
        assert c.get("/api/health").json()["status"] == "ok"
        mods = c.get("/api/status").json()["modules"]
        assert mods["backend"]["state"] == "ok"
        assert mods["database"]["state"] == "ok"
        assert mods["storage_local"]["state"] in ("ok", "degraded")
        assert mods["storage_data"]["state"] == "degraded"  # local fallback, no STORAGE_DIR
        assert mods["vision"]["state"] == "disabled"
        # Unimplemented modules must never claim to work.
        assert mods["voice"]["state"] == "offline"  # no voice models in the test folder
        assert mods["quiz"]["state"] == "ok"
        assert mods["llm"]["state"] == "offline"  # no llama.cpp runtime in the test folder
        assert mods["documents"]["state"] == "ok"
        assert mods["sessions"]["state"] == "ok"
        assert c.get("/api/vision").json() == {
            "mode": "disabled", "url": None, "connected": False, "last_ok": None, "last_error": None,
            "latency_ms": None, "health": None, "status": None, "latest": None, "clock_offset_s": None,
        }
        assert c.post("/api/vision/monitor/start", json={}).status_code == 503
    assert (settings.paths.db).exists()


def test_vision_offline_does_not_break_backend(settings):
    settings.vision_url = "http://127.0.0.1:1"  # nothing listens here
    with TestClient(create_app(settings)) as c:
        v = wait_for(lambda: (r := c.get("/api/vision").json())["last_error"] and r)
        assert v["connected"] is False
        assert c.get("/api/status").json()["modules"]["vision"]["state"] == "offline"
        assert c.post("/api/vision/monitor/start", json={}).status_code == 503
        assert c.get("/api/health").status_code == 200


def test_end_to_end_with_mock_vision_service(settings):
    vision_app = create_vision_app(VisionSettings(api_token="tkn", mock_seed=3))
    settings.vision_token = "tkn"
    transport = httpx.ASGITransport(app=vision_app)
    with TestClient(create_app(settings, vision_transport=transport)) as c:
        v = wait_for(lambda: (r := c.get("/api/vision").json())["connected"] and r)
        assert v["health"]["source"] == "mock" and v["status"]["monitor"] == "idle"
        assert c.get("/api/status").json()["modules"]["vision"]["state"] == "ok"

        r = c.post("/api/vision/monitor/start", json={"session_id": "s-1"})
        assert r.status_code == 200 and r.json()["monitor"] == "running"
        latest = wait_for(lambda: c.get("/api/vision").json()["latest"])
        assert latest["session_id"] == "s-1"
        assert latest["state"] in ("focused", "decreasing", "low", "away")

        assert c.post("/api/vision/calibrate", json={"seconds": 2}).json()["source"] == "mock"
        r = c.post("/api/vision/calibrate", json={"step": "closed", "seconds": 2})
        assert r.json()["steps_done"] == ["screen", "closed"]
        assert c.post("/api/vision/calibrate", json={"step": "bogus", "seconds": 2}).status_code == 422
        assert c.get("/api/vision").json()["status"]["calibrated"] is True
        assert abs(c.get("/api/vision").json()["clock_offset_s"]) < 5

        assert c.post("/api/vision/monitor/stop").json()["monitor"] == "idle"
        assert c.post("/api/vision/calibrate", json={"seconds": 2}).status_code == 409  # not running
        wait_for(lambda: c.get("/api/vision").json()["latest"] is None)


def test_wrong_token_is_reported_not_crashing(settings):
    vision_app = create_vision_app(VisionSettings(api_token="right"))
    settings.vision_token = "wrong"
    with TestClient(create_app(settings, vision_transport=httpx.ASGITransport(app=vision_app))) as c:
        v = wait_for(lambda: (r := c.get("/api/vision").json())["last_error"] and r)
        assert "401" in v["last_error"] and v["connected"] is False


def test_guided_test_recording(settings, tmp_path):
    root = tmp_path / "big"
    root.mkdir()
    (root / ".cognibud-storage").write_text("x")
    settings.storage_dir = root
    vision_app = create_vision_app(VisionSettings(mock_seed=5))
    with TestClient(create_app(settings, vision_transport=httpx.ASGITransport(app=vision_app))) as c:
        wait_for(lambda: c.get("/api/vision").json()["connected"])
        assert c.post("/api/vision/test/label", json={"label": "screen"}).status_code == 409  # not started
        c.post("/api/vision/monitor/start", json={"session_id": "t1"})
        r = c.post("/api/vision/test/start")
        assert r.status_code == 200 and r.json()["running"]
        c.post("/api/vision/test/label", json={"label": "screen"})
        wait_for(lambda: c.get("/api/vision/test").json()["samples"] >= 5, timeout=8)
        assert c.post("/api/vision/test/label", json={"label": "Bad Label!"}).status_code == 422
        c.post("/api/vision/test/label", json={"label": "notes"})
        wait_for(lambda: any(p["label"] == "notes" for p in c.get("/api/vision/test").json()["phases"]), timeout=8)
        summary = c.post("/api/vision/test/stop").json()
        assert not summary["running"]
        labels = [p["label"] for p in summary["phases"]]
        assert "screen" in labels and "notes" in labels
        f = Path(summary["file"])
        assert f.parent == root / "recordings" and f.is_file()
        lines = [json.loads(l) for l in f.read_text().splitlines()]
        assert {l["type"] for l in lines} == {"label", "sample"}
        assert all("activity" in l for l in lines if l["type"] == "sample")


def test_guided_test_needs_storage(settings, tmp_path):
    settings.storage_dir = tmp_path / "not-mounted"
    vision_app = create_vision_app(VisionSettings())
    with TestClient(create_app(settings, vision_transport=httpx.ASGITransport(app=vision_app))) as c:
        assert c.post("/api/vision/test/start").status_code == 503
