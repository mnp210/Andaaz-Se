# Andaaz Se — Integrated Project Technical Audit

**Audit Date:** 2026-12-18  
**Project Root:** `D:\AI\Andaaz Se`  
**Audit Scope:** Read-only full-stack verification of the handed-over integrated `Frontend/`, `backend/`, `contracts/`, `scripts/`, and `docs/` workspace. No application code, dependencies, Git state, environment files, or AWS resources were modified.

---

## 1. Executive Summary

The **Andaaz Se** repository contains a well-structured **Next.js 16.5.3** frontend (`Frontend/`), a **FastAPI + SQLite + independent worker** backend (`backend/`), and synchronized **OpenAPI 3.1 / JSON Schema** contracts (`contracts/`).

However, **the integrated project is NOT ready for a real cooking-video demonstration** and has **one immediate P0 runtime blocker** on this machine:

1. **Broken Python Virtual Environment (P0):** The handed-over `backend/.venv/pyvenv.cfg` is hardcoded to another developer's machine (`%USERPROFILE%\AppData\Local\Programs\Python\Python312\python.exe`), which does not exist on this host (this host has Python 3.14, 3.13, and 3.11). As a result, `backend/.venv/Scripts/python.exe` fails immediately with exit code `103`, blocking backend `pytest` execution and `START-ANDAAZ-SE.bat` backend startup.
2. **Real Media & AI Dependencies Absent on Host (P1):** `ffmpeg`, `ffprobe`, `ollama`, and `aws` CLI are **not installed** on this machine. Cloud AI (`CLOUD_AI_ENABLED=false`, `PAID_AI_ENABLED=false`) and `D-008` (`BEDROCK_MODEL_ID=""`) remain disabled/unconfigured.
3. **Strands Agents Not Implemented:** Despite the original project specification mentioning **Strands Agents**, there are **zero** references to Strands in `backend/` or `docs/`. Orchestration is implemented as a deterministic Python state-machine (`WorkerPipeline`).
4. **Frontend Preserved & Verified:** The Stage 1–5 frontend (`Frontend/`) is intact and passed TypeScript typecheck, ESLint, all **99 Vitest unit/integration tests**, and production `next build` (`exit 0`).
5. **Local Storage Mode Limitation:** In `STORAGE_BACKEND=local`, `RecipeService` cannot generate URLs for `video_url` or `evidence_frames`, so `video_url` is `null` and `evidence_frames` is `[]` (with an `EVIDENCE_FRAMES_UNAVAILABLE` warning). Within the same browser session, the frontend plays the retained local `Blob` preview URL, but evidence frame thumbnails do not appear without S3.

---

## 2. Project Architecture

### 2.1 High-Level Data Flow

```text
[Browser: Next.js 16.5.3 (Frontend/)]
   │  NEXT_PUBLIC_USE_MOCK_API=false -> src/lib/api-client.ts
   │
   ├── POST /api/v1/videos (multipart field: file) ──► [FastAPI API: backend/app/main.py]
   ├── POST /api/v1/videos/{video_id}/process     ──►   ├── Validates extension/MIME/size
   ├── GET  /api/v1/jobs/{job_id} (2.5s poll)     ──►   ├── Streams to VideoStorage (local or S3)
   └── GET  /api/v1/recipes/{recipe_id}           ──►   └── Persists metadata/jobs in SQLite WAL
                                                                  ▲
[Independent Worker: python -m app.worker.main] ──────────────────┘
   ├── Claims queued job atomically (BEGIN IMMEDIATE)
   ├── Stage 1 (mock): MockRecipeProcessor deterministic Hinglish fixture
   └── Stage 2/3 (standard):
         ├── FFmpegMediaService (ffprobe + ffmpeg -> FLAC audio + JPEG frames + manifest.json)
         ├── TranscriptionService (mock | local_whisper | aws_transcribe)
         ├── VisualAnalysisService (mock | ollama | aws_bedrock)
         ├── DeterministicAlignmentService (temporal + semantic scoring)
         └── RecipeGenerationService (mock | ollama | aws_bedrock) -> Pydantic validation -> SQLite
```

