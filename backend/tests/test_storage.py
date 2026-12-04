import os

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.storage import MARKER, check_large_storage, require_large_storage


def make(tmp_path, storage_dir):
    return Settings(_env_file=None, data_dir=tmp_path / "local", storage_dir=storage_dir, vision_mode="disabled")


def test_unmounted_partition_is_unavailable_and_never_created(tmp_path):
    root = tmp_path / "media" / "Data" / "cognibud"  # parent doesn't exist = "not mounted"
    c = check_large_storage(make(tmp_path, root).paths)
    assert not c.available and "mounted" in c.reason
    assert not root.exists() and not (tmp_path / "media").exists()


def test_missing_marker_is_unavailable(tmp_path):
    root = tmp_path / "cognibud"
    root.mkdir()
    c = check_large_storage(make(tmp_path, root).paths)
    assert not c.available and MARKER in c.reason and "init-storage" in c.reason
    assert not (root / "models").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_read_only_is_unavailable(tmp_path):
    root = tmp_path / "cognibud"
    root.mkdir()
    (root / MARKER).write_text("x")
    root.chmod(0o555)
    try:
        c = check_large_storage(make(tmp_path, root).paths)
        assert not c.available and "read-only" in c.reason
    finally:
        root.chmod(0o755)


def test_ready_storage_creates_subdirs(tmp_path):
    root = tmp_path / "cognibud"
    root.mkdir()
    (root / MARKER).write_text("x")
    s = make(tmp_path, root)
    c = check_large_storage(s.paths)
    assert c.available and c.external and c.free_gb is not None
    for sub in ("models", "uploads", "chroma"):
        assert (root / sub).is_dir()
    # Explicit per-folder override still wins.
    s2 = Settings(_env_file=None, data_dir=tmp_path / "l2", storage_dir=root, models_dir=tmp_path / "elsewhere")
    assert s2.paths.models == tmp_path / "elsewhere"


def test_app_starts_without_partition_and_picks_it_up_later(tmp_path):
    root = tmp_path / "Data" / "cognibud"
    settings = make(tmp_path, root)

    # A stand-in for a Phase 4 endpoint that needs large storage.
    with TestClient(create_app(settings)) as c:
        c.app.add_api_route("/api/_needs_storage", lambda chk=Depends(require_large_storage): {"ok": True})
        assert c.get("/api/health").status_code == 200
        mods = c.get("/api/status").json()["modules"]
        assert mods["storage_data"]["state"] == "offline"
        assert mods["database"]["state"] == "ok"  # DB lives on local disk
        r = c.get("/api/_needs_storage")
        assert r.status_code == 503 and "unavailable" in r.json()["detail"]

        # "Mount" the partition and initialise it while the app is running.
        root.mkdir(parents=True)
        (root / MARKER).write_text("x")
        assert c.get("/api/status").json()["modules"]["storage_data"]["state"] == "ok"
        assert c.get("/api/_needs_storage").status_code == 200
        assert c.get("/api/storage").json()["large"]["available"] is True
    assert (tmp_path / "local" / "cognibud.db").exists()
