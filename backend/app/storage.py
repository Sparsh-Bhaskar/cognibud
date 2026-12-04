"""Large-data storage availability (models, uploads, ChromaDB).

The large-data root may live on a separate partition that is not always
mounted. Rules:

* Never create the root itself. If it is missing, the partition is probably
  not mounted, and creating it would silently write to the system disk.
* Only use the root if it contains the marker file created by
  ``scripts/init-storage.sh``.
* Check on every call (cheap), so mounting the drive later is picked up
  without a restart.

Features that need large storage (Phase 4+) depend on ``require_large_storage``
and return 503 with a clear message instead of crashing.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Dict, Optional

from fastapi import HTTPException, Request
from pydantic import BaseModel

from app.config import ResolvedPaths, Settings

MARKER = ".cognibud-storage"


class StorageCheck(BaseModel):
    available: bool
    root: str
    external: bool
    reason: Optional[str] = None
    writable: bool = False
    free_gb: Optional[float] = None
    total_gb: Optional[float] = None
    dirs: Dict[str, str] = {}


def _usage(path: Path) -> tuple:
    u = shutil.disk_usage(path)
    return round(u.free / 1e9, 1), round(u.total / 1e9, 1)


def check_large_storage(paths: ResolvedPaths) -> StorageCheck:
    root = paths.storage
    base = StorageCheck(
        available=False, root=str(root), external=paths.storage_is_external,
        dirs={k: str(v) for k, v in paths.large.items()},
    )

    if paths.storage_is_external:
        if not root.is_dir():
            base.reason = f"{root} not found. Is the Data partition mounted?"
            return base
        if not (root / MARKER).is_file():
            base.reason = f"{root} has no {MARKER} marker. Run scripts/init-storage.sh {root}"
            return base

    try:
        if not paths.storage_is_external:
            root.mkdir(parents=True, exist_ok=True)
        base.free_gb, base.total_gb = _usage(root)
    except OSError as exc:
        base.reason = f"cannot access {root}: {exc.strerror or exc}"
        return base

    base.writable = os.access(root, os.W_OK)
    if not base.writable:
        base.reason = f"{root} is read-only (NTFS volumes mount read-only if Windows was hibernated / Fast Startup is on)"
        return base

    try:
        for d in paths.large.values():
            d.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        base.reason = f"cannot create storage folders: {exc.strerror or exc}"
        return base

    base.available = True
    return base


def check_local_storage(settings: Settings) -> StorageCheck:
    paths = settings.paths
    check = StorageCheck(available=True, root=str(paths.data), external=False, dirs={"db": str(paths.db)})
    try:
        check.free_gb, check.total_gb = _usage(paths.data)
        check.writable = os.access(paths.data, os.W_OK)
    except OSError as exc:
        check.available, check.reason = False, str(exc)
    return check


def require_large_storage(request: Request) -> StorageCheck:
    """FastAPI dependency for endpoints that need models/uploads/vectors."""
    check = check_large_storage(request.app.state.settings.paths)
    if not check.available:
        raise HTTPException(status_code=503, detail=f"Large-data storage unavailable: {check.reason}")
    return check


def require_storage_path(paths: ResolvedPaths) -> StorageCheck:
    """Same check for services (raises RuntimeError instead of HTTPException)."""
    check = check_large_storage(paths)
    if not check.available:
        raise RuntimeError(f"Large-data storage unavailable: {check.reason}")
    return check