### 2.2 AI & Storage Provider Matrix

| Layer | Implemented Adapters | Default in `.env.example` | Host / Config Readiness |
|---|---|---|---|
| **Storage** | `LocalVideoStorage`, `S3VideoStorage` | `local` | `local` ready; `s3` unconfigured (`S3_BUCKET=""`) |
| **Media Extraction** | `FFmpegMediaService` (`ffprobe` + `ffmpeg`) | `MEDIA_EXTRACTION_ENABLED=false` | **BLOCKED** (`ffmpeg`/`ffprobe` not installed) |
| **Transcription** | `MockTranscriptionService`, `LocalWhisperTranscriptionService`, `AWSTranscribeService` | `mock` | `local_whisper` unverified; `aws_transcribe` blocked by policy/creds |
| **Visual Analysis** | `MockVisualAnalysisService`, `OllamaVisualAnalysisService`, `AWSBedrockVisualAnalysisService` | `mock` | `ollama` not installed; `aws_bedrock` blocked (`D-008` empty) |
| **Alignment** | `DeterministicAlignmentService` | Always deterministic | Implemented in Python (no external service) |
| **Recipe Generation** | `MockRecipeGenerationService`, `OllamaRecipeGenerationService`, `BedrockRecipeGenerationService` | `mock` | `ollama` not installed; `aws_bedrock` blocked (`D-008` empty) |
| **Orchestration** | `WorkerPipeline` + `WorkerRunner` | Deterministic state machine | **Strands Agents not implemented** |

---

## 3. Repository Inventory

### 3.1 Git & Workspace State

- **Git Repository:** Root `D:\AI\Andaaz Se\.git` is on branch `master` with **no commits yet** (`fatal: your current branch 'master' does not have any commits yet`). All project files are untracked.
- **Nested Git Repos:** None (`Frontend/.git` and `backend/.git` do not exist).
- **Local Runtime Artifacts Present:** `backend/andaaz_se.db`, `backend/media/videos/`, `backend/.run/`, `.andaaz-se/logs/`, `backend/.env`, `backend/.env.stage1.bak`, `Frontend/.env.local`.

### 3.2 Key Directories & Files

| Path | Purpose |
|---|---|
| `START-ANDAAZ-SE.bat`, `STOP-ANDAAZ-SE.bat`, `RESTART-ANDAAZ-SE.bat`, `scripts/*.ps1` | Windows full-stack launchers and process managers |
| `Frontend/src/app/` | Next.js App Router pages (`page.tsx`, `layout.tsx`, `globals.css`, `icon.svg`) |
| `Frontend/src/lib/` | `api.ts` (facade), `api-client.ts` (live XHR/fetch + runtime validators), `mock-api.ts`, `config.ts`, `types.ts` |
| `Frontend/src/features/upload/` | Upload state machine (`use-recipe-processing.ts`), file selection, drag/drop, `VideoPreview.tsx` |
| `Frontend/src/features/recipe/` | `HomeWorkspace.tsx`, `RecipeView.tsx`, `use-video-playback.ts`, `recipe-media-utils.ts`, formatters |
| `Frontend/src/components/` | `UploadPanel`, `ProcessingStatus`, `RecipeHeader`, `IngredientList`, `RecipeStep`, `VideoPlayer`, `VideoEvidence`, `ErrorState` |
| `Frontend/src/mocks/` | Stage 1–5 JSON fixtures (`upload-response`, `job-processing`, `job-completed`, `job-failed`, `recipe-response`) |
| `backend/app/api/` | `router.py`, `routes_health.py`, `routes_videos.py`, `routes_jobs.py`, `routes_recipes.py` |
| `backend/app/schemas/` | Pydantic v2 models (`common`, `video`, `job`, `recipe`, `media`, `transcript`, `visual_analysis`, `alignment`, `recipe_generation`) |
| `backend/app/repositories/` | SQLite WAL persistence (`database.py`, `video_repository.py`, `job_repository.py`, `recipe_repository.py`) |
| `backend/app/services/` | Storage, transcription, visual analysis, alignment, recipe generation, and factories |
| `backend/app/processing/` | `ffmpeg_service.py` (media probing/extraction) and `mock_processor.py` |
| `backend/app/worker/` | Independent polling worker (`main.py`, `runner.py`, `pipeline.py`) |
| `backend/tests/` | 13 pytest test modules (`conftest.py` + `test_*.py`) |
| `contracts/` | `openapi.yaml`, `recipe.schema.json`, `examples/*.json` |
| `docs/` | `AI_PROVIDER_EVALUATION.md`, `AWS_MIGRATION_PLAN.md`, `AWS_SETUP.md`, `DECISIONS.md`, `DEVELOPMENT_REPORT.md`, `FRONTEND_COMPATIBILITY_REPORT.md`, `SKILLS_USAGE_AUDIT.md` |

