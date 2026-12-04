# Jetson setup

> **Status (2026-12-01):** the vision service is installed in `/mnt/jetson_data/cognibud`, running with the real camera, and **starts automatically at boot** (systemd unit `cognibud-vision`, installed 2026-12-01).

## Detected device (surveyed over SSH, read-only, 2026-12-01)

| Item | Value |
|---|---|
| Model | NVIDIA Jetson Nano Developer Kit (string). eMMC boot partitions are present, so this is a **16 GB eMMC Nano module** |
| Software | L4T R32.7.5, **JetPack 4.6.6**, Ubuntu 18.04.6, kernel 4.9.337-tegra |
| CPU / RAM | 4× Cortex-A57 @ 1.48 GHz · **4 GB RAM** (3.2 GB available) · swap: 4 GB file + 2 GB zram |
| Power mode | MAXN · temperatures 26–35 °C at idle |
| Python | 3.6.9 (pip 9, venv module present) · glibc 2.27 |
| OpenCV (system) | 4.1.1 with GStreamer 1.14.5 (Python 3.6 only) |
| **OS disk (eMMC, `/`)** | 14 GB, **only 1.4 GB free (90% used)**. Install nothing here. |
| **microSD (`/mnt/jetson_data`)** | 30 GB ext4 (`JETSON_DATA`), **17 GB free**. Cognibud goes here. |
| Existing on the SD card | `jetson-camera/`, `study-assistant/`, `cuda-ws/`, Docker data root, 4 GB swapfile. Docker image `nvcr.io/nvidia/l4t-ml:r32.7.1-py3` (5.67 GB), not needed by Cognibud. **Left untouched.** |
| Network | USB device mode: `l4tbr0` 192.168.55.1. `eth0` has no cable, no Wi-Fi adapter detected. **No internet access.** |
| Desktop | GNOME (`gdm3`) running. It uses RAM and could be turned off later to free memory. |
| Login | user `nvidia` (password to be changed by the owner; never stored in this repo) |
| Camera | **Lenovo 300 FHD** (USB `17ef:4831`, `/dev/video0`, `uvcvideo`). Tested: 30 fps at 640×480 MJPEG and 1280×720 MJPEG |

## What this means

| Concern | Impact | Plan |
|---|---|---|
| Python 3.6 | Current FastAPI/Pydantic v2 need ≥3.8. The contracts need ≥3.9. | User-space **Python 3.10** (python-build-standalone, needs glibc ≥2.17: OK) under `/mnt/jetson_data/cognibud`. The system Python is left alone. |
| No internet on the Nano | Can't `pip install` on the device. | **Offline install:** download aarch64 wheels and the Python build on the laptop, then copy them over the USB link with `scp`/`rsync`. Alternatives (need decisions or sudo): plug in Ethernet, add a Wi-Fi adapter, or share the laptop's internet over USB (needs sudo on the laptop). |
| eMMC nearly full | Any install on `/` risks filling the OS disk. | Everything goes in `/mnt/jetson_data/cognibud`. Logs rotate. Caches are redirected there too (`UV_CACHE_DIR` etc.). |
| glibc 2.27 | Many recent aarch64 wheels need glibc ≥2.28. | Pin to versions that ship `manylinux2014_aarch64` wheels. Check each one on the device. |
| **MediaPipe** | Very likely not installable (glibc/Python). | OpenCV **YuNet** face detector plus an ONNX landmark model (via `onnxruntime`), with `opencv-python-headless`. Decide after testing on the device. |
| CPU-only vision | Limited compute. | Capture at 640×480 MJPEG, run inference on ~320×240, target 5 Hz. The GPU is optional. |
| Camera | The Lenovo 300 is UVC, so it works with the stock `uvcvideo` driver and plain OpenCV V4L2. | Plug it into a Nano USB port. It should appear as `/dev/video0`. |
| Power | Under load the Nano browns out on weak supplies. | Use a 5 V / 4 A barrel jack (J48 jumper) if available. |

## Installed layout

