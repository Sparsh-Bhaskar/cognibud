# Laptop setup (Ubuntu 24.04)

Everything installs into your home directory or the repo. Nothing here needs `sudo`.

## 1. Tools

This machine had no `pip`/`venv` (`python3-venv` is missing) and no Node.js, so they were installed user-locally:

| Tool | Location | Size |
|---|---|---|
| uv 0.13.10 (Python venvs + packages) | `~/.local/opt/uv-0.13.10/` | 38 MB |
| Node.js v26.13.1 LTS (+ npm) | `~/.local/opt/node-v26.13.1-linux-x64/` (symlink `~/.local/opt/node`) | 230 MB |

Both were downloaded as official release archives and checked against their published SHA-256 checksums.

**Add them to your PATH.** Put this line at the end of `~/.bashrc`, then open a new terminal:

```bash
export PATH="$HOME/.local/opt/uv-0.13.10:$HOME/.local/opt/node/bin:$PATH"
```

Optional, but recommended for version control:

```bash
sudo apt install git
```

## 2. Project dependencies

```bash
cd ~/projects/cognibud
(cd vision   && uv sync)     # ~30 MB venv
(cd backend  && uv sync)     # ~80 MB venv
(cd frontend && npm install) # ~105 MB node_modules
```

The Phase 1 footprint is about 0.6 GB, including the tools. No AI models or ML libraries are installed yet.

## 3. Configuration (optional)

```bash
cp backend/.env.example backend/.env
cp vision/.env.example  vision/.env
```

The defaults work for local development with the mock vision service.

## 4. Run

**Quickest path on a new computer:** `scripts/install.sh` does sections 1–3 and the model
downloads for you, then `scripts/cognibud.sh start` runs the app on http://127.0.0.1:8000 (see
`docs/PROJECT-GUIDE.md`, section 2). The commands below are the manual / development route.

```bash
scripts/dev.sh                 # mock vision + backend + frontend (finds uv/node in ~/.local/opt even if not on PATH)
SKIP_VISION=1 scripts/dev.sh   # without the vision service (shows "offline")
```

Or run each service in its own terminal:

```bash
cd vision   && uv run python -m cognibud_vision.main
cd backend  && uv run uvicorn app.main:app --reload
cd frontend && npm run dev
```

## 5. Large-data storage (Data partition)

Models, uploaded documents and ChromaDB go on the 888 GB NTFS **Data** partition (`/dev/sda1`). The source code and the small app database stay on the system disk. Partitions are never formatted or modified.

### Current configuration (set up and verified 2026-11-30)

| Item | Value |
|---|---|
| Partition | `/dev/sda1`, label `Data`, NTFS (kernel `ntfs3` driver), mounted **read-write** at `/media/$USER/Data` with `uid=1000` (your user) |
| Cognibud root | `/media/$USER/Data/cognibud`, containing the `.cognibud-storage` marker |
| Subfolders | `models/` · `uploads/` · `chroma/` |
| Free space | 704 GiB (≈755 GB) at setup time |
| Config | `backend/.env` → `COGNIBUD_STORAGE_DIR=/media/$USER/Data/cognibud` |
| App database | system disk: `~/projects/cognibud/data/cognibud.db` (works without the Data partition) |

Verified: the backend's own config loader resolves the root and reports it available. A 5 MB write/read/checksum/delete test passed in all three subfolders. `/api/status` and the dashboard show **Data storage: Online**.

Check it at any time:
```bash
findmnt /media/$USER/Data                                  # mounted? rw?
curl -s http://127.0.0.1:8000/api/storage | python3 -m json.tool
```

### After a reboot

The partition is **not** mounted automatically. Until it is, the app runs normally but shows Data storage as *Offline*. Mount it with either:
- **Files** → click **Data** in the sidebar, or
- `udisksctl mount -b /dev/sda1`

The app detects it within a few seconds, with no restart.

### Setting it up again from scratch (for reference)

1. Open **Files**, click **Data** in the left sidebar, and enter your password if asked. Ubuntu mounts it at `/media/$USER/Data`. Check it:
   ```bash
   findmnt /media/$USER/Data
   ```
   If the `OPTIONS` column shows `ro`, or Files reports the volume as read-only or "unclean", the NTFS volume was left in a hibernated state by Windows (Fast Startup). Boot Windows, turn off *Control Panel → Power Options → Choose what the power buttons do → Turn on fast startup*, and shut down fully. **Don't** force it with `ntfsfix` or `remove_hiberfile`.
2. Create the Cognibud folder and its marker file:
   ```bash
   cd ~/projects/cognibud
   scripts/init-storage.sh /media/$USER/Data/cognibud
   ```
   The script refuses to run if the target isn't on a separate mounted partition, so it can't write to the system disk by mistake.
3. `backend/.env` already contains `COGNIBUD_STORAGE_DIR=/media/$USER/Data/cognibud`. The dashboard's **Data storage** row turns green within a few seconds; no restart is needed.

**When the partition isn't mounted**, the app still starts normally. Data storage shows *Offline* with the reason, and features that need models or documents (Phase 4+) return a clear 503 error. Everything else keeps working. Mount it in Files again and the app picks it up automatically.

**Optional: mount it automatically at boot.** Open **Disks** (`gnome-disks`), select the 931 GB disk and then the *Data* partition. Choose ⚙ → *Edit Mount Options…*, turn off *User Session Defaults*, turn on *Mount at system startup*, and set the mount point to `/media/$USER/Data`. This only edits `/etc/fstab` and doesn't change the partition.

## GPU (later)

The RTX 3050 is not usable yet: the NVIDIA driver isn't loaded and Secure Boot is on. Everything runs on CPU for now. GPU support will be an opt-in setting.
