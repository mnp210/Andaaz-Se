# Andaaz Se Backend

FastAPI backend and independent SQLite background worker for the Andaaz Se family-recipe preservation application, developed for **AWS Winter Hacks 2026**. It includes local SQLite persistence, local or Amazon S3 video storage, FFmpeg/ffprobe audio and timestamped frame extraction, local AI providers (Faster-Whisper, Ollama), Strands Agents orchestration, and deterministic mock processing (`PIPELINE_MODE=mock`) without AWS credentials.

## Requirements

- Python 3.12+
- FFmpeg & ffprobe (required when `PIPELINE_MODE=media` or `MEDIA_EXTRACTION_ENABLED=true`; optional in default `PIPELINE_MODE=mock`)

## Installing FFmpeg & ffprobe on Windows

If `ffmpeg` and `ffprobe` are not yet installed on your Windows machine:

1. **Recommended (WinGet):**
   ```powershell
   winget install --id Gyan.FFmpeg -e
   ```
   *(Open a new PowerShell window afterwards so the updated user `PATH` takes effect.)*
2. **Alternative (Custom directory without changing system `PATH`):**
   Extract an official Windows release build (e.g. to `C:\tools\ffmpeg\bin\`) and set explicit binary paths in `backend/.env`:
   ```env
   FFMPEG_PATH=C:\tools\ffmpeg\bin\ffmpeg.exe
   FFPROBE_PATH=C:\tools\ffmpeg\bin\ffprobe.exe
   ```
3. **Verify accessibility:**
   ```powershell
   ffmpeg -version
   ffprobe -version
   ```
   Or verify through the backend configuration from `backend/`:
   ```powershell
   .\.venv\Scripts\python.exe -c "from app.config import get_settings; from app.processing import FFmpegMediaService; print(FFmpegMediaService.from_settings(get_settings()).verify_binaries())"
   ```

## Setup (Local Virtual Environment)

### One-Click Windows Launcher (Recommended)

From `backend/` (`%PROJECT_ROOT%\backend`), double-click (or run in PowerShell/CMD):

- **`run.bat`** — Auto-creates `.venv` & `.env` if missing, starts **both** the FastAPI API server (`http://127.0.0.1:8000`) and the independent SQLite background worker, waits for `/api/v1/health`, and opens Swagger UI (`http://127.0.0.1:8000/docs`).
- **`run-standard.bat`** — Same 1-click launch with `PIPELINE_MODE=standard` (real FFmpeg audio/frame extraction + offline mock transcription, visual analysis, deterministic alignment, and evidence-grounded recipe synthesis).
- **`stop.bat`** — Cleanly stops the running API server and background worker.

Background/headless flags via PowerShell (from `backend/`):
```powershell
.\scripts\start.ps1 -Detached -NoBrowser
.\scripts\stop.ps1
```

### Manual Setup

From `backend/`:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

## Run the API Server (Terminal 1)

From `backend/`:

```powershell
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

## Run the Background Worker (Terminal 2)

From `backend/` (shares `DATABASE_URL` and `STORAGE_BACKEND` with the API server):

```powershell
python -m app.worker.main
```

Optional single-pass mode:

```powershell
python -m app.worker.main --once
```

## Pipeline Modes & Media Extraction

- `PIPELINE_MODE=mock` (default, `MEDIA_EXTRACTION_ENABLED=false`): Runs the deterministic mock recipe lifecycle without requiring FFmpeg or AWS. Set `MEDIA_EXTRACTION_ENABLED=true` to execute real FFmpeg probing, FLAC audio extraction, and timestamped JPEG frame extraction prior to mock recipe generation.
- `PIPELINE_MODE=media`: Isolated Task 06 media-extraction development mode — runs FFmpeg/ffprobe probing, FLAC audio extraction, timestamped JPEG frame extraction, and `MediaArtifactManifest` persistence (`videos/{video_id}/manifest.json`).
- `PIPELINE_MODE=standard`: Integrated production pipeline (media extraction → speech transcription via `TRANSCRIPTION_PROVIDER=mock|local_whisper|aws_transcribe` storing `videos/{video_id}/transcript.json` → multimodal visual analysis via `VISUAL_ANALYSIS_PROVIDER=mock|ollama|aws_bedrock` storing `videos/{video_id}/visual_analysis.json` → deterministic speech-to-visual alignment storing `videos/{video_id}/alignment.json` → evidence-grounded recipe generation & strict validation via `RECIPE_GENERATION_PROVIDER=mock|ollama|aws_bedrock` → idempotent SQLite persistence & readback verification → `status="completed"` with a valid non-null `recipe_id`). Strictly enforces `D-023`: a job becomes `completed` only after recipe generation, source-evidence validation, and verified persistence succeed.

## Stage 2 Local-First Hybrid AI (Zero Cost, Offline)

To run real local AI models with zero cloud/API cost (`CLOUD_AI_ENABLED=false`, `PAID_AI_ENABLED=false`, `ALLOW_CLOUD_FALLBACK=false`):

1. **Install Ollama on Windows** (for local vision & recipe LLM inference):
   ```powershell
   winget install --id Ollama.Ollama -e
   ```
2. **Pull the Stage 2 models:**
   ```powershell
   ollama pull qwen2.5vl:3b
   ollama pull qwen2.5:3b
   ```
3. **Start local Ollama inference** (if not already running as a Windows background service):
   ```powershell
   ollama serve
   ```
4. **Configure `backend/.env`** (keep `mock` for Stage 1 / CI; switch to local AI when ready):
   ```env
   PIPELINE_MODE=standard
   TRANSCRIPTION_PROVIDER=local_whisper
   VISUAL_ANALYSIS_PROVIDER=ollama
   RECIPE_GENERATION_PROVIDER=ollama
   LOCAL_WHISPER_MODEL=small
   LOCAL_WHISPER_DEVICE=cpu
   LOCAL_WHISPER_COMPUTE_TYPE=int8
   OLLAMA_BASE_URL=http://localhost:11434
   OLLAMA_VISION_MODEL=qwen2.5vl:3b
   OLLAMA_TEXT_MODEL=qwen2.5:3b
   OLLAMA_MAX_FRAMES_PER_REQUEST=4
   OLLAMA_KEEP_ALIVE=0s
   OLLAMA_NUM_CTX=8192
   ```
   *(On 4 GB VRAM GPUs such as RTX 3050 Laptop GPU, `LOCAL_WHISPER_DEVICE=cpu` with `int8`, `OLLAMA_KEEP_ALIVE=0s`, and `OLLAMA_NUM_CTX=8192` prevents VRAM contention and ensures 4-frame vision batches fit cleanly within Ollama's context window.)*
5. **Run the local AI benchmark** (from `backend/`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\benchmark_local_ai.py --whisper-device cpu
   ```

## API v1 Endpoints

- `GET /api/v1/health` — Service health check.
- `POST /api/v1/videos` — Upload cooking video (`multipart/form-data`, field `file`).
- `POST /api/v1/videos/{video_id}/process` — Enqueue processing job idempotently in SQLite.
- `GET /api/v1/jobs/{job_id}` — Poll job status, stage, progress (`0..100`), resulting `recipe_id`, and structured `{code, message}` `error` on failure (`D-027`).
- `GET /api/v1/recipes/{recipe_id}` — Retrieve schema-validated public recipe JSON (`quantity_status` in `observed|spoken|inferred|not_observable`, usable-URL-only `evidence_frames`, non-null `language`/`summary`/`original_speech`).

Interactive OpenAPI docs (development mode): `http://127.0.0.1:8000/docs`

## Storage Backend (local or Amazon S3)

`STORAGE_BACKEND=local` (default) stores videos and extracted artifacts under `MEDIA_DIR` and needs no AWS credentials.
`STORAGE_BACKEND=s3` uses a **private** S3 bucket (`S3_BUCKET`, `AWS_REGION`) with credentials from
boto3's default chain (profile, env vars, or IAM role) — never from `.env`. The API and worker must use the
same setting. See [docs/AWS_SETUP.md](../docs/AWS_SETUP.md) for bucket, IAM and cost guidance, and
[docs/FRONTEND_COMPATIBILITY_REPORT.md](../docs/FRONTEND_COMPATIBILITY_REPORT.md) for frontend integration compatibility notes.

## Export Synchronized API Contracts

From `backend/`:

```powershell
.\.venv\Scripts\python.exe -m app.contracts
```

## Local Frontend Integration

For the full local stack (FastAPI backend + independent worker + Next.js frontend), double-click `..\START-ANDAAZ-SE.bat` at the project root (with `..\STOP-ANDAAZ-SE.bat`, `..\RESTART-ANDAAZ-SE.bat`, and `..\scripts\status.ps1`).

To run the Next.js frontend manually alongside this backend, configure `../frontend/.env.local`:

```env
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
NEXT_PUBLIC_USE_MOCK_API=false
```

Ensure `CORS_ORIGINS=["http://localhost:3000"]` (the default) is active in `backend/.env`, start the backend (`.\run.bat` or separate Uvicorn + worker terminals), and run `npm run dev` (or `npm run build && npm run start`) inside `frontend/`.

## Run Tests

From `backend/`:

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs
```