---

## 4. Frontend Audit

- **Stack:** Next.js `16.5.3` (Turbopack, `cacheComponents: true`, `partialPrefetching: true`), React `19.3.1`, TypeScript `^5`, Tailwind CSS `4.3.3`, Vitest `5.1.2`, ESLint `^10`.
- **Stage 1–5 Preservation:** Preserved cleanly. All network calls go through `src/lib/api.ts` → `src/lib/api-client.ts` or `src/lib/mock-api.ts`.
- **Upload & State Machine:** `uploadVideo()` uses `XMLHttpRequest` for real upload progress and `FormData` with exact field name `file` (no manual `Content-Type` header). `RecipeProcessingController` polls `GET /api/v1/jobs/{job_id}` every `2500ms`, persists active `job_id` in `sessionStorage` (`andaaz_se_active_job_v1`) when not in mock mode, and stops immediately on `completed` or `failed`.
- **Playback, Seeking & Evidence:** `useVideoPlayback` prioritizes the session-retained `localPreviewUrl` and falls back one-way to `Recipe.video_url`. Clicking step timestamps or `Watch at MM:SS` on evidence frames seeks `<video>` and scrolls smoothly (respecting `prefers-reduced-motion`). `VideoEvidence` renders backend-supplied URLs verbatim with graceful single-pass fallback on image load failure.
- **Accessibility & Responsiveness:** Semantic landmarks, `aria-live="polite"` status regions, `sr-only` labels, keyboard-accessible controls, and responsive mobile/tablet/desktop layouts are implemented and covered by component tests.

---

## 5. Backend Audit

- **Application Structure:** Clean separation between FastAPI API (`app/main.py`), domain services (`app/services/`), SQLite repositories (`app/repositories/`), and independent worker (`app/worker/`).
- **Database & Job Claiming:** SQLite runs in WAL mode (`PRAGMA foreign_keys = ON`, `busy_timeout`). `POST /api/v1/videos/{video_id}/process` is enqueue-only (`202 Accepted`) and idempotent per non-failed video. `WorkerRunner` claims jobs atomically via `BEGIN IMMEDIATE` + `UPDATE ... RETURNING *`, maintains heartbeats (`_JobHeartbeatMonitor`), and recovers stale jobs.
- **Error Handling & Logging:** `AppError`, `StarletteHTTPException`, `RequestValidationError`, and unhandled `Exception` all return the standardized `{"error": {"code", "message"}}` envelope without stack traces. Worker emits structured JSON logs.
- **Authentication / Access Control:** **None implemented.** All endpoints are unauthenticated.
- **Strands Agents:** **Not implemented** (no dependency, no imports, no agent definitions).
- **Local Environment Defect:** `backend/.venv` is non-functional on this machine because `pyvenv.cfg` points to `%USERPROFILE%\AppData\Local\Programs\Python\Python312\python.exe`.

---

## 6. API Compatibility Report

### 6.1 Endpoint & Lifecycle Compatibility

