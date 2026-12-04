"""The backend serves the built dashboard, so the demo runs as one server (scripts/cognibud.sh)."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def make_dist(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Cognibud</title>")
    (dist / "assets" / "app-1a2b.js").write_text("console.log(1)")
    (dist / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("outside the dashboard folder")
    return dist


def test_serves_dashboard_pages_and_files(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path / "data", dashboard_dir=make_dist(tmp_path))
    with TestClient(create_app(s)) as c:
        for page in ("/", "/study", "/quiz", "/settings/anything"):
            r = c.get(page)
            assert r.status_code == 200 and "<title>Cognibud</title>" in r.text, page
            assert r.headers["cache-control"] == "no-cache"
        r = c.get("/assets/app-1a2b.js")
        assert r.text == "console.log(1)" and "immutable" in r.headers["cache-control"]
        assert c.get("/favicon.svg").text == "<svg/>"
        # API routes win; unknown API paths stay 404 JSON instead of returning the page
        assert c.get("/api/health").json()["status"] == "ok"
        r = c.get("/api/does-not-exist")
        assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
        assert c.get("/docs").status_code == 200
        # no escaping the folder
        assert "outside" not in c.get("/..%2Fsecret.txt").text
        assert "outside" not in c.get("/assets/..%2F..%2Fsecret.txt").text


def test_without_a_build_only_the_api_is_served(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path / "data", dashboard_dir=tmp_path / "missing")
    with TestClient(create_app(s)) as c:
        assert c.get("/").status_code == 404
        assert c.get("/api/health").status_code == 200