```
/mnt/jetson_data/cognibud/          (owned by nvidia; created once with sudo)
├── bin/uv                          uv 0.13.10 (static aarch64)
├── python/python/                  Python 3.12.16 (python-build-standalone)
├── venv/                           opencv-contrib-python-headless 5.1, numpy 2.2.6, FastAPI, cognibud-vision
├── models/                         face_detection_yunet_2023mar.onnx, lbfmodel.yaml, object_detection_nanodet_2022nov.onnx
├── state/calibration.json          per-user calibration (survives restarts)
├── vision.env                      settings + API token (chmod 600, never committed)
├── run-vision.sh                   start script
├── cognibud-vision.service         systemd unit (copied, not yet installed)
├── bundle/                         offline install bundle (can be deleted after install)
└── logs/
```

Disk use: about 266 MB for Python and the venv, 55 MB for models, 105 MB for the bundle. The eMMC is untouched.

## Install / update (from the laptop)

The Nano has no internet, so `scripts/jetson-deploy.sh` downloads everything on the laptop and copies it over USB:

```bash
scripts/jetson-deploy.sh all       # = bundle + push + install
```

- **bundle**: Python, uv and aarch64 `manylinux2014` wheels, plus Cognibud's own wheels. Stored on the laptop's Data partition, with uv and Python checked against their SHA-256 sums.
- **push**: `rsync` the bundle and models to the Nano.
- **install**: offline venv install on the Nano. Doesn't touch `vision.env` or `state/`.

The first install needed `sudo mkdir -p /mnt/jetson_data/cognibud && sudo chown nvidia: /mnt/jetson_data/cognibud`.

After updating, restart the service: `sudo systemctl restart cognibud-vision` (once autostart is installed), or kill and re-run `run-vision.sh`.

## Autostart at boot (one-time, run by you on the Nano)

```bash
ssh nvidia@192.168.55.1
sudo cp /mnt/jetson_data/cognibud/cognibud-vision.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cognibud-vision
systemctl status cognibud-vision --no-pager     # should say "active (running)"
```

The unit waits for the SD card to mount and keeps retrying until the USB network address exists. The camera only switches on while monitoring is active.

## Configuration

`/mnt/jetson_data/cognibud/vision.env`:

| Variable | Value |
|---|---|
| `COGNIBUD_VISION_HOST` | `192.168.55.1`: only reachable over the USB link |
| `COGNIBUD_VISION_API_TOKEN` | shared secret; the same value is in the laptop's `backend/.env` as `COGNIBUD_VISION_TOKEN` |
| `COGNIBUD_VISION_SOURCE` | `camera` (or `mock`) |
| `COGNIBUD_VISION_CAMERA_DEVICE` | `0` |
| `COGNIBUD_VISION_MODELS_DIR` / `_STATE_DIR` | `/mnt/jetson_data/cognibud/models` / `state` |

Thresholds (gaze tolerance, notes zone, eye thresholds) can be changed at runtime via `PUT /v1/config`.

## Clock

The Nano has no internet, no NTP and **no clock battery**, so its clock resets (to about August 2026) at every power-off. It was set from the laptop with `sudo date -s @<laptop epoch>`. After a reboot, run this from the laptop:

```bash
ssh nvidia@192.168.55.1 "sudo date -u -s @$(date +%s)"
```

Nothing depends on it. The backend reports the offset (`clock_offset_s`) and timestamps stored data with the laptop clock, so drift doesn't corrupt history.

## Measured performance (2026-12-01, MAXN, idle desktop running)

| Metric | Value |
|---|---|
| Frames analysed | 15–20 fps (640×480 capture, detection at 320×240) |
| YuNet face detection | ~15 ms (54 ms at full 640×480, which is why it's downscaled) |
| LBF 68 landmarks | ~10 ms |
| Engagement samples | 5.0 Hz |
| CPU | ~120% of 400% (about 1.2 cores) |
| RAM | ~190 MB resident |
| Temperature | ~29 °C CPU (no throttling) |
| Camera + model start-up | ~3 s (LBF model is 54 MB) |

**Not yet validated with a person sitting in the normal study position:** blink counting, eye-closure detection, gaze tolerance, notes zone. See the guided test in roadmap.md.