| Endpoint | Method | Expected Status | Backend Status | Request / Response Match |
|---|---|---|---|---|
| `/api/v1/health` | `GET` | `200` | `200` | **MATCH** (`{"status": "ok"}`) |
| `/api/v1/videos` | `POST` | `200`/`201` | `201` | **MATCH** (`multipart/form-data`, field `file` → `{video_id, filename, status: "uploaded"}`) |
| `/api/v1/videos/{video_id}/process` | `POST` | `200`/`202` | `202` | **MATCH** (empty body accepted → `{job_id, video_id, status: "queued"}`) |
| `/api/v1/jobs/{job_id}` | `GET` | `200` | `200` | **MATCH** (statuses `queued\|processing\|completed\|failed`, all 8 stages, `0..100` progress, `recipe_id`, `ErrorDetail \| null`) |
| `/api/v1/recipes/{recipe_id}` | `GET` | `200` | `200` | **POTENTIALLY BREAKING** on `RecipeStep.start_time` / `end_time` nullability (see 6.2) |

### 6.2 Field-by-Field Compatibility Table (`RecipeResponse`)

| Field | Frontend (`types.ts` / `api-client.ts`) | Backend (`schemas/recipe.py`) | Classification | Notes |
|---|---|---|---|---|
| `recipe_id`, `title`, `language` | Non-empty `string` | Non-empty `str` | **MATCH** | Backend falls back to `"und"` if language unknown |
| `summary` | `string` | `str` | **MATCH** | Empty string `""` allowed |
| `video_url` | `string \| null \| undefined` | `str \| None` | **Backward compatible** | Backend always emits key (`null` in local mode) |
| `ingredients[].name` | Non-empty `string` | Non-empty `str` | **MATCH** | — |
| `ingredients[].quantity` | `string \| number \| null` | `float \| str \| None` | **MATCH** | — |
| `ingredients[].unit` | `string \| null` | `str \| None` | **MATCH** | — |
| `ingredients[].quantity_status` | `observed \| spoken \| inferred \| not_observable` | `PublicQuantityStatus` (same 4) | **MATCH** | Reconciled via `D-027` |
| `ingredients[].confidence` | `number \| null` | `ConfidenceScore \| None` (`0..1`) | **MATCH** | — |
| `steps[].step_number` | `number` | `int >= 1` | **MATCH** | — |
| `steps[].start_time` | **Non-null `number` required** | **`float \| None = None`** | **Potentially breaking** | `validateRecipeStep()` throws `MALFORMED_RESPONSE` if `null`. Safe today only because `RecipeGenerationService` enforces non-null floats. |
| `steps[].end_time` | **Non-null `number` required** | **`float \| None = None`** | **Potentially breaking** | Same as `start_time` above. |
| `steps[].original_speech` | `string` | `str` | **MATCH** | `""` on silent steps |
| `steps[].instruction` | Non-empty `string` | Non-empty `str` | **MATCH** | — |
| `steps[].visual_cue` | `string \| null` | `str \| None` | **MATCH** | — |
| `steps[].quantity_status` | 4-value enum | `PublicQuantityStatus` | **MATCH** | — |
| `steps[].speech_confidence`, `visual_confidence`, `alignment_confidence` | `number \| null` | `ConfidenceScore \| None` | **MATCH** | — |
| `steps[].evidence_frames` | `EvidenceFrame[]` (`timestamp: number`, `image_url: non-empty string`) | `list[EvidenceFrame]` (`image_url: min_length=1`) | **MATCH** | Unsigned frames omitted in local mode (`[]`) |
| `warnings` | `string[]` | `list[str]` | **MATCH** | — |

---

## 7. End-to-End Pipeline Report

