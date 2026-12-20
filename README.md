# Andaaz Se

**Andaaz Se — Every family recipe has an andaaz. Let's preserve it.**

[![AWS Winter Hacks 2026](https://img.shields.io/badge/AWS%20Winter%20Hacks-2026-FF9900)](#aws-winter-hacks-2026)
[![Backend tests](https://img.shields.io/badge/backend%20tests-155%20passed-brightgreen)](#testing)
[![Frontend tests](https://img.shields.io/badge/frontend%20tests-104%20passed-brightgreen)](#testing)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB)](#requirements)
[![Next.js](https://img.shields.io/badge/Next.js-16.5.3-black)](Frontend/package.json)

Andaaz Se is our project for **AWS Winter Hacks 2026**. It turns a cooking video into a grounded,
evidence-backed recipe card. It keeps the cook's own words, timestamps every step against the
original recording, and never invents quantities that were never measured. The app runs
local-first today. Its AWS integration path is built around Amazon S3, Amazon Transcribe, Amazon
Bedrock and the Strands Agents SDK.

---

## Project Demo

[![Andaaz Se — AWS Winter Hacks 2026 project demo thumbnail](https://i.ytimg.com/vi/Vl9sYHAJHTU/hqdefault.jpg)](https://youtu.be/Vl9sYHAJHTU)

**[Watch the Andaaz Se — AWS Winter Hacks 2026 Project Demo](https://youtu.be/Vl9sYHAJHTU)**

The official AWS Winter Hacks 2026 demo shows the Andaaz Se local-first implementation:

- Upload a family cooking video.
- Extract cooking instructions from the recording.
- Organise the result into ingredients and step-by-step instructions.
- Connect spoken instructions with visual cooking context from the recording.
- Preserve uncertainty instead of inventing measurements.

The video also presents the AWS integration architecture that is being prepared. It is **not** a
live AWS deployment.

---

## Contents

- [Project Demo](#project-demo)
- [Team](#team)
- [AWS Winter Hacks 2026](#aws-winter-hacks-2026)
- [The problem](#the-problem)
- [What it does](#what-it-does)
- [Screenshots](#screenshots)
- [Architecture (local-first)](#architecture-local-first)
- [Local AI architecture](#local-ai-architecture)
- [AWS architecture and integration status](#aws-architecture-and-integration-status)
- [Technology stack](#technology-stack)
- [Project directory structure](#project-directory-structure)
- [Requirements](#requirements)
- [Setup](#setup)
- [Ollama installation and model configuration](#ollama-installation-and-model-configuration)
- [Environment variables](#environment-variables)
- [API endpoints](#api-endpoints)
- [Testing](#testing)
- [Current limitations](#current-limitations)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [Project context](#project-context)

---

## Team

**Team: Shadow Garden**

Andaaz Se is built and maintained by the Shadow Garden team for **AWS Winter Hacks 2026**.

---

## AWS Winter Hacks 2026

Andaaz Se is our submission for **AWS Winter Hacks 2026**.

**The problem.** Indian family cooking is mostly not written down. It lives in memory and in
spoken phrases such as *"thoda sa tel"* and *"andaaz se namak"* — a little oil, salt by feel. See
[The problem](#the-problem) for the full description.

**Who it is for.** Families who want to keep a parent's or grandparent's cooking knowledge, home
cooks who want to follow a family recipe, and anyone who documents regional home cooking from
recordings.

**Our solution.** Andaaz Se takes a cooking video and produces a structured recipe card that is
tied to the recording. Spoken instructions are transcribed word for word, timestamped frames are
analysed for visual observations, and each ingredient and each step must cite the transcript
segments and/or the visual observations that support it.

**What is different.**

- **Temporal multimodal grounding.** Every recipe step is anchored in time. The step cites the
  spoken words from that moment and the visual observations from frames at that timestamp, not a
  general summary of the video.
- **Quantity honesty.** Spoken quantities are kept as numbers. Approximate or unmeasured quantities
  ("thoda", "swaad anusaar", "andaaz se") stay unquantified. The system never fills in a number
  that the cook did not say.
- **Strict evidence validation.** Generated recipes pass Pydantic validation and a source-evidence
  check. Citations to transcript segments or frames that do not exist are rejected, and the job
  fails cleanly instead of storing a weak recipe.
- **Local-first and AWS-ready.** The full pipeline runs offline with Faster-Whisper, Ollama and
  Strands Agents at zero cloud cost. The AWS adapters use the same interfaces, so switching a
  provider is a configuration change.

**Role of AWS services and open-source technology.**

| Technology | Role in Andaaz Se | Current status |
|---|---|---|
| Amazon S3 | Private bucket storage for videos, FLAC audio, timestamped frames, transcripts and manifests; presigned GET URLs for playback | Adapter `S3VideoStorage` (`backend/app/services/s3_storage.py`), mock-based tests. Live AWS not verified. |
| Amazon Transcribe | Batch speech transcription of Hindi/Hinglish audio (`hi-IN`, FLAC from S3) | Adapter `AWSTranscribeService`, mock-based tests. Live AWS not verified. |
| Amazon Bedrock | Converse API for visual frame analysis and evidence-grounded recipe generation | Adapters `AWSBedrockVisualAnalysisService` and `BedrockRecipeGenerationService`, mock-based tests. Model approval (`D-008`) is pending. Live AWS not verified. |
| Strands Agents SDK | Orchestration of the pipeline stages as ordered agent tools | `StrandsRecipeOrchestrator` in `backend/app/services/strands_orchestrator.py`. It runs locally with `DeterministicPipelineModel` and makes no cloud call. |

All AWS adapters are implemented and tested against mocks only. **Live authenticated AWS access,
live inference and cloud deployment have not been verified.** Cloud providers stay disabled unless
both `CLOUD_AI_ENABLED=true` and `PAID_AI_ENABLED=true` are set. Details are in
[AWS architecture and integration status](#aws-architecture-and-integration-status).

---

## The problem

Most Indian home cooking is not written down. It is passed on as *"thoda sa tel"*, *"andaaz se
namak"*, *"jab tak brown ho jaye"* — a little oil, salt by feel, until it turns brown. Recipes live
in memory and in voice notes, and they disappear when the person who cooks them is no longer there
to ask.

Written recipe apps force measured quantities and lose the real thing: the cook's voice, the
visible cues ("until the tadka crackles"), and the honest uncertainty of *andaaz se*.

**Andaaz Se** keeps that honesty. Quantities that were spoken explicitly are recorded as numbers.
Approximate quantities ("thoda", "swaad anusaar", "andaaz se") stay marked as unquantified. Every
ingredient and step must cite transcript segments and/or visual observations from the video.

---

## What it does

1. The user uploads a cooking video in the web app.
2. The backend stores it locally, extracts audio (FLAC) and timestamped JPEG frames with
   FFmpeg/ffprobe.
3. The background worker transcribes the speech, analyses the frames, aligns speech with visuals,
   generates a structured recipe, validates it against the source evidence, and stores it in
   SQLite.
4. The Next.js frontend shows the recipe next to the original video. Clicking a step seeks the
   video to that moment and displays the supporting evidence frames.

### Main features

- Video upload with validation (MP4/MOV/AVI/MKV/WebM, size and duration limits).
- Asynchronous job pipeline with stage/progress tracking, retries, heartbeats and crash recovery.
- Timestamped, word-level speech transcription that preserves the spoken language verbatim.
- Bounded visual frame analysis with frame-manifest evidence references.
- Deterministic speech-to-visual alignment (no external AI call).
- Strict evidence validation (Pydantic schemas) for every generated recipe.
- "Quantity honesty": explicit, approximate, or unquantified — never fabricated numbers.
- Temporal multimodal grounding: each step cites spoken words and timestamped visual observations
  for that moment in the recording.
- Next.js 16 frontend: landing/upload, processing timeline, recipe view, video player with
  step seeking and evidence gallery.
- Local-first operation: zero AWS credentials needed. Optional AWS adapters are prepared.

---

## Screenshots

The images below are QA screenshots of the Next.js frontend running in **demo mode** (built-in
mock API fixtures, simulated processing). They show the real UI layout, not a live AI run.
More are in [Frontend/docs/stage-5-qa/](Frontend/docs/stage-5-qa/). Demo videos in the local
pipeline were produced by the synthetic test clip, which is intentionally excluded from Git.

| Landing and upload | Recipe view |
|---|---|
| ![Landing page with a selected recording](Frontend/docs/stage-5-qa/01-desktop-1440-recording-selected.png) | ![Recipe view with warnings, video player and timed steps](Frontend/docs/stage-5-qa/02-desktop-1440-recipe.png) |

---

## Architecture (local-first)

```text
Cooking Video
     |
     v
FastAPI Upload API  (POST /api/v1/videos)
     |
     v
Local Video Storage  (backend/media, or Amazon S3 when STORAGE_BACKEND=s3)
     |
     v
FFmpeg / FFprobe     (probe -> audio.flac -> timestamped JPEG frames -> manifest.json)
     |
     +-----------------------------+
     |                             |
     v                             v
Audio Extraction                Timestamped Frames
 (audio.flac)                   (frames/*.jpg + manifest)
     |                             |
     v                             v
Faster-Whisper                  Ollama Visual Analysis
(local_whisper)                 (qwen2.5vl:3b)
     |                             |
     +--------------+--------------+
                    |
                    v
        Deterministic Alignment
        (speech <-> visual, no AI call)
                    |
                    v
        Strands Agents Orchestrator
        (StrandsRecipeOrchestrator + DeterministicPipelineModel)
                    |
                    v
        Ollama Recipe Generation
        (qwen3:4b-instruct)
                    |
                    v
        Pydantic + Evidence Validation
                    |
                    v
        SQLite Database (backend/andaaz_se.db)
                    |
                    v
        Next.js Frontend (http://localhost:3000)
```

The API and the worker are separate OS processes that share the same SQLite database (WAL mode)
and the same storage directory. The upload endpoint only queues a job; the worker
(`python -m app.worker.main`) does all processing.

---

## Local AI architecture

Andaaz Se can run the full pipeline **locally, offline and with zero cost**. No AWS account or
credentials are needed. The three local AI components are separate and configured independently.

### A. Local transcription — Faster-Whisper (`local_whisper`)

Implementation: `backend/app/services/local_whisper.py` (`LocalWhisperTranscriptionService`).

- FFmpeg extracts the audio track of the video to mono 16 kHz **FLAC**
  (`videos/{video_id}/audio/audio.flac`). Amazon Transcribe also requires FLAC, so both the local
  and AWS paths share this artifact.
- `faster-whisper` (CTranslate2) loads the configured model and transcribes the local FLAC copy.
- The model is `LOCAL_WHISPER_MODEL=small`, with `LOCAL_WHISPER_DEVICE` (`auto`/`cpu`/`cuda`) and
  `LOCAL_WHISPER_COMPUTE_TYPE=int8`. The project's local `.env` profile uses `cpu` + `int8` so the
  small GPU does not have to hold Whisper and Ollama models at the same time.
- Transcription runs with `task="transcribe"` (no translation to English), `word_timestamps=True`
  and `vad_filter=True`. It preserves the spoken words verbatim, including Devanagari script where
  the model produces it.
- `TRANSCRIBE_LANGUAGE_CODE=hi-IN` is the configured fallback language label. Faster-Whisper
  auto-detects the language on each file; the detected language (mapped to a BCP-47 code) is
  recorded in the transcript metadata and in `language_code`.
- The output is a schema-validated `TranscriptDocument` with word-level `items` (words and
  punctuation separated), timestamped `segments`, optional confidence values (kept `null` when the
  model does not provide them), and provenance metadata (`provider="local_whisper"`).
- Silent videos (no audio stream) produce a valid empty/silent transcript instead of failing.
- The transcript is stored as `videos/{video_id}/transcript.json` and is read by the alignment and
  recipe-generation stages.

**Not claimed:** multilingual code-switching accuracy has not been benchmarked. Hindi/Hinglish
with kitchen noise and regional accents can reduce accuracy, so downstream stages treat the
transcript as noisy evidence.

### B. Local visual analysis — Ollama (`OllamaVisualAnalysisService`)

Implementation: `backend/app/services/ollama_ai.py` (`OllamaVisualAnalysisService`).

- Talks to a local Ollama server over its HTTP API (`POST {OLLAMA_BASE_URL}/api/chat`),
  `stream=false`, `format="json"`, `temperature=0.0`, `keep_alive=OLLAMA_KEEP_ALIVE`.
- The configured model is **`qwen2.5vl:3b`** (`OLLAMA_VISION_MODEL`). This is a separate model from
  the recipe-generation model.
- Extracted frames from `manifest.json` are sorted by timestamp and sent in bounded batches of
  `OLLAMA_MAX_FRAMES_PER_REQUEST` (default 4) as base64 images. Each frame must be within
  `OLLAMA_MAX_IMAGE_BYTES`.
- The prompt lists the exact `frame_key` (storage key) and timestamp for every frame in the batch.
  The model returns JSON observations about visible ingredients, utensils, cooking actions and
  cooking-stage observations, each citing a frame key and timestamp.
- Observations are validated with Pydantic **and** checked against the frame manifest
  (`validate_observations_against_manifest`). References to frames that were not supplied are
  rejected.
- HTTP errors are mapped to safe error codes (`OLLAMA_UNAVAILABLE`, `OLLAMA_MODEL_NOT_FOUND`,
  `OLLAMA_TIMEOUT`, `OLLAMA_BAD_REQUEST`, ...). A missing model returns a message telling the user
  to run `ollama pull <model>`. There is no automatic fallback to another provider.
- Timeout and retries are controlled by `OLLAMA_TIMEOUT_SECONDS` (480) and `OLLAMA_MAX_RETRIES`
  (2); context size by `OLLAMA_NUM_CTX` (8192).
- The result is stored as `videos/{video_id}/visual_analysis.json` with
  `provider="ollama"` and `model_id="qwen2.5vl:3b"`.

### C. Local recipe generation — Ollama (`OllamaRecipeGenerationService`)

Implementation: `backend/app/services/ollama_ai.py` (`OllamaRecipeGenerationService`).

- Receives the stored transcript, visual analysis and alignment documents, serialised into a
  bounded evidence payload (`build_evidence_prompt_payload`, limited by
  `BEDROCK_RECIPE_MAX_INPUT_CHARS`).
- Calls the same Ollama `/api/chat` endpoint with `format=<strict JSON schema>`, `temperature=0.0`,
  and the configured model **`qwen3:4b-instruct`** (`OLLAMA_TEXT_MODEL`). It is a different model from the
  vision model above.
- The prompt requires every ingredient and step to cite real source segment indices and/or
  observation IDs, keeps the original spoken instruction (`original_speech`) for each step, and
  forbids inventing quantities: spoken quantities become numeric values with
  `quantity_status="spoken_explicit"`; "andaaz se" / "thoda" / "swaad anusaar" stay `null` and
  marked as unquantified.
- The model output is parsed strictly (no silent repair) into `GeneratedRecipeDraft`, then goes
  through `validate_and_build_recipe_response`: Pydantic schema validation, evidence-citation
  validation against the real transcript/visual/alignment data, and `PersistedRecipe` validation.
- Truncated output, invalid JSON and failed evidence validation raise explicit errors and the job
  fails cleanly instead of storing a weak recipe.
- The result is saved to SQLite and served by `GET /api/v1/recipes/{recipe_id}`.

### D. Orchestration — Strands Agents (`StrandsRecipeOrchestrator`)

Implementation: `backend/app/services/strands_orchestrator.py`.

- Uses the official `strands-agents` SDK (`Agent`, `@tool`, `Model`) to run the four AI stages as
  ordered specialist tools:
  1. `transcribe_audio`
  2. `analyze_visual_frames`
  3. `align_speech_and_visual`
  4. `generate_and_validate_recipe`
- The worker uses `DeterministicPipelineModel`, a Strands `Model` that invokes the next tool in
  the fixed order without any external AI call. **The deterministic model is not an Ollama model**
  and it does not call Bedrock. Ollama is called only by the visual-analysis and recipe-generation
  services behind the tools.
- A `BedrockModel` orchestration path exists in the class (`strands_bedrock`) but the worker
  factory (`build_worker_runner`) constructs `StrandsRecipeOrchestrator()` with the deterministic
  model.
- `WorkerRunner` keeps infrastructure responsibilities: atomic job claiming in SQLite,
  heartbeats, stale-job recovery, retries up to `WORKER_MAX_ATTEMPTS`, and stage persistence.
- If a validated artifact (transcript, visual analysis, alignment, recipe) already exists for a
  video, the pipeline reuses it instead of calling the model again.
- Setting `ORCHESTRATION_PROVIDER=direct` bypasses Strands and runs the same stages directly.

---

## AWS architecture and integration status

For AWS Winter Hacks 2026, Andaaz Se uses AWS as its planned cloud path: Amazon S3 for storage,
Amazon Transcribe for speech transcription, Amazon Bedrock for visual analysis and recipe
generation, and the Strands Agents SDK for orchestration. The codebase contains real AWS adapters.
**Live authenticated AWS integration has not been verified yet**: AWS customer verification and CLI authentication are pending, and no live AWS
inference or end-to-end AWS processing has been executed. Treat the AWS column as *prepared and
unit-tested with mocks*, not as a working deployment.

| AWS component | Responsibility | Adapter |
|---|---|---|
| Amazon S3 | Private video and media storage (`videos/{video_id}/...` keys), presigned GET URLs | `StorageBackend=s3`, `backend/app/services/s3_storage.py` |
| Amazon Transcribe | Cloud speech transcription of private S3 FLAC audio (`hi-IN`, batch) | `TRANSCRIPTION_PROVIDER=aws_transcribe`, `AWSTranscribeService` |
| Amazon Bedrock | Visual analysis and evidence-grounded recipe generation via Converse API | `VISUAL_ANALYSIS_PROVIDER=aws_bedrock`, `RECIPE_GENERATION_PROVIDER=aws_bedrock` |
| Strands Agents | Workflow orchestration (`StrandsRecipeOrchestrator`) | `backend/app/services/strands_orchestrator.py` |
| FastAPI + worker | Backend API and background processing worker | `backend/app/main.py`, `backend/app/worker/` |

Status details:

- **Implemented and verified locally:** the AWS adapters themselves (S3 storage, Transcribe,
  Bedrock Converse clients, error mapping, presigned URLs) and their mocked tests. See
  `backend/tests/test_s3_storage.py`, `test_transcription.py`, `test_visual_analysis.py`,
  `test_recipe_generation.py`.
- **Pending:** customer verification, authenticated AWS access, Region confirmation, S3 bucket
  provisioning, Bedrock model approval (`D-008` is still Proposed), and one controlled paid test.
- **Guardrails:** cloud providers are blocked unless both `CLOUD_AI_ENABLED=true` and
  `PAID_AI_ENABLED=true` are set. `ALLOW_CLOUD_FALLBACK` must stay `false`; there is no automatic
  cloud-to-local fallback. Failures surface as job errors.
- **Not yet verified:** any live AWS inference, live Transcribe job, live Bedrock call, or
  deployed cloud environment.

See [docs/AWS_HANDOVER.md](docs/AWS_HANDOVER.md), [docs/AWS_SETUP.md](docs/AWS_SETUP.md) and
[docs/AWS_MIGRATION_PLAN.md](docs/AWS_MIGRATION_PLAN.md).

---

## Technology stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16.5.3 (App Router, Turbopack), React 19.3.1, TypeScript, Tailwind CSS v4, Vitest + Testing Library |
| Backend API | Python 3.11+ (tested on 3.11.9), FastAPI, Uvicorn, Pydantic v2, pydantic-settings |
| Worker | Standalone Python process, SQLite WAL job queue |
| Database | SQLite (`backend/andaaz_se.db`) |
| Media | FFmpeg / ffprobe (FLAC audio, JPEG frames, manifest) |
| Local AI | faster-whisper (CTranslate2), Ollama (`qwen2.5vl:3b`, `qwen3:4b-instruct`) |
| Orchestration | `strands-agents` SDK with `DeterministicPipelineModel` |
| AWS (prepared) | boto3: S3, Amazon Transcribe, Amazon Bedrock Runtime |
| Tests | pytest (backend), Vitest (frontend), Moto for S3 mocks |

---

## Project directory structure

```text
Andaaz Se/
├── README.md                     # This file
├── AGENTS.md                     # AWS Agent Toolkit project rules
├── START-ANDAAZ-SE.bat           # One-click Windows launcher (API + worker + frontend)
├── STOP-ANDAAZ-SE.bat            # Clean project-scoped shutdown
├── RESTART-ANDAAZ-SE.bat         # Safe stop + fresh start
├── scripts/                      # start.ps1, stop.ps1, status.ps1 (full-stack orchestrators)
├── Frontend/                     # Next.js 16 web app
│   ├── src/app/                  # App Router entry (page, layout, styles)
│   ├── src/components/           # Header, upload panel, player, ingredients, steps...
│   ├── src/features/             # upload/ and recipe/ feature logic and tests
│   ├── src/lib/                  # API client, typed mocks, formatters
│   ├── docs/                     # Frontend architecture and contract notes
│   └── .env.example              # Public frontend env template
├── backend/                      # FastAPI API + independent SQLite worker
│   ├── app/api/                  # Route handlers (health, videos, jobs, recipes, media)
│   ├── app/services/             # AI providers, storage, alignment, orchestration
│   ├── app/processing/           # FFmpeg/ffprobe media service
│   ├── app/worker/               # Worker runner, pipeline, CLI entrypoint
│   ├── app/repositories/         # SQLite repositories
│   ├── app/schemas/              # Pydantic models and validators
│   ├── scripts/                  # Local AI benchmark, start/stop helpers
│   ├── tests/                    # pytest suite (155 tests)
│   └── .env.example              # Backend env template (placeholders only)
├── contracts/                    # OpenAPI 3.1 spec, recipe JSON Schema, response examples
└── docs/                         # Architecture decisions, AWS guides, development reports
```

---

## Requirements

- **Python 3.11+** (tested on 3.11.9; `pyproject.toml` requires `>=3.11`).
- **Node.js** supported by Next.js 16 and npm.
- **FFmpeg and ffprobe** on `PATH` (or set `FFMPEG_PATH` / `FFPROBE_PATH`).
- **Ollama** (only when using the `ollama` visual/recipe providers).
- Optional: an NVIDIA GPU. The local profile also works on CPU (slower).

### FFmpeg / ffprobe

Install on Windows:

```powershell
winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
ffmpeg -version
ffprobe -version
```

If FFmpeg is not on `PATH`, set the full executable paths in `backend/.env`:

```env
FFMPEG_PATH=C:\path\to\ffmpeg.exe
FFPROBE_PATH=C:\path\to\ffprobe.exe
```

FFmpeg is required for `PIPELINE_MODE=standard` and `PIPELINE_MODE=media`.

---

## Setup

### 1. Clone

```powershell
git clone https://github.com/mnp210/Andaaz-Se.git
cd Andaaz-Se
```

### 2. Backend

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `backend/.env`. For the full local AI pipeline use:

```env
PIPELINE_MODE=standard
STORAGE_BACKEND=local
MEDIA_EXTRACTION_ENABLED=false

TRANSCRIPTION_PROVIDER=local_whisper
VISUAL_ANALYSIS_PROVIDER=ollama
RECIPE_GENERATION_PROVIDER=ollama
ORCHESTRATION_PROVIDER=strands

LOCAL_WHISPER_MODEL=small
LOCAL_WHISPER_DEVICE=cpu
LOCAL_WHISPER_COMPUTE_TYPE=int8

OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_VISION_MODEL=qwen2.5vl:3b
OLLAMA_TEXT_MODEL=qwen3:4b-instruct
OLLAMA_MAX_FRAMES_PER_REQUEST=4
OLLAMA_NUM_CTX=8192
OLLAMA_KEEP_ALIVE=0s

CLOUD_AI_ENABLED=false
PAID_AI_ENABLED=false
ALLOW_CLOUD_FALLBACK=false
```

For a fully deterministic offline fixture without any model, use
`TRANSCRIPTION_PROVIDER=mock`, `VISUAL_ANALYSIS_PROVIDER=mock`,
`RECIPE_GENERATION_PROVIDER=mock` (these are the `.env.example` defaults).

Note on `MEDIA_EXTRACTION_ENABLED=false`: it is consistent with `PIPELINE_MODE=standard`.
The worker enables FFmpeg/ffprobe extraction automatically in `standard` and `media` modes
(`backend/app/worker/pipeline.py`: `media_extraction_enabled or pipeline_mode in {"media", "standard"}`).
`MEDIA_EXTRACTION_ENABLED=true` only adds FFmpeg extraction to `mock`/`worker` mode.

Start the API and the worker in two terminals (from `backend/`):

```powershell
# API
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Worker
.\.venv\Scripts\python.exe -m app.worker.main
```

One-shot worker pass (useful for a single controlled job):

```powershell
.\.venv\Scripts\python.exe -m app.worker.main --once
```

Check health and API docs:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
# OpenAPI UI (development mode): http://127.0.0.1:8000/docs
```

### 3. Frontend

```powershell
cd Frontend
npm ci
Copy-Item .env.example .env.local
npm run dev
```

Set `Frontend/.env.local` for the real backend:

```env
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
NEXT_PUBLIC_USE_MOCK_API=false
```

Open `http://localhost:3000`.

### 4. One-click Windows launcher (optional)

From the project root:

```powershell
.\START-ANDAAZ-SE.bat
.\STOP-ANDAAZ-SE.bat
.\RESTART-ANDAAZ-SE.bat
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\status.ps1
```

The launcher creates `.venv` / `.env` / `.env.local` only if they are missing and never
overwrites existing secrets. Logs are written to `.andaaz-se\logs\`.

---

## Ollama installation and model configuration

Andaaz Se uses two Ollama models:

| Role | Environment variable | Default model |
|---|---|---|
| Visual analysis of cooking frames | `OLLAMA_VISION_MODEL` | `qwen2.5vl:3b` |
| Evidence-grounded recipe generation | `OLLAMA_TEXT_MODEL` | `qwen3:4b-instruct` |

These are **different models**. The vision model must support image input.

Install Ollama on Windows:

```powershell
winget install --id Ollama.Ollama -e
```

Check that the server is running (the desktop app starts it; otherwise run `ollama serve`):

```powershell
curl.exe http://localhost:11434/api/tags
```

Pull both models (the names must match your `.env` values):

```powershell
ollama pull qwen2.5vl:3b
ollama pull qwen3:4b-instruct
ollama list
```

Verify the HTTP API used by the services:

```powershell
curl.exe -X POST http://localhost:11434/api/chat `
  -d '{"model":"qwen3:4b-instruct","stream":false,"messages":[{"role":"user","content":"Reply with the word ok"}]}'
```

Relevant settings (see `backend/.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama server base URL |
| `OLLAMA_VISION_MODEL` | `qwen2.5vl:3b` | Model for `OllamaVisualAnalysisService` |
| `OLLAMA_TEXT_MODEL` | `qwen3:4b-instruct` | Model for `OllamaRecipeGenerationService` |
| `OLLAMA_MAX_FRAMES_PER_REQUEST` | `4` | Frames per vision request |
| `OLLAMA_MAX_IMAGE_BYTES` | `3500000` | Max size of one frame image |
| `OLLAMA_TIMEOUT_SECONDS` | `480` | Per-request timeout |
| `OLLAMA_MAX_RETRIES` | `2` | Attempts for timeouts / 5xx responses |
| `OLLAMA_KEEP_ALIVE` | `0s` | Unload the model after each request (saves VRAM) |
| `OLLAMA_NUM_CTX` | `8192` | Context window passed to Ollama |

Notes:

- If a model is missing, the job fails with `OLLAMA_MODEL_NOT_FOUND` and the message includes the
  exact `ollama pull` command.
- On small GPUs, keep `OLLAMA_KEEP_ALIVE=0s` so the vision model is unloaded before the text model
  loads, and keep `LOCAL_WHISPER_DEVICE=cpu` to avoid VRAM contention.
- Pulling the models is a manual step. This repository does not ship model weights.
- A full local pipeline run with these two models is recorded in
  [docs/DEVELOPMENT_REPORT.md](docs/DEVELOPMENT_REPORT.md) (`STAGE2_FULL_E2E_PASSED`). Re-run
  `backend/scripts/benchmark_local_ai.py` on your own machine to measure performance.

Faster-Whisper has no separate installer: it is a Python dependency in `requirements.txt`
(`faster-whisper`, `av`). The model (`small` by default) downloads on first use, or you can set
`LOCAL_WHISPER_DOWNLOAD_ROOT` and `LOCAL_WHISPER_LOCAL_FILES_ONLY=true` for a pre-downloaded model.

---

## Environment variables

Templates: `backend/.env.example` and `Frontend/.env.example` (placeholders only). Real `.env`
files are git-ignored.

### Backend (main settings)

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | Enables `/docs` and `/redoc` outside production |
| `API_V1_PREFIX` | `/api/v1` | API prefix |
| `CORS_ORIGINS` | `http://localhost:3000` | Allowed frontend origins |
| `PIPELINE_MODE` | `mock` | `mock`, `media`, `worker` or `standard` |
| `DATABASE_URL` | `sqlite:///./andaaz_se.db` | SQLite database path |
| `MEDIA_DIR` | `./media` | Local storage directory |
| `STORAGE_BACKEND` | `local` | `local` or `s3` |
| `MAX_VIDEO_MB` / `MAX_VIDEO_SECONDS` | `200` / `600` | Upload limits (up to 10 minutes) |
| `WORKER_POLL_INTERVAL` / `WORKER_MAX_ATTEMPTS` / `WORKER_HEARTBEAT_INTERVAL` | `1.0` / `3` / `5.0` | Worker scheduling |
| `FFMPEG_PATH` / `FFPROBE_PATH` | `ffmpeg` / `ffprobe` | Media tool paths |
| `AUDIO_SAMPLE_RATE` / `AUDIO_CHANNELS` | `16000` / `1` | Extracted audio format |
| `FRAME_SAMPLE_INTERVAL_SECONDS` / `MAX_EXTRACTED_FRAMES` / `FRAME_MAX_DIMENSION` | `2.0` / `60` / `1280` | Frame sampling |
| `TRANSCRIPTION_PROVIDER` | `mock` | `mock`, `local_whisper`, `aws_transcribe` |
| `TRANSCRIBE_LANGUAGE_CODE` | `hi-IN` | Fallback language label |
| `LOCAL_WHISPER_MODEL` / `LOCAL_WHISPER_DEVICE` / `LOCAL_WHISPER_COMPUTE_TYPE` | `small` / `auto` / `int8` | Faster-Whisper settings |
| `VISUAL_ANALYSIS_PROVIDER` | `mock` | `mock`, `ollama`, `aws_bedrock` |
| `RECIPE_GENERATION_PROVIDER` | `mock` | `mock`, `ollama`, `aws_bedrock` |
| `ORCHESTRATION_PROVIDER` | `strands` | `strands` or `direct` |
| `OLLAMA_*` | see above | Local Ollama settings |
| `ALIGNMENT_*` | see `.env.example` | Deterministic alignment tuning |
| `CLOUD_AI_ENABLED` / `PAID_AI_ENABLED` / `ALLOW_CLOUD_FALLBACK` | `false` | Cloud/paid AI guardrails |
| `AWS_REGION` / `S3_BUCKET` / `S3_SSE` / `S3_KMS_KEY_ID` / `PRESIGNED_URL_EXPIRES_SECONDS` | `ap-south-1` / empty / `AES256` / empty / `900` | AWS settings (leave unused locally) |
| `BEDROCK_MODEL_ID` / `BEDROCK_RECIPE_MODEL_ID` | empty | Owner-approved Bedrock model IDs |

### Frontend

| Variable | Default | Description |
|---|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | Backend base URL |
| `NEXT_PUBLIC_USE_MOCK_API` | `true` | Use built-in mock API fixtures |
| `NEXT_PUBLIC_MOCK_SCENARIO` | `success` | Mock scenario (`success` / `failure`) |

---

## API endpoints

Base prefix: `/api/v1` (OpenAPI spec in `contracts/openapi.yaml`).

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/health` | Health check (`{"status":"ok"}`) |
| `POST` | `/api/v1/videos` | Upload a video (multipart field `file`). Returns `video_id` |
| `POST` | `/api/v1/videos/{video_id}/process` | Enqueue (or return the existing) processing job |
| `GET` | `/api/v1/jobs/{job_id}` | Job status, stage, progress, and errors |
| `GET` | `/api/v1/recipes/{recipe_id}` | Validated recipe with evidence, video URL and frame URLs |
| `GET` | `/api/v1/media/videos/{video_id}/frames/{frame_id}.jpg` | Serve validated extracted evidence frame JPEG from local storage |
| `GET` | `/api/v1/media/videos/{video_id}/video` | Serve uploaded video from local storage with HTTP Range support |

Errors use a consistent envelope: `{"error": {"code": "...", "message": "..."}}`.

---

## Testing

The test suites never call AWS, Transcribe, Bedrock or Ollama. They use mocks, in-memory HTTP
transports and the deterministic mock providers.

### Backend (from `backend/`)

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs
```

Current result: **155 passed** (FFmpeg available on the test machine).

### Frontend (from `Frontend/`)

```powershell
npm run typecheck
npm run lint
npm test
npm run build
```

Current result: typecheck passes, lint passes, **10 test files / 104 tests passed**, production
build succeeds (Next.js 16.5.3).

### Local AI benchmark (optional, requires Ollama + models)

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\benchmark_local_ai.py --whisper-device cpu --whisper-model small --whisper-compute-type int8
```

---

## Current limitations

- **Ollama models are not bundled.** Install Ollama and pull both models before using the local AI
  providers.
- **Small local models are slow and imperfect.** `qwen2.5vl:3b` and `qwen3:4b-instruct` can miss visual
  details or produce schema-invalid JSON; invalid output fails the job by design.
- **Hindi/Hinglish accuracy is not benchmarked.** Code-switching and kitchen noise reduce accuracy.
- **Single-host design.** SQLite WAL and local disk assume one API instance and one worker.
- **AWS integration is unverified live.** Verification, authentication, Region alignment and
  model approval are pending. Do not expect cloud processing to work out of the box.
- **Presigned URLs expire** (`PRESIGNED_URL_EXPIRES_SECONDS`, default 900 s); reload the recipe to
  get new URLs.
- **Screenshots in this README come from demo mode**; the project demo is the YouTube video
  linked in [Project Demo](#project-demo). Live AWS cloud processing is not verified.
- **Python 3.11.9** is the version actually verified for the backend suite; older docs mention
  3.12 in places.

## Roadmap

- Complete AWS customer verification, choose the project Region and approve a Bedrock model
  (`D-008`), then run one controlled end-to-end AWS test.
- Benchmark transcription and recipe quality on a small set of real Hindi/Hinglish cooking clips.
- Add multilingual code-switch handling only after it has been measured.
- Improve visual evidence linking (more frames, better frame-selection strategy).
- Add deployment packaging (container images, managed queue/storage) when moving beyond local use.

---

## Contributing

Feedback and issue reports are welcome on
[GitHub Issues](https://github.com/mnp210/Andaaz-Se/issues). Keep pull requests small and
focused. Run the backend and frontend checks listed in [Testing](#testing) before you open a pull
request. Do not commit `.env` files, credentials or generated media.

---

## Project context

Andaaz Se was developed for **AWS Winter Hacks 2026** as a staged engineering project with one
concrete goal: preserve Indian family cooking knowledge before it is lost. It was delivered in
stages (local-first full stack, then local AI providers, then AWS-ready adapters) and is
documented with architecture decisions, audit reports and development history in
[docs/](docs/).

Key documents:

- [docs/DECISIONS.md](docs/DECISIONS.md) — architecture decision records
- [docs/DEVELOPMENT_REPORT.md](docs/DEVELOPMENT_REPORT.md) — cumulative build and verification log
- [docs/AI_PROVIDER_EVALUATION.md](docs/AI_PROVIDER_EVALUATION.md) — local AI provider choices
- [docs/AWS_HANDOVER.md](docs/AWS_HANDOVER.md) — AWS verification and handover steps
- [docs/AWS_SETUP.md](docs/AWS_SETUP.md) — AWS service setup reference
- [docs/AWS_MIGRATION_PLAN.md](docs/AWS_MIGRATION_PLAN.md) — planned AWS migration
- [docs/INTEGRATED_PROJECT_AUDIT.md](docs/INTEGRATED_PROJECT_AUDIT.md) — integrated project audit
- [contracts/openapi.yaml](contracts/openapi.yaml) — API contract
- [contracts/recipe.schema.json](contracts/recipe.schema.json) — recipe JSON Schema
- [backend/README.md](backend/README.md) — backend details
- [Frontend/README.md](Frontend/README.md) — frontend details


---

## Contributors

Thanks to everyone contributing to the development of Andaaz Se.

| Name | GitHub Profile |
| --- | --- |
| Meet Patil | [@mnp210](https://github.com/mnp210) |
| Devansh Patel | [@DHP065](https://github.com/DHP065) |
| Rahul Telkar | [@VenomOp75](https://github.com/VenomOp75) |
