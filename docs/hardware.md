# Hardware record and Phase 0 findings

Last updated: 2026-11-30. "Measured" means it was observed on the machine. "Estimate" means it hasn't been benchmarked yet.

## Laptop: Acer Nitro 5 AN515-57

| Item | Value | Source |
|---|---|---|
| CPU | Intel i5-11400H, 6C/12T, AVX2 + AVX-512 (incl. VNNI) | measured (`/proc/cpuinfo`) |
| RAM | 16 GB (about 8 GB available with the desktop and browser open) | measured (`free`) |
| GPU | RTX 3050 Mobile (GA107M), **driver not loaded**, Secure Boot on | measured (`lspci`, no `/proc/driver/nvidia`) |
| OS | Ubuntu 24.04.4, kernel 7.0.0-30 | user |
| Python | 3.12.3 (no `python3-venv` / `pip`, so uv is used) | measured |

### Local LLM expectations (CPU-only), estimates to confirm with a benchmark

Generation speed on CPU is limited by memory bandwidth. Prompt processing (prefill) is limited by compute.

| Model class (Q4 GGUF) | File size | Generation | Prefill | 2,000-token RAG prompt → first token |
|---|---|---|---|---|
| ~1B | ~0.8 GB | ~25–40 tok/s | ~300 tok/s | ~5–8 s |
| ~3B (Llama 3.2 3B, Qwen 3B-class) | ~2.0 GB | ~10–15 tok/s | ~60–150 tok/s | **~15–30 s** |
| ~4B (Gemma 3 4B) | ~2.5 GB | ~7–12 tok/s | ~50–100 tok/s | ~20–40 s |

**Consequence:** on CPU, the wait before the first answer token matters more than generation speed. The plan is to keep RAG prompts small (3–4 chunks of about 250–300 words), stream every response, and generate quizzes 2–3 questions at a time. If the RAM is single-channel (common in this model's factory configuration), generation will be roughly half as fast.

**GPU:** the RTX 3050 Mobile has 4 GB of VRAM. A 3B Q4 model fits entirely, giving an estimated 5–10× faster generation and much faster prefill. Fixing the driver before the final demo would help a lot. It's optional for development. *(Postponed by user. Nothing has been changed.)*

### Storage

| Partition | Size | FS | Mounted | Notes |
|---|---|---|---|---|
| `sda3` | 42.5 GB | ext4 | `/` | **~17 GB free**. Holds code, venvs and the small app SQLite DB. |
| `sda1` "Data" | 888 GB | NTFS | no (mount in Files) | **Chosen** for models, uploads and Chroma: `/media/$USER/Data/cognibud` |
| `nvme0n1p3` "Acer" | 236 GB | NTFS | no | Has an ESP + MSR + recovery partition next to it, so **this looks like a Windows install**. Avoid writing to it if Windows is still used. |

Partitions were not modified. Setup steps are in [setup-laptop.md §5](setup-laptop.md#5-large-data-storage-data-partition). If Windows is dual-booted, turn off Windows Fast Startup, or Linux will mount the NTFS volume read-only. ChromaDB on NTFS should work. If it ever has file-locking problems there, `COGNIBUD_CHROMA_DIR` can move just Chroma back to ext4.

### Storage budget for upcoming phases (estimates)

| Component | Approx. size | Phase |
|---|---|---|
| Phase 1 tools + deps (installed) | ~0.6 GB (**measured**) | 1 |
| LLM runtime: `llama.cpp` server (CPU build), **chosen** | ~0.05–0.1 GB | 4 |
| 1–2 GGUF models (3–4B, Q4) | 2–5 GB | 4 |
| Embeddings via ONNX (`fastembed` + bge-small), *no PyTorch* | ~0.25 GB | 4 |
| ChromaDB + deps | ~0.2–0.3 GB | 4 |
| PyMuPDF + python-docx | ~0.06 GB | 4 |
| faster-whisper + `distil-small.en` (or `base.en`) | ~0.45 GB (0.25 GB) | 6 |
| Piper + one voice | ~0.1 GB | 6 |
| **Total** | **~4–9 GB** | |

PyTorch is deliberately avoided. `sentence-transformers` would pull in CPU torch (~1 GB), or CUDA torch (~5 GB or more).

## Jetson: Jetson Nano 4 GB, 16 GB eMMC module (surveyed 2026-12-01)

JetPack 4.6.6 / Ubuntu 18.04 / Python 3.6.9. The OS is on the eMMC (1.4 GB free). The 32 GB microSD is mounted at `/mnt/jetson_data` (17 GB free), and Cognibud will be installed there. The Nano has no internet access, so the install will be offline over the USB link. Full details are in [setup-jetson.md](setup-jetson.md).

## Camera

**Lenovo 300 FHD webcam** (USB, UVC class, 1080p30, MJPEG/YUY2, built-in mic). Driver-free on Linux (`uvcvideo`). It plugs into the Nano. It is not connected yet; it will show up as `/dev/video0`. For processing: 640×480 MJPEG capture, about 320×240 for inference. Mount it on top of the monitor, centred and level with your eyes, so "looking at the screen" means a roughly frontal face.