| Step | Workflow Stage | Status | Evidence & Notes |
|---|---|---|---|
| 1–2 | Video selection & XHR multipart upload (`file`) | **Implemented / Frontend Verified** | Verified by 99 frontend unit/integration tests; live upload blocked by broken `backend/.venv` |
| 3–4 | Backend upload validation & storage (`local` / `s3`) | **Implemented / Unverified on Host** | Code in `VideoService`, `LocalVideoStorage`, `S3VideoStorage`; pytest blocked by `.venv` |
| 5 | Job creation & atomic worker claiming | **Implemented / Unverified on Host** | Code in `JobService`, `JobRepository`, `WorkerRunner`; pytest blocked by `.venv` |
| 6 | Speech transcription (`mock` / `local_whisper` / `aws_transcribe`) | **Partially Implemented / Blocked** | `mock` works in code; `local_whisper` unverified; `aws_transcribe` disabled by policy & no AWS creds |
| 7 | FFmpeg audio & frame extraction | **Blocked on Host** | `FFmpegMediaService` implemented, but `ffmpeg`/`ffprobe` are **not installed** |
| 8 | Visual frame analysis (`mock` / `ollama` / `aws_bedrock`) | **Blocked / Unverified** | `ollama` not installed; `aws_bedrock` disabled by policy & `BEDROCK_MODEL_ID=""` |
| 9 | Transcript-visual alignment | **Implemented / Unverified on Host** | `DeterministicAlignmentService` implemented; pytest blocked by `.venv` |
| 10 | Strands Agents orchestration | **Not Implemented** | Replaced by deterministic `WorkerPipeline` state machine |
| 11–12 | Pydantic validation & SQLite persistence | **Implemented / Unverified on Host** | `PersistedRecipe` + `RecipeRepository` implemented; pytest blocked by `.venv` |
| 13–14 | Job polling & recipe retrieval | **Implemented / Frontend Verified** | Frontend polling & validation tested against mocks; live backend blocked by `.venv` |
| 15–17 | Video playback, timestamp seeking & evidence images | **Partially Functional** | Seeking works with session-retained `localPreviewUrl`; **evidence images are empty (`[]`) in `STORAGE_BACKEND=local`** and `video_url` is `null` after refresh |

---

## 8. AWS Infrastructure Report

- **IaC & Containers:** No `Dockerfile`, `docker-compose.yml`, Terraform, CDK, or CloudFormation templates exist in the repository.
- **Unresolved Model/Region Decision (`D-008`):** `BEDROCK_MODEL_ID` and `BEDROCK_RECIPE_MODEL_ID` are empty (`""`). Availability of chosen multimodal Bedrock models + `hi-IN` Transcribe in `ap-south-1` has not been confirmed.
- **S3 & Playback Risks:**
  - `S3VideoStorage` assumes a private bucket with Block Public Access ON, SSE-S3/KMS, and generates 900s presigned GET URLs (`PRESIGNED_URL_EXPIRES_SECONDS=900`).
  - **S3 CORS** for browser `<video>` / `<img>` requests from the frontend origin is not provisioned or documented as applied.
  - **Expired URLs:** Presigned URLs expire after 15 minutes; the frontend does not automatically refresh `Recipe` URLs if a user leaves the page open past 900s.
- **Compute, Persistence & Cost Risks:**
  - **SQLite Single-Host Limit:** `andaaz_se.db` cannot be shared across multiple ECS Fargate tasks or horizontally scaled API/worker containers; production requires migrating to RDS PostgreSQL (`FOR UPDATE SKIP LOCKED`).
  - **Cost Guardrails Present:** `CLOUD_AI_ENABLED=false`, `PAID_AI_ENABLED=false`, `MAX_VIDEO_MB=200`, `MAX_VIDEO_SECONDS=300`, `MAX_EXTRACTED_FRAMES=60`, `BEDROCK_MAX_FRAMES_PER_REQUEST=8`, `WORKER_MAX_ATTEMPTS=3`, and artifact reuse on retry are enforced in config/code.

---

## 9. Security Findings

