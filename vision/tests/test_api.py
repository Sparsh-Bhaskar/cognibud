import time

from fastapi.testclient import TestClient

from cognibud_vision.config import VisionSettings
from cognibud_vision.main import create_app


def make_client(token=None):
    return TestClient(create_app(VisionSettings(api_token=token, mock_seed=1)))


def test_health_is_public_even_with_token():
    with make_client(token="secret") as c:
        r = c.get("/v1/health")
        assert r.status_code == 200
        assert r.json()["api_version"] == "v1" and r.json()["source"] == "mock"
        assert c.get("/v1/status").status_code == 401
        assert c.get("/v1/status", headers={"X-Cognibud-Token": "wrong"}).status_code == 401
        assert c.get("/v1/status", headers={"X-Cognibud-Token": "secret"}).status_code == 200


def test_monitor_lifecycle_produces_samples():
    with make_client() as c:
        assert c.get("/v1/engagement/latest").status_code == 204
        r = c.post("/v1/monitor/start", json={"session_id": "abc"})
        assert r.status_code == 200 and r.json()["monitor"] == "running"
        deadline = time.time() + 3
        while time.time() < deadline:
            r = c.get("/v1/engagement/latest")
            if r.status_code == 200:
                break
            time.sleep(0.1)
        assert r.status_code == 200
        body = r.json()
        assert body["session_id"] == "abc" and 0 <= body["score_smoothed"] <= 1
        assert c.get("/v1/engagement/recent", params={"after_seq": -1}).json()
        r = c.post("/v1/monitor/stop")
        assert r.json()["monitor"] == "idle"


def test_config_partial_update_and_validation():
    with make_client() as c:
        r = c.put("/v1/config", json={"smoothing_alpha": 0.5})
        assert r.status_code == 200 and r.json()["smoothing_alpha"] == 0.5
        assert c.get("/v1/config").json()["low_threshold"] == 0.5  # unchanged
        r = c.put("/v1/config", json={"low_threshold": 0.9})  # above focused_threshold 0.7
        assert r.status_code == 422


def test_calibrate_requires_running_monitor_and_reports_status():
    with make_client() as c:
        assert c.post("/v1/calibrate", json={"seconds": 2}).status_code == 409
        assert c.post("/v1/calibrate", json={"seconds": 1}).status_code == 422  # below minimum
        c.post("/v1/monitor/start", json={})
        assert c.post("/v1/calibrate", json={"step": "closed", "seconds": 2}).status_code == 422  # screen first
        r = c.post("/v1/calibrate", json={"seconds": 2})
        assert r.status_code == 200 and r.json()["source"] == "mock" and r.json()["steps_done"] == ["screen"]
        r = c.post("/v1/calibrate", json={"step": "notes", "seconds": 2})
        assert r.json()["steps_done"] == ["screen", "notes"] and r.json()["notes"]["pitch_deg"] == 25.0
        assert c.post("/v1/calibrate", json={"step": "sideways", "seconds": 2}).status_code == 422
        st = c.get("/v1/status").json()
        assert st["calibrated"] is True and st["calibration"]["ear_open"] == 0.3
        assert "reads" in st["source_stats"]
        c.post("/v1/monitor/stop")


def test_new_config_fields_validate():
    with make_client() as c:
        r = c.put("/v1/config", json={"notes_zone_enabled": True, "yaw_tolerance_deg": 25})
        assert r.status_code == 200 and r.json()["notes_zone_enabled"] is True
        assert c.put("/v1/config", json={"notes_pitch_min_deg": 50}).status_code == 422  # > max 45
        assert c.put("/v1/config", json={"eye_closed_fraction": 0.9}).status_code == 422  # >= blink fraction
        assert c.put("/v1/config", json={"blink_shut_openness": 0.7}).status_code == 422  # >= reopen level
        r = c.put("/v1/config", json={"distracted_after_seconds": 30, "phone_detection_enabled": False})
        assert r.json()["distracted_after_seconds"] == 30 and r.json()["phone_detection_enabled"] is False