| Severity | Finding | Affected Files |
|---|---|---|
| **High** | **No Authentication or Authorization:** All API endpoints (`POST /api/v1/videos`, `POST /api/v1/videos/{video_id}/process`, `GET /api/v1/jobs/{job_id}`, `GET /api/v1/recipes/{recipe_id}`) are completely open. Any network caller can upload files, trigger processing, or access family recipes and presigned media URLs. | `backend/app/api/routes_videos.py`, `routes_jobs.py`, `routes_recipes.py` |
| **Medium** | **Permissive CORS Methods/Headers with Credentials:** `CORSMiddleware` enables `allow_credentials=True` with `allow_methods=["*"]` and `allow_headers=["*"]` (mitigated in dev by `CORS_ORIGINS=["http://localhost:3000"]`). | `backend/app/main.py` |
| **Medium** | **Extension + Header-Only Upload Validation at API Edge:** `VideoService` checks filename extension and client-supplied `Content-Type` without magic-byte inspection; invalid payloads are only caught later if `ffprobe` runs in the worker. | `backend/app/services/video_service.py` |
| **Low** | **Pre-existing Local State in Handover:** `backend/.env`, `backend/andaaz_se.db`, `backend/media/`, and `Frontend/.env.local` are present in the handed-over workspace. (Not inspected for secrets; `.gitignore` properly excludes them.) | `backend/.env`, `Frontend/.env.local`, `backend/andaaz_se.db` |
| **Informational** | **Strong Hygiene Controls Observed:** `.gitignore` excludes `.env*` and media/DB files; zero hardcoded AWS keys found in source; `LocalVideoStorage` blocks path traversal; `S3VideoStorage` redacts AWS error messages and never logs presigned URLs. | `.gitignore`, `backend/app/services/storage.py`, `backend/app/services/s3_storage.py` |

---

## 10. Test Results

| Scope | Exact Command | Exit Code | Passed / Failed / Skipped | Notes / Blockers |
|---|---|---|---|---|
| **Frontend Typecheck** | `npm run typecheck` (`tsc --noEmit`) | `0` | Pass | Verified in `Frontend/` |
| **Frontend Lint** | `npm run lint` (`eslint`) | `0` | Pass | Verified in `Frontend/` |
| **Frontend Unit/Integration** | `npm test` (`vitest run`) | `0` | **99 passed**, 0 failed, 0 skipped (9 files) | Verified in `Frontend/` |
| **Frontend Production Build** | `npm run build` (`next build`) | `0` | Pass | Static prerender `/` & `/icon.svg` succeeded |
| **Backend Syntax Check** | `python -B -c "..."` (`ast.parse` on 68 `.py` files) | `0` | **68 files parsed**, 0 errors | In-memory only |
| **Backend Pytest Suite** | `.\.venv\Scripts\python.exe -m pytest -q -rs` | **`103`** | **BLOCKED** | `No Python at '"%USERPROFILE%\AppData\Local\Programs\Python\Python312\python.exe'` |

---

## 11. Demonstration Readiness

| Criterion | Status | Explanation |
|---|---|---|
| 1. Upload real cooking recording | **Blocked (Runtime)** | Frontend UI works; live backend cannot start due to broken `backend/.venv` |
| 2. Real backend processes it | **Blocked** | `backend/.venv` broken; `ffmpeg`/`ffprobe` missing |
| 3–4. Accurate transcript & Hindi/Hinglish | **Mocked / Unverified** | `mock` returns static fixture; `local_whisper` & `aws_transcribe` unverified |
| 5. Correct timestamps | **Mocked / Unverified** | Dependent on FFmpeg `showinfo` + Whisper/Transcribe |
| 6–7. Visual cooking actions & alignment | **Mocked / Unverified** | `ollama` not installed; `aws_bedrock` disabled (`D-008` unresolved) |
| 8. Unknown quantities preserved | **Verified (Frontend & Schema)** | Schema & UI render `not_observable` / `null` honestly without fabrication |
| 9. Evidence frames genuinely generated | **Blocked / Local Gap** | Requires FFmpeg + S3 (`STORAGE_BACKEND=local` returns `evidence_frames: []`) |
| 10–12. Recipe display, seeking & failure handling | **Verified (Frontend)** | Tested in Vitest (`99` passing tests); live backend integration blocked by `.venv` |
| 13. Publicly demonstrable | **Not Ready** | No auth, no containerization/hosting, no AWS provisioning, broken `.venv` |

---

## 12. Critical Issues (Before Any Public Demo)

1. **Broken `backend/.venv`:** Recreate `backend/.venv` using an installed Python interpreter (e.g., Python 3.13 or install 3.12) and reinstall `backend/requirements.txt`.
2. **Missing `ffmpeg` / `ffprobe`:** Media extraction fails in `standard` and `media` modes without FFmpeg on `PATH`.
3. **No Real AI Provider Active:** Neither Stage 2 (`ollama` + `faster-whisper` weights) nor Stage 3 (`aws_transcribe` + `aws_bedrock` with approved `D-008` model) is configured or verified.
4. **No Evidence Frame URLs in Local Mode:** `STORAGE_BACKEND=local` omits all `evidence_frames` (`[]`) and sets `video_url: null`.
5. **Zero API Authentication:** Publicly exposing the backend without auth risks unauthorized uploads, data exposure, and AWS cost abuse.

---

## 13. Recommended Next Actions

### P0 — Must fix before running the application safely
1. Delete and recreate `backend/.venv` on this host (`py -3.13 -m venv backend\.venv` or install Python 3.12), install `backend/requirements.txt`, and run `pytest -q -rs`.
2. Initialize Git commits cleanly (verify `.gitignore` excludes `.env*`, `*.db`, `media/`, `.andaaz-se/`) so changes are tracked.

### P1 — Must fix before a genuine end-to-end demo
3. Install `ffmpeg` and `ffprobe` on the host (or containerize `backend/` with FFmpeg included).
4. Choose and configure the real AI path:
   - **Zero-cost local demo (Stage 2):** Install Ollama, pull `qwen2.5vl:3b` and `qwen2.5:3b`, set `PIPELINE_MODE=standard`, `TRANSCRIPTION_PROVIDER=local_whisper`, `VISUAL_ANALYSIS_PROVIDER=ollama`, `RECIPE_GENERATION_PROVIDER=ollama`.
   - **AWS demo (Stage 3):** Resolve `D-008` (select Bedrock model & region), provision private S3 bucket with CORS (`GET` from frontend origin), configure IAM credentials, and enable `CLOUD_AI_ENABLED=true` / `PAID_AI_ENABLED=true`.
5. Align `RecipeStep.start_time` and `end_time` nullability between `backend/app/schemas/recipe.py` / `contracts/recipe.schema.json` and `Frontend/src/lib/api-client.ts`.

### P2 — Important quality improvements
6. Add authentication/authorization (e.g., API key, Cognito/JWT, or signed session) before any non-local deployment.
7. Add a local static/signed media serving route or use S3 in demo mode so `evidence_frames` thumbnails render in the UI.
8. Add `Dockerfile` + `docker-compose.yml` for reproducible API + Worker + FFmpeg execution.

### P3 — Future enhancements
9. Migrate SQLite to Amazon RDS PostgreSQL (`FOR UPDATE SKIP LOCKED`) for multi-worker scaling.
10. Implement Strands Agents orchestration if still required by project stakeholders, or formally update `DECISIONS.md` to document the deterministic `WorkerPipeline` replacement.
11. Add automatic presigned-URL refresh in the frontend if a recipe session exceeds `PRESIGNED_URL_EXPIRES_SECONDS` (900s).

---

## 14. Questions for the Project Owner

1. **AI Target for Demo:** Do you want the next demo to run **Stage 2 (free local `faster-whisper` + `Ollama`)** or **Stage 3 (AWS `S3` + `Transcribe` + `Bedrock`)**?
2. **Decision `D-008` (AWS Bedrock):** If using AWS, which Bedrock multimodal model ID and AWS region (`ap-south-1` vs `us-east-1`/`us-west-2`) are approved?
3. **Strands Agents Requirement:** Is **Strands Agents** still a hard requirement for the architecture, or is the current deterministic `WorkerPipeline` acceptable?
4. **Python Version:** Should `backend/.venv` be rebuilt with the host's **Python 3.13**, or do you want **Python 3.12** installed to match `pyproject.toml` / `DEVELOPMENT_REPORT.md`?
5. **Authentication Scope:** What access control (if any) is required before a public or semi-public demonstration?
