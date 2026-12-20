# Andaaz Se — Backend Development Report

> Cumulative log. New entries are appended; earlier entries are never removed.
> Nothing is recorded as passing/succeeded unless it was actually verified.

---

## 1. Project objective and backend scope

Andaaz Se is a family-recipe preservation application. The backend must:

- Accept cooking video uploads (multipart field `file`).
- Store original videos securely in Amazon S3.
- Extract audio and timestamped frames with FFmpeg / ffprobe.
- Transcribe Hindi / Hinglish speech with Amazon Transcribe.
- Analyze cooking actions with Amazon Bedrock (multimodal).
- Align spoken instructions with visual evidence.
- Generate validated, structured recipes (Pydantic v2).
- Run processing asynchronously in a separate Python worker with job tracking.
- Return recipe data plus temporary (pre-signed) evidence URLs.

**Stack:** Python 3.11+, FastAPI, Pydantic v2, S3, Transcribe, Bedrock, FFmpeg, SQLite (DynamoDB only if justified), separate worker process, Docker.

**Mandatory API contract (must not change without approval):**

| Method | Path |
|---|---|
| GET | `/api/v1/health` |
| POST | `/api/v1/videos` (multipart field `file`) |
| POST | `/api/v1/videos/{video_id}/process` |
| GET | `/api/v1/jobs/{job_id}` |
| GET | `/api/v1/recipes/{recipe_id}` |

Job statuses: `queued`, `processing`, `completed`, `failed`.

---

## 2. Task log

### TASK 01 — Repository audit (2026-12-17)

**Mode:** Read-only inspection. Only the two documentation files below were created.

#### 2.1 Files inspected

| Path | Result |
|---|---|
| `d:\PROJECTS\Andaaz Se\` (recursive, including hidden files) | **Empty** — 0 files, 0 sub-directories |
| `hello.py` | Open in the editor but **does not exist on disk** (unsaved buffer) |
| `.git` | Not present — the folder is not a Git repository |

#### 2.2 Commands executed (all read-only)

| Command | Purpose | Result |
|---|---|---|
| `Get-ChildItem -Force -Recurse` | List repository tree | No output (empty) |
| `cmd /c dir /a /s` | Confirm incl. hidden files | 0 files, 0 dirs |
| `git -C <repo> status` | Check VCS | `fatal: not a git repository` |
| `Test-Path hello.py` | Check active editor file | `False` |
| `Get-Command python/py/ffmpeg/ffprobe/docker/aws/git/node` | Toolchain check | see 2.4 |
| `python --version`, `py -0` | Python versions | 3.13.15 (default), 3.12 installed |
| Env/`~/.aws` presence check (names only, no values) | AWS credentials presence | No `AWS_*` env vars; no `~/.aws` folder |

#### 2.3 Audit findings

1. **Repository structure:** empty directory; no source, config, docs, or VCS.
2. **Existing backend implementation:** none. Backend must be **initialized from scratch**.
3. **Frontend/backend integration:** none found in this workspace. No frontend code, API client, or CORS origin information is available.
4. **Languages / frameworks in repo:** none.
5. **Dependencies / configuration:** none (no `requirements.txt`, `pyproject.toml`, `.env`, `Dockerfile`, etc.).
6. **AWS integration:** none in the repo. Local machine has no AWS CLI and no configured AWS credentials.
7. **Secrets exposure:** no files, therefore no exposed secrets found.
8. **Conflicts with spec:** no code conflicts. However, the spec references an *"agreed recipe response structure and error format"* that is **not present anywhere in the workspace** — it must be supplied before implementation.

#### 2.4 Local toolchain (host machine, not the project)

| Tool | Status |
|---|---|
| Python | 3.13.15 (default), 3.12 available — satisfies 3.11+ |
| Git | Installed |
| Node.js | Installed (not needed for backend) |
| FFmpeg / ffprobe | **Not installed / not on PATH** |
| Docker | **Not installed / not on PATH** |
| AWS CLI | **Not installed**; no credentials configured |

#### 2.5 Missing components (everything)

- [ ] Git repository + `.gitignore` (incl. `.env`, media, SQLite files)
- [ ] Python project definition (`pyproject.toml` / pinned requirements)
- [ ] Settings via `pydantic-settings` + `.env.example` (no real secrets)
- [ ] FastAPI app skeleton, `/api/v1` router, uniform error handler
- [ ] Pydantic v2 schemas: Video, Job, Recipe, Error (contract to be provided)
- [ ] SQLite persistence layer (videos, jobs, recipes) + migrations/init
- [ ] S3 storage service (upload, key layout, SSE, pre-signed GET URLs)
- [ ] Upload validation (size limit, MIME/extension, ffprobe sanity check)
- [ ] Job queue / claim mechanism between API and worker
- [ ] Worker process: FFmpeg audio + frame extraction
- [ ] Amazon Transcribe integration (Hindi / Hinglish, word timestamps)
- [ ] Amazon Bedrock multimodal frame analysis
- [ ] Speech ↔ visual alignment logic
- [ ] Recipe generation + schema validation + retry on invalid output
- [ ] Job state machine, retries, failure reasons, idempotent `process`
- [ ] Logging / request IDs
- [ ] Tests (pytest, AWS mocked with `moto`/stubs)
- [ ] Dockerfiles (API, worker) + `docker-compose.yml`
- [ ] IAM least-privilege policy document
- [ ] README / run instructions

#### 2.6 Architectural recommendations

- Single Python package (`app/`) shared by two entry points: `api` (FastAPI/uvicorn) and `worker` (long-running poller). Same Docker image, different commands.
- SQLite in WAL mode on a shared volume; worker claims jobs atomically (`UPDATE ... WHERE status='queued' ... RETURNING`). Run **one** worker initially to avoid SQLite write contention.
- Repository/service abstractions so SQLite → DynamoDB (or Postgres) and DB-polling → SQS can be swapped later without touching routes.
- S3 bucket private, Block Public Access on, SSE-S3/KMS, deterministic keys (`videos/{video_id}/original.ext`, `videos/{video_id}/frames/{ts}.jpg`, `.../audio.flac`, `.../transcript.json`). Evidence returned only via short-lived pre-signed URLs.
- Stream uploads to S3 (no full in-memory buffering); enforce max size.
- Transcribe: async job, `hi-IN` (or language identification over `hi-IN`/`en-IN` for Hinglish); poll with backoff from the worker.
- Bedrock: Converse API with image blocks; sample frames (e.g., scene change or fixed interval) to control cost/token limits; force JSON output and validate with Pydantic, retry on failure.
- Credentials only via default AWS credential chain (env / profile / IAM role) — never in code or committed files.

#### 2.7 Risks and unresolved questions

1. Recipe response structure and error format "as agreed" are **not in the repo** — needed before schema work.
2. Frontend location / origin unknown (CORS, auth, base URL).
3. Authentication/authorization requirements unspecified (spec lists none).
4. AWS account, region, S3 bucket name, Bedrock model access not yet established. Bedrock model availability varies by region.
5. FFmpeg and Docker not installed on the dev machine — local verification of processing and containers is currently impossible.
6. Max video size/duration and accepted formats undefined (drives cost and Transcribe/Bedrock limits).
7. Relationship between `video_id`, `job_id`, `recipe_id` (1:1? reprocessing creates new job?) undefined.
8. SQLite is unsuitable for multiple API replicas/workers across hosts; acceptable only for single-host deployment.

#### 2.8 Completed in this task

- Repository audit (verified: workspace is empty).
- Created `docs/DEVELOPMENT_REPORT.md` (this file) — did not previously exist.
- Created `docs/DECISIONS.md` — did not previously exist.
- No application code created, modified or deleted. No dependencies installed.

#### 2.9 Next implementation steps (pending approval)

See "Recommended implementation order" in the Task 01 audit response and pending items in `docs/DECISIONS.md`.

#### 2.10 Errors / unresolved issues

- None from execution. Open questions listed in 2.7.

---

### TASK 02 — Initialize backend foundation (2026-12-17)

#### 2.11 Summary of implementation

Initialized the Git repository and created the FastAPI backend foundation under `backend/` using Python 3.12:

- **Application factory (`backend/app/main.py`):** Configures title, version, environment-gated OpenAPI docs, `CORSMiddleware` (default origin `http://localhost:3000`), `/api/v1` router prefix, and uniform JSON exception handlers (`StarletteHTTPException`, `RequestValidationError`, and catch-all `Exception` returning `{"error": {"code": "INTERNAL_SERVER_ERROR", "message": "An unexpected error occurred."}}` without exposing tracebacks or secrets).
- **Health endpoint (`backend/app/api/routes_health.py`):** `GET /api/v1/health` returning `{"status": "ok"}`.
- **Configuration (`backend/app/config.py`):** `pydantic-settings` `Settings` class with `NoDecode` + validator for `CORS_ORIGINS` (supports comma-separated string or JSON array) and safe local defaults so AWS credentials are not required to start.
- **Project hygiene:** `.gitignore`, `pyproject.toml`, `backend/.env.example` (placeholders only), `backend/requirements.txt`, and `backend/README.md`.

#### 2.12 Files created and modified

- **Created:**
  - `.gitignore`
  - `pyproject.toml`
  - `backend/.env.example`
  - `backend/requirements.txt`
  - `backend/README.md`
  - `backend/app/__init__.py`
  - `backend/app/main.py`
  - `backend/app/config.py`
  - `backend/app/api/__init__.py`
  - `backend/app/api/router.py`
  - `backend/app/api/routes_health.py`
  - `backend/app/schemas/__init__.py`
  - `backend/app/services/__init__.py`
  - `backend/app/repositories/__init__.py`
  - `backend/app/processing/__init__.py`
  - `backend/app/worker/__init__.py`
  - `backend/tests/__init__.py`
  - `backend/tests/test_health.py`
- **Modified:**
  - `docs/DECISIONS.md` (resolved `D-003` with recipe/error schema; accepted `D-004`, `D-005`, `D-009`, `D-010`)
  - `docs/DEVELOPMENT_REPORT.md` (appended Task 02 entry)

#### 2.13 Dependencies and versions (installed in `backend/.venv`)

| Package | Version |
|---|---|
| Python | 3.12.10 |
| `fastapi` | 0.168.1 |
| `pydantic` | 2.14.4 |
| `pydantic-settings` | 2.16.4 |
| `uvicorn` | 0.58.0 |
| `pytest` | 8.4.2 |
| `httpx` | 0.29.0 |

#### 2.14 Configuration variables

`APP_ENV` (`development`), `APP_NAME` (`Andaaz Se API`), `APP_VERSION` (`0.1.0`), `API_V1_PREFIX` (`/api/v1`), `AWS_REGION` (`ap-south-1`), `S3_BUCKET` (`""`), `BEDROCK_MODEL_ID` (`""`), `TRANSCRIBE_LANGUAGE_CODE` (`hi-IN`), `MAX_VIDEO_MB` (`200`), `MAX_VIDEO_SECONDS` (`300`), `DATABASE_URL` (`sqlite:///./andaaz_se.db`), `CORS_ORIGINS` (`["http://localhost:3000"]`), `PIPELINE_MODE` (`mock`).

#### 2.15 Commands executed and test results

| Command | Result |
|---|---|
| `git init` | Initialized local Git repository |
| `py -3.12 -m venv backend/.venv` | Created Python 3.12.10 virtual environment |
| `.\backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt` | Installed all dependencies cleanly |
| `.\.venv\Scripts\pytest.exe -q` (from `backend/`) | **5 passed, 1 warning in 0.55s** (Starlette deprecation warning for `httpx` vs `httpx2` in `fastapi.testclient`) |
| `git status -s` | Confirmed `.gitignore`, `backend/`, `docs/`, `pyproject.toml` tracked/untracked; `.venv/` ignored |

#### 2.16 Known limitations

- Only `GET /api/v1/health` is implemented; video upload, processing, job status, recipe retrieval, S3, Transcribe, Bedrock, FFmpeg, and worker loop are intentionally deferred.
- FFmpeg, Docker, and AWS CLI are still not installed on the local host.

#### 2.17 Next implementation task

- **Task 03 (pending authorization):** Implement Pydantic v2 domain schemas (`Video`, `Job`, `Recipe`, `Error` per `D-003`), SQLite persistence layer, and API endpoints (`POST /api/v1/videos`, `POST /api/v1/videos/{video_id}/process`, `GET /api/v1/jobs/{job_id}`, `GET /api/v1/recipes/{recipe_id}`) with stub/mocked processing.


---

### TASK 03 — API contract, SQLite persistence, and local mock processing (2026-12-17)

#### 2.18 Summary of implementation

Implemented the complete local API v1 contract (`GET /api/v1/health`, `POST /api/v1/videos`, `POST /api/v1/videos/{video_id}/process`, `GET /api/v1/jobs/{job_id}`, `GET /api/v1/recipes/{recipe_id}`), validated Pydantic v2 schemas, SQLite persistence layer, streaming local video storage abstraction, deterministic background mock processing (`PIPELINE_MODE=mock`), exported API integration contracts, and an automated 37-test `pytest` suite — all running locally without AWS credentials.

#### 2.19 Files created, modified, and deleted

- **Created:**
  - `backend/app/ids.py`
  - `backend/app/errors.py`
  - `backend/app/dependencies.py`
  - `backend/app/contracts.py`
  - `backend/app/schemas/common.py`
  - `backend/app/schemas/video.py`
  - `backend/app/schemas/job.py`
  - `backend/app/schemas/recipe.py`
  - `backend/app/repositories/database.py`
  - `backend/app/repositories/video_repository.py`
  - `backend/app/repositories/job_repository.py`
  - `backend/app/repositories/recipe_repository.py`
  - `backend/app/services/storage.py`
  - `backend/app/services/video_service.py`
  - `backend/app/services/job_service.py`
  - `backend/app/services/recipe_service.py`
  - `backend/app/processing/mock_processor.py`
  - `backend/app/api/routes_videos.py`
  - `backend/app/api/routes_jobs.py`
  - `backend/app/api/routes_recipes.py`
  - `backend/tests/conftest.py`
  - `backend/tests/test_schemas_and_db.py`
  - `backend/tests/test_api_lifecycle.py`
  - `backend/tests/test_contracts.py`
  - `contracts/openapi.yaml`
  - `contracts/recipe.schema.json`
  - `contracts/examples/upload-response.json`
  - `contracts/examples/job-queued.json`
  - `contracts/examples/job-processing.json`
  - `contracts/examples/job-completed.json`
  - `contracts/examples/recipe-response.json`
  - `contracts/examples/error-response.json`
- **Modified:**
  - `pyproject.toml` (added `python-multipart` and `pyyaml`)
  - `backend/requirements.txt` (added `python-multipart` and `pyyaml`)
  - `backend/.env.example` (added `MEDIA_DIR=./media`)
  - `backend/README.md` (documented API v1 routes and contract export command)
  - `backend/app/config.py` (added `MEDIA_DIR` setting)
  - `backend/app/main.py` (wired `ServiceContainer` and `AppError` JSON exception handler while preserving Task 02 handlers)
  - `backend/app/api/router.py` (mounted `videos`, `jobs`, and `recipes` routers alongside `health` and mapped `422` OpenAPI responses to `ErrorResponse`)
  - `backend/app/api/routes_health.py` (reused `HealthResponse` from `app.schemas.common` without changing behavior)
  - `backend/app/schemas/__init__.py`
  - `backend/app/repositories/__init__.py`
  - `backend/app/services/__init__.py`
  - `backend/app/processing/__init__.py`
  - `docs/DECISIONS.md` (added `D-011`, `D-012`, `D-013`, `D-014`)
  - `docs/DEVELOPMENT_REPORT.md` (appended Task 03 entry)
- **Deleted:**
  - None from Task 01 / Task 02 baseline.

#### 2.20 Database schema and relationships

SQLite (`sqlite3`, parameterized queries, `PRAGMA journal_mode = WAL`, `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, lazy thread-safe initialization):

- **`videos`:**
  - `video_id TEXT PRIMARY KEY`
  - `filename TEXT NOT NULL`
  - `content_type TEXT NOT NULL`
  - `size_bytes INTEGER NOT NULL CHECK (size_bytes > 0)`
  - `storage_backend TEXT NOT NULL` (`'local'`, future `'s3'`)
  - `storage_key TEXT NOT NULL UNIQUE` (`videos/{video_id}/original.<ext>`)
  - `status TEXT NOT NULL DEFAULT 'uploaded' CHECK (status IN ('uploaded'))`
  - `created_at TEXT NOT NULL`, `updated_at TEXT NOT NULL`
- **`jobs`:**
  - `job_id TEXT PRIMARY KEY`
  - `video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE`
  - `status TEXT NOT NULL CHECK (status IN ('queued', 'processing', 'completed', 'failed'))`
  - `stage TEXT NOT NULL CHECK (stage IN ('uploading', 'transcribing', 'extracting_frames', 'visual_analysis', 'aligning', 'generating_recipe', 'validating', 'completed'))`
  - `progress INTEGER NOT NULL DEFAULT 0 CHECK (progress >= 0 AND progress <= 100)`
  - `recipe_id TEXT REFERENCES recipes(recipe_id) ON DELETE SET NULL`
  - `error TEXT`
  - `created_at TEXT NOT NULL`, `updated_at TEXT NOT NULL`
  - Partial unique index `uq_jobs_non_failed_video ON jobs(video_id) WHERE status IN ('queued', 'processing', 'completed')` preventing duplicate active/completed jobs per video while permitting retries after `failed`.
- **`recipes`:**
  - `recipe_id TEXT PRIMARY KEY`
  - `video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE`
  - `job_id TEXT NOT NULL UNIQUE REFERENCES jobs(job_id) ON DELETE CASCADE`
  - `title TEXT NOT NULL`, `language TEXT`, `recipe_json TEXT NOT NULL`
  - `created_at TEXT NOT NULL`, `updated_at TEXT NOT NULL`

#### 2.21 API request/response structures and error codes

1. `GET /api/v1/health` → `200 OK`: `{"status": "ok"}`
2. `POST /api/v1/videos` (`multipart/form-data`, field `file`; extensions `.mp4/.mov/.m4v/.webm/.mkv/.avi`; video MIME validation; streaming limit `MAX_VIDEO_MB`) → `201 Created`: `{"video_id": "vid_...", "filename": "recipe.mp4", "status": "uploaded"}`
3. `POST /api/v1/videos/{video_id}/process` → `202 Accepted`: `{"job_id": "job_...", "video_id": "vid_...", "status": "queued"}` (returns existing `job_id` idempotently on duplicate calls)
4. `GET /api/v1/jobs/{job_id}` → `200 OK`: `{"job_id": "job_...", "status": "...", "stage": "...", "progress": 0..100, "recipe_id": "rcp_..." | null, "error": "..." | null}`
5. `GET /api/v1/recipes/{recipe_id}` → `200 OK`: validated `RecipeResponse` (`recipe_id`, `title`, `language`, `summary`, `video_url`, `ingredients`, `steps`, `warnings`).

Standardized error envelope `{"error": {"code": "<CODE>", "message": "<MESSAGE>"}}`:
- `INVALID_VIDEO_FORMAT` (`415`)
- `VIDEO_TOO_LARGE` (`413`)
- `VIDEO_NOT_FOUND` (`404`)
- `JOB_NOT_FOUND` (`404`)
- `RECIPE_NOT_FOUND` (`404`)
- `VALIDATION_ERROR` (`422`)
- `DATABASE_ERROR` (`500`)
- `PROCESSING_FAILED` (`500`)
- `INTERNAL_SERVER_ERROR` (`500`)

#### 2.22 Mock processing behavior (`PIPELINE_MODE=mock`)

- Triggered asynchronously via FastAPI `BackgroundTasks` after `POST /api/v1/videos/{video_id}/process` returns `status="queued"`.
- Transitions job stages sequentially in SQLite: `transcribing (15)` → `extracting_frames (35)` → `visual_analysis (60)` → `aligning (75)` → `generating_recipe (90)` → `validating (95)` → `completed (100)`.
- Generates a schema-validated Hinglish recipe fixture (`Homestyle Jeera Aloo (Mock Demo Fixture)`), leaves all confidence values `null` (zero fabricated scores), leaves unmeasured *"andaaz se"* / *"swaad anusaar"* quantities `null`, keeps `video_url` and `evidence_frames[*].image_url` `null` (zero exposed local paths), and includes an explicit `MOCK_MODE_NOTICE` warning.
- Any unexpected exception inside background execution is caught, logged safely, and recorded on the job row as `status="failed"`, `error="Video processing failed."`.

#### 2.23 Dependencies added or changed

| Package | Constraint | Installed Version in `backend/.venv` |
|---|---|---|
| `python-multipart` | `>=0.0.12,<1.0.0` | `0.0.35` |
| `pyyaml` | `>=6.0.0,<7.0.0` | `6.0.5` |

#### 2.24 Commands executed and test results

| Command | Result |
|---|---|
| `.\backend\.venv\Scripts\python.exe -m pip install "python-multipart>=0.0.12,<1.0.0" "pyyaml>=6.0.0,<7.0.0"` | Installed `python-multipart 0.0.35`; verified `pyyaml 6.0.5` |
| `$env:PYTHONPATH = "backend"; .\backend\.venv\Scripts\python.exe -m app.contracts` | Generated `contracts/openapi.yaml`, `contracts/recipe.schema.json`, and 6 JSON examples under `contracts/examples/` |
| `.\backend\.venv\Scripts\pytest.exe -q` (from repo root) | **34 passed, 1 warning in 1.42s** (initial suite) |
| `.\.venv\Scripts\pytest.exe -q` (from `backend/` after adding failure/cleanup tests) | **37 passed, 1 warning in 1.23s** (Starlette deprecation warning for `httpx` vs `httpx2` in `fastapi.testclient`) |

#### 2.25 Known issues and remaining limitations

- **Known issues:** Only the non-blocking upstream `StarletteDeprecationWarning` from `fastapi.testclient` regarding `httpx` vs `httpx2`.
- **Remaining limitations:**
  - `LocalVideoStorage` stores media on local disk (`MEDIA_DIR`); Amazon S3 storage and pre-signed URLs (`video_url`, `evidence_frames[*].image_url`) are not yet integrated.
  - `PIPELINE_MODE=mock` executes in-process via FastAPI `BackgroundTasks`; the standalone polling worker loop (`backend/app/worker/`), FFmpeg audio/frame extraction, Amazon Transcribe speech-to-text, and Amazon Bedrock multimodal analysis/recipe generation are deferred to subsequent tasks.
  - FFmpeg, Docker, and AWS CLI remain uninstalled on the local host machine.

#### 2.26 Next task

- **Task 04 (pending authorization):** Implement the standalone asynchronous Python worker process (`app/worker/`) with atomic SQLite job claiming/polling, stage heartbeats, retry/failure handling, and S3 storage adapter (with mocked/local S3 tests).


---

### TASK 04 — Independent background worker and reliable job processing (2026-12-17)

#### 2.27 Worker architecture

Implemented an independently executable Python background worker package (`backend/app/worker/`) sharing the same SQLite database (`DATABASE_URL`) and repositories (`Database`, `VideoRepository`, `JobRepository`, `RecipeRepository`, `MockRecipeProcessor`) as the FastAPI application:

- **Decoupled enqueue-only API (`backend/app/services/job_service.py`, `backend/app/api/routes_videos.py`):** `POST /api/v1/videos/{video_id}/process` now strictly validates pipeline availability and enqueues/returns the `queued` job record in SQLite (`202 Accepted`) without running the processing pipeline inside the FastAPI request or FastAPI `BackgroundTasks`. The external HTTP API contract is 100% unchanged.
- **CLI Entrypoint (`backend/app/worker/main.py`):** Executable via `python -m app.worker.main` (or `python -m app.worker.main --once`), configures structured stdout logging, registers `SIGINT` / `SIGTERM` graceful shutdown handlers, and starts `WorkerRunner`.
- **Polling Runner & Heartbeat Monitor (`backend/app/worker/runner.py`):** Polls SQLite at `WORKER_POLL_INTERVAL`, runs abandoned-job recovery, claims one `queued` job atomically, spawns a daemon `_JobHeartbeatMonitor` thread refreshing `jobs.heartbeat_at` every `WORKER_HEARTBEAT_INTERVAL`, delegates processing to `WorkerPipeline`, and exits cleanly upon shutdown request after completing any active job.
- **Pipeline Executor (`backend/app/worker/pipeline.py`):** Reuses `MockRecipeProcessor.run_stages_and_generate_recipe`, validates the `job -> video` relationship, commits stage/progress updates (`transcribing` → `extracting_frames` → `visual_analysis` → `aligning` → `generating_recipe` → `validating`) in short discrete transactions (never holding SQLite transactions open during processing), persists the schema-validated recipe idempotently, classifies failures into permanent vs. recoverable, and emits structured JSON log lines (`worker_started`, `job_claimed`, `job_stage_updated`, `job_completed`, `job_retry_scheduled`, `job_failed_permanent`, `job_failed_max_attempts`, `job_abandoned_recovered`, `worker_shutdown_requested`, `worker_stopped`).
- **Storage interface preservation:** `backend/app/services/storage.py` (`VideoStorage` / `LocalVideoStorage`) was left completely untouched so an Amazon S3 adapter can be plugged in during the next task.

#### 2.28 Files created and modified

- **Created:**
  - `backend/app/worker/pipeline.py`
  - `backend/app/worker/runner.py`
  - `backend/app/worker/main.py`
  - `backend/tests/test_worker.py`
- **Modified:**
  - `backend/app/worker/__init__.py` (exported worker runner, pipeline, and error classes)
  - `backend/app/repositories/database.py` (added non-destructive `PRAGMA table_info(jobs)` column migration, `BEGIN IMMEDIATE` transaction support, and bounded SQLite lock-contention retry backoff)
  - `backend/app/repositories/job_repository.py` (added worker lifecycle fields on `JobRecord`, atomic `claim_next_queued_job` with `UPDATE ... RETURNING *`, `touch_heartbeat`, `update_processing_stage`, `requeue_for_retry`, and `recover_abandoned_jobs`)
  - `backend/app/repositories/recipe_repository.py` (added idempotent duplicate-recipe prevention by `job_id`/`video_id`, lease check, `get_record_by_job_id`, and `count_by_video_id`)
  - `backend/app/repositories/__init__.py` (exported `RecoveredJobInfo`)
  - `backend/app/processing/mock_processor.py` (added reusable `run_stages_and_generate_recipe` callback API while keeping `process_job` intact)
  - `backend/app/config.py` (added `WORKER_POLL_INTERVAL=1.0`, `WORKER_MAX_ATTEMPTS=3`, `WORKER_HEARTBEAT_INTERVAL=5.0`)
  - `backend/.env.example` (documented worker configuration variables)
  - `backend/app/services/job_service.py` (enqueue-only `start_processing`)
  - `backend/app/dependencies.py` (updated `JobService` wiring)
  - `backend/app/api/routes_videos.py` (removed FastAPI `BackgroundTasks` coupling from `POST /videos/{video_id}/process`)
  - `contracts/openapi.yaml` (re-exported via `python -m app.contracts` to synchronize route docstring)
  - `backend/tests/test_api_lifecycle.py` (updated mock lifecycle tests to run `WorkerRunner` against API-enqueued jobs)
  - `backend/README.md` (added dual-terminal API + worker startup instructions)
  - `docs/DECISIONS.md` (accepted `D-006` and added `D-015`)
  - `docs/DEVELOPMENT_REPORT.md` (appended Task 04 entry)

#### 2.29 Database migrations

`Database.initialize()` now performs non-destructive schema migration on existing SQLite databases by inspecting `PRAGMA table_info(jobs)` and executing `ALTER TABLE jobs ADD COLUMN ...` only for missing columns before creating new indexes:

- `error_code TEXT`
- `attempt_count INTEGER NOT NULL DEFAULT 0`
- `worker_id TEXT`
- `started_at TEXT`
- `heartbeat_at TEXT`
- `completed_at TEXT`
- New indexes: `idx_jobs_claim_queue ON jobs(status, created_at)` and `idx_jobs_heartbeat ON jobs(status, heartbeat_at)`.

Verified via `test_backward_compatible_migration_preserves_task03_sqlite_data` against a pre-populated Task 03 schema SQLite file with zero data loss.

#### 2.30 Job claiming, recovery, and retry behavior

- **Atomic job claiming:** `JobRepository.claim_next_queued_job` opens a short `BEGIN IMMEDIATE` transaction (serializing concurrent writers with `PRAGMA busy_timeout = 10000` plus bounded retry backoff) and runs a single `UPDATE jobs SET status='processing', worker_id=?, attempt_count=attempt_count+1, started_at=?, heartbeat_at=?, ... WHERE job_id = (SELECT job_id FROM jobs WHERE status='queued' AND attempt_count < ? ORDER BY created_at ASC, job_id ASC LIMIT 1) AND status='queued' RETURNING *`, closing the connection immediately before stage execution begins.
- **Retry classification:**
  - *Permanent errors* (`PermanentProcessingError`, Pydantic `ValidationError`, missing/invalid video record, `InvalidVideoFormatError`, `VideoNotFoundError`): transition directly to `status='failed'` on attempt 1 with a safe public message and `error_code` (never retried).
  - *Recoverable errors* (`RecoverableProcessingError` and transient runtime/DB/I/O exceptions): re-queued (`status='queued'`, `stage='uploading'`, `progress=0`, `worker_id=NULL`) while `attempt_count < WORKER_MAX_ATTEMPTS`, and marked `status='failed'` once `attempt_count >= WORKER_MAX_ATTEMPTS` without exposing tracebacks or internal secrets.
- **Abandoned job recovery:** `WorkerRunner` enforces a safe stale timeout of `max(30.0, WORKER_HEARTBEAT_INTERVAL * 6.0)` (and never below `3x WORKER_HEARTBEAT_INTERVAL`) so briefly delayed heartbeats are never touched. Stale `processing` jobs older than the cutoff are completed if their recipe row already exists, re-queued if `attempt_count < WORKER_MAX_ATTEMPTS`, or marked `failed` (`ABANDONED_MAX_ATTEMPTS`) otherwise.
- **Duplicate recipe prevention:** `RecipeRepository.save_and_complete_job` checks for an existing recipe by `job_id` or `video_id` inside an `IMMEDIATE` transaction, returning the existing recipe and completing the job without inserting duplicate rows.

#### 2.31 Commands to run API and worker independently & test results

- **Start API (from `backend/`):**
  ```powershell
  uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
  ```
- **Start Worker (from `backend/`):**
  ```powershell
  python -m app.worker.main
  ```

| Command | Result |
|---|---|
| `$env:PYTHONPATH = "backend"; .\backend\.venv\Scripts\python.exe -m app.contracts` | Synchronized `contracts/openapi.yaml` |
| `.\.venv\Scripts\pytest.exe -q` (from `backend/`) | **47 passed, 1 warning in 4.15s** (37 Task 02–03 tests + 10 Task 04 worker, migration, concurrency, retry, heartbeat, recovery, and subprocess CLI tests) |

#### 2.32 Known limitations and next implementation task

- **Known limitations:**
  - Processing pipeline still executes the deterministic local mock fixture (`PIPELINE_MODE=mock`); Amazon S3, FFmpeg audio/frame extraction, Amazon Transcribe, and Amazon Bedrock are not yet integrated.
  - SQLite WAL concurrency targets single-host deployment (API + single worker, or small local worker count on shared local disk), not multi-host distributed workers.
- **Next task (Task 05, pending authorization):** Implement the Amazon S3 `VideoStorage` adapter (streaming upload to S3, server-side encryption, deterministic object key layout, and short-lived pre-signed GET URLs for `video_url` and evidence frames) with mocked/local unit tests preserving local mock mode compatibility.


---

### TASK 05 — Amazon S3 storage integration (2026-12-17)

#### 2.33 S3 architecture

- **Selection:** `STORAGE_BACKEND=local` (default) or `s3`, resolved by `app/services/storage_factory.py::build_storage`. Used by both the API (`app/dependencies.py`) and the worker (`app/worker/runner.py`). Local mode needs no AWS credentials and never creates a boto3 client (verified by a test that makes boto3 client creation fail).
- **Adapter:** `app/services/s3_storage.py::S3VideoStorage` implements the (extended) `VideoStorage` protocol: streaming upload, `exists` (HEAD), `download_to_path`, `local_copy` (temp download removed on exit), `put_file`, `generate_presigned_url`, `delete`. Lazy boto3 client from the **default credential chain**, region `AWS_REGION`, SigV4, standard retry mode (3 attempts), 5 s connect / 30 s read timeouts.
- **Keys** (`app/services/storage_keys.py`): `videos/{video_id}/original/{filename}`, `videos/{video_id}/frames/{frame_id}.jpg`, `videos/{video_id}/audio/audio.flac`, `videos/{video_id}/transcript.json`; strict whitelist validation on every S3 operation; filename sanitization for keys only.
- **Upload flow:** multipart `file` → extension/MIME validation (unchanged) → chunks streamed to a temp file (size cap enforced mid-stream) → `upload_fileobj` with `ServerSideEncryption` and `ContentType` → SQLite row stores `storage_backend='s3'` and the key → temp file removed. On DB failure the object is deleted; on upload failure a best-effort delete runs.
- **Worker flow:** claim job → load video row → reject backend mismatch → `storage.local_copy(key)` (S3 download to a private temp dir, `WORKER_TEMP_DIR` or system temp) → pass local `Path` to the pipeline → temp dir removed even on failure. Missing object / bad config fail permanently; unavailable storage re-queues up to `WORKER_MAX_ATTEMPTS`.
- **Recipe URLs:** `RecipeService` attaches presigned `video_url` and per-frame `image_url` at response time for existing assets only; otherwise `null`. Never persisted, never logged.
- **API contract:** no route or response-field changes. Only an additional documented `503` on `POST /api/v1/videos` (`contracts/openapi.yaml` re-exported and verified by the drift test).

#### 2.34 Files created and modified

- **Created:** `backend/app/services/s3_storage.py`, `backend/app/services/storage_keys.py`, `backend/app/services/storage_factory.py`, `backend/tests/test_s3_storage.py`, `docs/AWS_SETUP.md`.
- **Modified:**
  - `backend/app/services/storage.py` (extended `VideoStorage` protocol; `LocalVideoStorage` gains `exists`, `download_to_path`, `local_copy`, `put_file`, `generate_presigned_url`, `supports_presigned_urls`; upload/key behavior unchanged; `get_public_or_presigned_url` replaced by `generate_presigned_url`, it had no callers)
  - `backend/app/services/video_service.py` (passes `filename`/`content_type`; threadpool-safe cleanup)
  - `backend/app/services/recipe_service.py` (dynamic presigned URLs)
  - `backend/app/repositories/recipe_repository.py` (`get_record_by_id`)
  - `backend/app/errors.py` (`StorageError` family)
  - `backend/app/config.py` (`STORAGE_BACKEND`, `S3_SSE`, `S3_KMS_KEY_ID`, `PRESIGNED_URL_EXPIRES_SECONDS`, `WORKER_TEMP_DIR`)
  - `backend/app/dependencies.py`, `backend/app/api/routes_videos.py` (503 documented)
  - `backend/app/processing/mock_processor.py` (accepts `video_path`)
  - `backend/app/worker/pipeline.py`, `backend/app/worker/runner.py` (storage-aware fetch, error classification)
  - `backend/.env.example`, `backend/README.md`, `backend/requirements.txt`, `pyproject.toml`
  - `contracts/openapi.yaml` (re-exported)
  - `backend/tests/conftest.py` (autouse fixture clears ambient AWS credentials/profile), `backend/tests/test_worker.py` (seed helper now writes the real video file, because the worker now actually fetches it)
  - `docs/DECISIONS.md` (`D-016` to `D-019`), `docs/DEVELOPMENT_REPORT.md`
- **Deleted:** none.

#### 2.35 Dependencies

| Package | Constraint | Installed |
|---|---|---|
| `boto3` | `>=1.45.2,<1.46.0` | 1.45.2 (botocore 1.45.2, s3transfer 0.19.4) |
| `moto[s3]` (tests) | `>=5.2.7,<5.3.0` | 5.2.7 |

The AWS CLI was **not** installed. `pyproject.toml` lists boto3 as a runtime dependency and moto in the `dev` extra.

#### 2.36 Security decisions

See `D-017`. Highlights: private bucket (documented, never created by the app), default credential chain only, SSE on every write, strict key whitelist, short-lived presigned URLs (default 900 s, max 3600 s), no signed URL/credential/AWS-message logging (tested via `caplog`), generic client-facing storage errors (`STORAGE_CONFIGURATION_ERROR` 500, `STORAGE_UNAVAILABLE` 503, `STORAGE_OBJECT_NOT_FOUND`).

#### 2.37 Commands executed and actual test results

| Command | Result |
|---|---|
| `pip install "boto3>=1.40,<2.0" "moto[s3]>=5.1,<6.0"` (backend venv) | Installed boto3 1.45.2, moto 5.2.7 |
| `pytest -q` after storage refactor, before new tests | 46 passed, **1 failed**: `test_openapi_yaml_is_synchronized_with_fastapi_app` (I had added the 503 response; the drift test caught it) |
| `python -m app.contracts` then `pytest -q` | 47 passed |
| `pytest tests\test_s3_storage.py -q` | 28 passed |
| `pytest -q` (from `backend/`, final) | **75 passed, 1 warning in 9.40s** (same non-blocking Starlette `httpx` deprecation warning as before) |

All S3 tests run against Moto with fake credentials; no real AWS account, network call or resource was used.

#### 2.38 Remaining limitations

- Verified only against Moto, **not a real AWS account**. Real-AWS behavior (IAM edge cases, `HEAD` 403 vs 404 without `s3:ListBucket`, SSE-KMS permissions) is untested.
- `HeadObject` cannot distinguish a missing bucket from a missing key (both 404), so a missing bucket surfaces as `STORAGE_CONFIGURATION_ERROR` on upload but as "object not found" on read paths.
- Existing local-mode videos are not migrated to S3 (`STORAGE_BACKEND_MISMATCH`); there is no migration tool.
- Frames, audio and transcript upload paths exist (`put_file`, key helpers) but nothing generates them until FFmpeg/Transcribe tasks; evidence-frame URLs are `null` for mock recipes.
- Each recipe request performs one `HEAD` per frame plus one for the video (sequential); fine for small recipes, but could be batched/cached later.
- Upload stages the full file on local disk before sending to S3 (bounded by `MAX_VIDEO_MB`); direct-to-S3 presigned browser uploads are a possible future optimization.
- No CORS configuration is documented for browsers playing presigned URLs from another origin (add an S3 CORS rule for `GET` from the frontend origin when needed).

#### 2.39 Next implementation task

- **Task 06 (pending authorization):** FFmpeg/ffprobe media processing in the worker: duration validation (`MAX_VIDEO_SECONDS`), audio extraction (`audio/audio.flac`), timestamped frame extraction (`frames/{frame_id}.jpg`) uploaded through `put_file`, using the existing `local_copy` path. FFmpeg is not installed on the host yet, so installation (and Docker) will need to be arranged first. Transcribe and Bedrock follow after that.


---

### TASK 06 — FFmpeg audio and timestamped frame extraction (2026-12-17)

#### 2.40 Architecture and processing flow

Implemented a storage-agnostic media probing and extraction layer (`backend/app/processing/ffmpeg_service.py` + `backend/app/schemas/media.py`) integrated into the standalone worker (`backend/app/worker/pipeline.py` and `runner.py`) without altering any external REST routes, response schemas, or SQLite tables:

1. **Claim queued job:** Worker atomically claims a `queued` job from SQLite (`status='processing'`).
2. **Obtain original video:** `WorkerPipeline` opens `storage.local_copy(video.storage_key)` (yielding the local file for `STORAGE_BACKEND=local` or downloading to a private temp directory for `STORAGE_BACKEND=s3`).
3. **Verify tools & probe video (`ffprobe`):** `FFmpegMediaService.verify_binaries()` checks `FFPROBE_PATH` and `FFMPEG_PATH`; `probe_video()` runs `ffprobe -v error -print_format json -show_format -show_streams` (`shell=False`), extracting container format, duration, byte size, dimensions, rational frame rate, video codec, and audio stream availability/codec/channels/sample rate, then validates against `MAX_VIDEO_MB`, `MAX_VIDEO_SECONDS`, video stream presence, and `REQUIRE_AUDIO_STREAM`.
4. **Extract FLAC audio (`ffmpeg`):** When `has_audio=True`, extracts mono 16 kHz FLAC (`audio.flac`) inside an isolated `tempfile.mkdtemp(prefix="andaaz_ffmpeg_")` scratch directory; when `has_audio=False` and `REQUIRE_AUDIO_STREAM=False`, skips FLAC extraction cleanly (`manifest.audio=None`).
5. **Extract timestamped JPEG frames (`ffmpeg`):** Computes `effective_interval = max(FRAME_SAMPLE_INTERVAL_SECONDS, duration / MAX_EXTRACTED_FRAMES)` and runs `ffmpeg` with `select='isnan(prev_selected_t)+gte(t-prev_selected_t,...)',scale='min(1280,iw)':-2,showinfo` and `-vsync vfr`, parsing `pts_time` from `showinfo` so every frame retains its exact presentation timestamp from the original video timeline.
6. **Upload artifacts via `VideoStorage.put_file`:** Uploads `videos/{video_id}/audio/audio.flac`, `videos/{video_id}/frames/frame_{millis:09d}.jpg`, and `videos/{video_id}/manifest.json` (`MediaArtifactManifest`). If any upload fails mid-way, partially uploaded derived objects are deleted best-effort while the original uploaded video is preserved untouched.
7. **Cleanup & completion:** Scratch temp files are unconditionally deleted in `finally:`. In `PIPELINE_MODE=media`, the worker verifies the persisted manifest (`JobStage.VALIDATING`) and marks the job `completed` (`progress=100`, `recipe_id=None`). In `PIPELINE_MODE=mock` (default `MEDIA_EXTRACTION_ENABLED=false`), mock mode remains 100% functional without FFmpeg installed; setting `MEDIA_EXTRACTION_ENABLED=true` runs real FFmpeg extraction prior to mock recipe completion (enabling live S3 presigned URLs for both `video_url` and extracted `evidence_frames[*].image_url`).

#### 2.41 Files created and modified

- **Created:**
  - `backend/app/schemas/media.py` (`ProbedVideoMetadata`, `ExtractedAudioArtifact`, `ExtractedFrameArtifact`, `MediaArtifactManifest`)
  - `backend/app/processing/ffmpeg_service.py` (`FFmpegMediaService`, `parse_showinfo_timestamps`, and structured `MediaProcessingError` subclasses)
  - `backend/tests/test_ffmpeg_media.py` (16 unit, subprocess, rollback, local worker, Moto S3 worker, and real-binary integration tests)
- **Modified:**
  - `backend/app/services/storage_keys.py` (added `manifest_key` and whitelisted `videos/{video_id}/manifest.json` in `S3_KEY_PATTERN`)
  - `backend/app/schemas/__init__.py` (exported media manifest schemas)
  - `backend/app/processing/__init__.py` (exported `FFmpegMediaService` and media error classes)
  - `backend/app/processing/mock_processor.py` (optional `extracted_frame_timestamps` and `skip_extraction_stages` support)
  - `backend/app/repositories/job_repository.py` (added `mark_completed_without_recipe` for `PIPELINE_MODE=media`)
  - `backend/app/services/job_service.py` (added `"media"` to `SUPPORTED_PIPELINE_MODES`)
  - `backend/app/worker/pipeline.py` (integrated `FFmpegMediaService`, `load_media_manifest`, media substage progress updates, and permanent vs. retryable media error mapping)
  - `backend/app/worker/runner.py` (wired `FFmpegMediaService.from_settings`)
  - `backend/app/worker/__init__.py` (exported `load_media_manifest`)
  - `backend/app/config.py` & `backend/.env.example` (added FFmpeg/ffprobe settings)
  - `backend/tests/test_worker.py` (replaced hardcoded `12:00 UTC` timestamp in `test_abandoned_job_recovery_and_briefly_delayed_heartbeat_protection` with `datetime.now(UTC)` so wall-clock progression does not skew stale cutoff assertions)
  - `backend/README.md` (documented Windows FFmpeg installation, verification commands, and `PIPELINE_MODE=media`)
  - `docs/DECISIONS.md` (added `D-020`, `D-021`, `D-022`)
  - `docs/DEVELOPMENT_REPORT.md` (appended Task 06 entry)
- **API contracts (`contracts/`):** Verified unchanged (no externally visible route or response schema changes).

#### 2.42 FFmpeg configuration and extraction parameters

| Setting | Default | Purpose |
|---|---|---|
| `MEDIA_EXTRACTION_ENABLED` | `false` | Opt-in FFmpeg extraction during `PIPELINE_MODE=mock` (always on when `PIPELINE_MODE=media`) |
| `FFMPEG_PATH` / `FFPROBE_PATH` | `ffmpeg` / `ffprobe` | Executable names on `PATH` or full filesystem paths |
| `FFPROBE_TIMEOUT_SECONDS` | `30` | Subprocess timeout for metadata probing |
| `FFMPEG_TIMEOUT_SECONDS` | `180` | Subprocess timeout for audio or frame extraction |
| `AUDIO_SAMPLE_RATE` / `AUDIO_CHANNELS` | `16000` / `1` | Mono 16 kHz FLAC parameters for Amazon Transcribe |
| `REQUIRE_AUDIO_STREAM` | `false` | When `false`, silent videos skip FLAC extraction gracefully; when `true`, missing audio fails permanently |
| `FRAME_SAMPLE_INTERVAL_SECONDS` | `2.0` | Base cadence in seconds between sampled visual frames |
| `MAX_EXTRACTED_FRAMES` | `60` | Upper bound on frames per video (dynamically widens sampling interval on longer videos) |
| `FRAME_MAX_DIMENSION` | `1280` | Max width (`scale='min(1280,iw)':-2`, no upscaling, aspect ratio preserved) |
| `FRAME_JPEG_QUALITY` | `3` | FFmpeg MJPEG `-q:v` quality (`2..31`, lower is higher quality) |

#### 2.43 Local Windows environment audit

Checked `Get-Command ffmpeg` / `Get-Command ffprobe` and common Windows install paths (`WinGet\Links`, `C:\ffmpeg\bin`, `Chocolatey`, `Scoop`): **neither `ffmpeg` nor `ffprobe` is installed on this host**. Per Phase 7 constraints, no software was silently installed and `PATH` was not modified; Windows installation and verification steps were documented in `backend/README.md`.

#### 2.44 Tests executed, actual results, and skipped tests

| Command | Result |
|---|---|
| `.\.venv\Scripts\pytest.exe -q` (regression check before new tests) | **75 passed, 1 warning in 9.66s** |
| `.\.venv\Scripts\pytest.exe -q -rs` (final full suite from `backend/`) | **90 passed, 1 skipped, 1 warning in 11.54s** |

- **Skipped test (1):** `tests/test_ffmpeg_media.py::test_real_ffmpeg_binary_end_to_end_synthetic_mp4_extraction` — skipped via `@pytest.mark.skipif(not HAS_REAL_FFMPEG, ...)` because real `ffmpeg`/`ffprobe` binaries are not installed on this Windows host. Once FFmpeg is installed, this test automatically generates a 3-second synthetic H.264+AAC `.mp4` via `lavfi` (`testsrc` + `sine`) and verifies real binary probing, FLAC extraction, and JPEG frame extraction end-to-end. Real OS `subprocess.run(..., shell=False)` execution was verified on this host via `test_real_os_subprocess_execution_via_configurable_wrapper_scripts` using `.cmd` wrapper scripts around `sys.executable`.

#### 2.45 Known limitations and next recommended task

- **Known limitations:**
  - Real `ffmpeg.exe` / `ffprobe.exe` binary execution (`test_real_ffmpeg_binary_end_to_end_synthetic_mp4_extraction`) remains skipped on this developer host until FFmpeg is installed via `winget install --id Gyan.FFmpeg -e` or configured via `FFMPEG_PATH` / `FFPROBE_PATH`.
  - Frame sampling currently uses uniform cadence (`FRAME_SAMPLE_INTERVAL_SECONDS` + `MAX_EXTRACTED_FRAMES` cap) rather than scene-change heuristics, keeping timestamp behavior deterministic and predictable for initial Bedrock multimodal alignment.
  - In `PIPELINE_MODE=media`, jobs complete after saving `videos/{video_id}/manifest.json` (`recipe_id=null`) because Amazon Transcribe, speech-visual alignment, and Amazon Bedrock recipe generation are intentionally deferred.
- **Next recommended task (Task 07):** Implement Amazon Transcribe integration in the worker (consuming `videos/{video_id}/audio/audio.flac` and `videos/{video_id}/manifest.json`, handling Hindi/Hinglish speech recognition with word/segment timestamps, persisting `videos/{video_id}/transcript.json`, and gracefully handling silent videos where `manifest.audio` is `null`).


---

### TASK 06 FIX — Windows FFmpeg 9.1 real integration test diagnosis and fix (2026-12-17)

#### 2.46 Root cause analysis

- **Installed binary:** `ffmpeg version 9.1-full_build-www.gyan.dev` (WinGet `Gyan.FFmpeg`).
- **Captured `stderr` from `FFmpegMediaService.extract_frames()`:**
  ```text
  Unrecognized option 'vsync'.
  Error splitting the argument list: Option not found
  ```
- **Why exit code `2880417800` (`0xABAFB008`) occurred:** This was **not** a native process crash or Windows argument-quoting/path failure. In FFmpeg (`libavutil/error.h`), `AVERROR_OPTION_NOT_FOUND` is `FFERRTAG(0xF8, 'O', 'P', 'T') = -0x54504FF8` (`-1414549496`). Because Windows Win32 `GetExitCodeProcess` represents process exit codes as unsigned 32-bit `DWORD` values, `-1414549496 mod 2^32` is reported by Python on Windows as `2880417800` (`0xABAFB008`).
- **Underlying cause:** The legacy `-vsync` CLI option (deprecated since FFmpeg 5.1 in favor of `-fps_mode`) was removed in FFmpeg 9.1, causing `extract_frames()` to abort during CLI option parsing while `probe_video()` and `extract_audio_flac()` succeeded.

#### 2.47 Exact fix and diagnostic improvements

- **FFmpeg option compatibility (`backend/app/processing/ffmpeg_service.py`):** Replaced `"-vsync", "vfr"` with `"-fps_mode", "vfr"` in `FFmpegMediaService.extract_frames()`, and extended `_SHOWINFO_PTS_RE` to also accept optional scientific-notation exponents (`e.g. 1.2e-05`) alongside integer (`pts_time:0`, `pts_time:1`, `pts_time:2`) and decimal `pts_time` outputs. All frame-interval, max-dimension, max-frame-count, `shell=False`, timeout, and temp-cleanup behaviors remain unchanged.
- **Safe developer diagnostics (`backend/app/processing/ffmpeg_service.py`, `backend/app/processing/__init__.py`):**
  - Added `format_return_code(returncode)` formatting exit codes with raw, signed 32-bit, and hex representations (e.g. `2880417800 (signed=-1414549496, hex=0xabafb008)`).
  - Added `sanitize_media_stderr(stderr_text)` and included `detail=...` in non-zero `ffprobe`/`ffmpeg` warning logs so option/codec errors are immediately visible in local logs while Windows/UNC/POSIX paths (`<path>`), URLs (`<redacted-url>`), signed query parameters (`?<redacted-params>`), AWS access keys (`<redacted-key>`), and SEI hex dumps are stripped. Public API error messages remain generic and never expose `stderr`.
- **Strengthened tests (`backend/tests/test_ffmpeg_media.py`):**
  - `test_real_ffmpeg_binary_end_to_end_synthetic_mp4_extraction` now asserts exact original presentation timestamps (`[0.0, 1.0, 2.0]`), stored frame objects, stored FLAC audio, and persisted `manifest.json` against real Windows FFmpeg 9.1.
  - Added `test_sanitized_stderr_diagnostics_preserve_ffmpeg_error_and_redact_sensitive_tokens`.

#### 2.48 Actual test results

| Command (from `backend/`) | Result |
|---|---|
| `python -m pytest -q tests/test_ffmpeg_media.py -rs` | **17 passed, 0 skipped, 1 warning in 2.44s** (including real FFmpeg 9.1 synthetic MP4 generation, probing, FLAC extraction, and timestamped frame extraction) |
| `python -m pytest -q -rs` | **92 passed, 0 skipped, 1 warning in 11.89s** |

#### 2.49 Remaining limitations

- `-fps_mode vfr` requires FFmpeg 5.1+ (released July 2022; satisfied by FFmpeg 9.1 on Windows and current Linux container distributions such as Debian Bookworm / Ubuntu 24.04).
- Terminals or IDE processes opened *before* running `winget install --id Gyan.FFmpeg -e` on Windows must be restarted (or reload `Path` from Windows user environment variables) so `shutil.which("ffmpeg")` resolves the newly installed binary without needing explicit `FFMPEG_PATH` / `FFPROBE_PATH` entries.
- Amazon Transcribe (`Task 07`) and Amazon Bedrock (`Task 08`) remain intentionally unimplemented.


---

### TASK 07 — Amazon Transcribe Hindi/Hinglish speech transcription (2026-12-17)

#### 2.50 Architecture

Implemented speech transcription for extracted cooking-video audio inside the existing independent worker architecture without adding external queues, changing `/api/v1` API contracts, or modifying the final recipe schema:

- **Transcript Schema & Normalizer (`backend/app/schemas/transcript.py`):** Pydantic v2 models (`TranscriptDocument`, `TranscriptItem`, `TranscriptSegment`) separating word-level `items` (`pronunciation` vs. `punctuation`) from utterance-level `segments`, preserving original Hindi/Hinglish wording without translation, preserving provider-supplied speaker labels and timestamps, and keeping missing confidence strictly `null`. `normalize_aws_transcribe_output()` parses Amazon Transcribe JSON (`results.transcripts`, `results.items`, `results.speaker_labels`, `results.audio_segments`) with strict validation.
- **Transcription Services (`backend/app/services/transcription.py`, `backend/app/services/transcription_factory.py`):**
  - `MockTranscriptionService` (`TRANSCRIPTION_PROVIDER=mock`, default): offline deterministic Hindi/Hinglish (`hi-IN`) cooking transcript with sample word timestamps, punctuation items, explicit sample confidences + nullable confidence example, simulated failure support, and explicit mock metadata.
  - `AWSTranscribeService` (`TRANSCRIPTION_PROVIDER=aws_transcribe`): boto3 batch Transcribe client using the default AWS credential chain, `s3://` private audio input (`videos/{video_id}/audio/audio.flac`), private S3 raw output (`videos/{video_id}/transcribe_raw/{job_name}.json`), deterministic job naming, pre-submission `GetTranscriptionJob` + `ConflictException` duplicate prevention, bounded polling (`TRANSCRIBE_POLL_INTERVAL_SECONDS`, `TRANSCRIBE_MAX_WAIT_SECONDS`), safe error translation, and best-effort raw output cleanup.
  - Storage helpers `store_and_verify_transcript()` and `load_transcript()` store and verify `videos/{video_id}/transcript.json` through `VideoStorage` (`LocalVideoStorage` or `S3VideoStorage`).
- **Worker Pipeline Integration (`backend/app/worker/pipeline.py`, `runner.py`, `job_service.py`) — Strictly Honoring `D-023`:**
  - Added `PIPELINE_MODE=standard` executing media extraction (reusing existing `manifest.json` on retry/restart) → transcription (handling silent videos gracefully when `manifest.audio is None`, validating audio presence, persisting `transcription_job_name`, storing & verifying `transcript.json`) → advancing the job to `JobStage.VISUAL_ANALYSIS` (`status="processing"`, `progress=75`, `recipe_id=null`) via `JobRepository.advance_stage_and_release_lease()`.
  - Transcription completion **never** marks the overall job `completed`; final `completed` status in the integrated pipeline remains strictly reserved for validated recipe generation with a valid non-null `recipe_id`. `PIPELINE_MODE=mock` and `PIPELINE_MODE=media` remain preserved.

#### 2.51 Files created, modified, and dependencies

- **Created:**
  - `backend/app/schemas/transcript.py`
  - `backend/app/services/transcription.py`
  - `backend/app/services/transcription_factory.py`
  - `backend/tests/test_transcription.py`
- **Modified:**
  - `backend/app/schemas/__init__.py` (exported transcript schemas & normalizer)
  - `backend/app/services/__init__.py` (exported transcription services, errors, and factory)
  - `backend/app/services/storage_keys.py` (added `transcribe_raw_key` and whitelisted `videos/{video_id}/transcribe_raw/{job_name}.json`)
  - `backend/app/repositories/database.py` (non-destructive migration adding 4 nullable transcription metadata columns to `jobs`)
  - `backend/app/repositories/job_repository.py` (added transcription fields on `JobRecord`, `update_transcription_metadata`, and `advance_stage_and_release_lease`)
  - `backend/app/services/job_service.py` (added `"standard"` to `SUPPORTED_PIPELINE_MODES`)
  - `backend/app/worker/pipeline.py` & `backend/app/worker/runner.py` (wired transcription stage and `build_transcription_service`)
  - `backend/app/config.py` & `backend/.env.example` (added transcription configuration variables)
  - `backend/README.md`, `docs/AWS_SETUP.md`, `docs/DECISIONS.md` (`D-023`, `D-024`, `D-025`), `docs/DEVELOPMENT_REPORT.md`
- **New dependencies:** None (reused existing `boto3 1.45.2`, `moto[s3] 5.2.7`, `pydantic`, `fastapi`).

#### 2.52 Database migrations & configuration variables

- **SQLite migration (`jobs` table, non-destructive `ALTER TABLE` if absent):**
  - `transcription_job_name TEXT`
  - `transcription_provider TEXT`
  - `transcription_status TEXT`
  - `transcript_key TEXT`
  - Verified against a pre-populated Task 06 SQLite database via `test_backward_compatible_sqlite_migration_adds_transcription_columns_preserving_data` with zero data loss.
- **Configuration variables added:**
  - `TRANSCRIPTION_PROVIDER` (`mock` | `aws_transcribe`, default `mock`)
  - `TRANSCRIBE_LANGUAGE_CODE` (default `hi-IN`)
  - `TRANSCRIBE_POLL_INTERVAL_SECONDS` (default `5.0`)
  - `TRANSCRIBE_MAX_WAIT_SECONDS` (default `300`)
  - `TRANSCRIBE_JOB_NAME_PREFIX` (default `andaaz-se`)
  - `TRANSCRIBE_MAX_RETRIES` (default `3`)

#### 2.53 Retry, recovery, and AWS IAM summary

- **Retry & recovery:** Transient errors (`ThrottlingException`, `LimitExceededException`, 5xx, network errors, `TranscriptionTimeoutError`, `StorageUnavailableError`) re-queue the job up to `WORKER_MAX_ATTEMPTS` while preserving `transcription_job_name` in SQLite; the next worker attempt reuses `manifest.json` and calls `GetTranscriptionJob` to recover the in-flight or completed Transcribe job with zero duplicate submissions. Permanent errors (`AccessDeniedException`, invalid credentials, missing audio, malformed provider JSON, invalid audio format failure) fail immediately on attempt 1 without logging secrets, signed URLs, or raw AWS error messages.
- **IAM permissions documented in `docs/AWS_SETUP.md`:** `transcribe:StartTranscriptionJob` and `transcribe:GetTranscriptionJob`, paired with existing `videos/*` private S3 permissions in the same region. No AWS resources were provisioned and no paid Transcribe jobs were executed.

#### 2.54 Test commands, actual results, and skipped tests

| Command (from `backend/`) | Result |
|---|---|
| `python -m pytest -q tests/test_transcription.py -rs` | **12 passed, 0 skipped, 1 warning in 2.86s** |
| `python -m pytest -q -rs` | **104 passed, 0 skipped, 1 warning in 14.23s** (all API, storage, Moto S3, real Windows FFmpeg 9.1, worker, and transcription tests) |

- **Skipped tests:** None (`0 skipped`).
- **Verification caveat:** Amazon Transcribe interactions were verified using deterministic mocked boto3 Transcribe clients and Moto S3 — **not** against a live AWS account.

#### 2.55 Known limitations and next recommended task

- **Known limitations:**
  - Live Amazon Transcribe behavior (real `hi-IN` accuracy on Hindi-English code-switching, kitchen noise, and regional accents; real IAM/KMS edge cases) is untested against a real AWS account.
  - In `PIPELINE_MODE=standard`, jobs intentionally remain in `status="processing"`, `stage="visual_analysis"`, `progress=75`, `recipe_id=null` after transcription until Task 08 (visual analysis) and downstream alignment/recipe generation are implemented.
- **Next recommended task (Task 08):** Implement Amazon Bedrock multimodal visual analysis in the worker (consuming extracted timestamped frames from `videos/{video_id}/manifest.json`, with a deterministic offline mock visual analyzer and strict adherence to `D-023`).


---

### TASK 07 DOC FIX — Reconcile Transcribe language strategy in `docs/DECISIONS.md` (2026-12-17)

- **Summary:** Documentation-only reconciliation to eliminate the contradiction between `D-007` (which still had status `Proposed` recommending automatic language identification over `hi-IN`/`en-IN`) and accepted `D-025` (fixed `hi-IN` implemented in Task 07).
- **Changes made:**
  - `docs/DECISIONS.md`: Marked `D-007` as `Superseded (by D-025 in Task 07)`, documented that fixed `hi-IN` (`TRANSCRIBE_LANGUAGE_CODE=hi-IN`) is the implemented strategy, and preserved automatic language identification (`hi-IN`/`en-IN`) strictly as a possible future experiment rather than an implemented feature. Cross-referenced `supersedes D-007` in `D-025`.
  - `docs/DEVELOPMENT_REPORT.md`: Appended this correction entry while preserving all historical entries.
- **Verification:** Scanned `docs/*.md` and `backend/README.md` for language-strategy references and confirmed no remaining contradictory statements across the decision log or backend documentation. No application code, configuration, database schemas, or API contracts were modified.


---

### TASK 08 — Amazon Bedrock multimodal cooking visual analysis (2026-12-17)

#### 2.56 Summary of implementation

Implemented the multimodal visual-analysis stage (`backend/app/schemas/visual_analysis.py`, `backend/app/services/visual_analysis.py`, `backend/app/services/visual_analysis_factory.py`) and integrated it into the existing independent worker (`PIPELINE_MODE=standard`: `media extraction -> transcription -> visual analysis -> aligning`) while preserving `D-023`, `PIPELINE_MODE=mock`, `PIPELINE_MODE=media`, all `/api/v1` contracts, and offline local execution without AWS credentials. `D-008` remains `Proposed` (no production Bedrock model was assumed or hardcoded).

#### 2.57 Files created, modified, and deleted

- **Created:**
  - `backend/app/schemas/visual_analysis.py` (`VisualEvidenceFrame`, `VisualObservation`, `VisualAnalysisDocument`, `validate_observations_against_manifest`)
  - `backend/app/services/visual_analysis.py` (`VisualAnalysisService`, `MockVisualAnalysisService`, `AWSBedrockVisualAnalysisService`, `store_and_verify_visual_analysis`, `load_visual_analysis`, `translate_bedrock_error`, structured `VisualAnalysisError` hierarchy)
  - `backend/app/services/visual_analysis_factory.py` (`build_visual_analysis_service`)
  - `backend/tests/test_visual_analysis.py` (7 comprehensive tests across schema, mock provider, mocked Bedrock Converse, local/Moto S3 storage, and worker `D-023` lifecycle)
- **Modified:**
  - `backend/app/services/storage_keys.py` (added `visual_analysis_key` and whitelisted `videos/{video_id}/visual_analysis.json`)
  - `backend/app/schemas/__init__.py` & `backend/app/services/__init__.py` (exported visual-analysis schemas, services, errors, and factory)
  - `backend/app/config.py` & `backend/.env.example` (added `VISUAL_ANALYSIS_PROVIDER`, `BEDROCK_MAX_FRAMES_PER_REQUEST`, `BEDROCK_MAX_IMAGE_BYTES`, `BEDROCK_MAX_RETRIES`, `BEDROCK_TIMEOUT_SECONDS`; kept `BEDROCK_MODEL_ID=""`)
  - `backend/app/worker/pipeline.py` & `backend/app/worker/runner.py` (added `_run_visual_analysis_stage`, artifact reuse on restart, and `stage="aligning"` handoff per `D-023`)
  - `backend/tests/test_transcription.py` (updated the 3 `PIPELINE_MODE=standard` final-stage assertions from `visual_analysis`/`75` to `aligning`/`85` while keeping `status="processing"` and `recipe_id=null`)
  - `backend/README.md`, `docs/AWS_SETUP.md`, `docs/DECISIONS.md` (kept `D-008` Proposed; added `D-026`), `docs/DEVELOPMENT_REPORT.md`
- **Deleted:** None.

#### 2.58 Architecture, processing flow, and Pydantic schema details

- **Worker flow (`PIPELINE_MODE=standard`):** Claim job → load/extract `manifest.json` (`extracting_frames`, `10..50`) → load/generate `transcript.json` (`transcribing`, `55..65`) → load or run `VisualAnalysisService.analyze(manifest, storage)` (`visual_analysis`, `70..80`) → persist & verify `videos/{video_id}/visual_analysis.json` → advance job to `stage="aligning"`, `progress=85`, `status="processing"`, `recipe_id=null` (`D-023`).
- **Schema (`VisualAnalysisDocument`):** `schema_version`, `analysis_version`, `video_id`, `provider` (`mock` | `aws_bedrock` | `none`), `model_id`, `created_at`, `observations` (`observation_id`, `start_time`, `end_time`, `action`, `description`, `visible_ingredients`, `visible_utensils`, `visual_confidence` nullable `0..1`, `evidence_frames` of `{timestamp, frame_key}`), and `warnings`. `validate_observations_against_manifest()` rejects unknown `frame_key`s and anchors all timestamps strictly to the original manifest frame timestamps.

#### 2.59 Provider behavior, artifact persistence, and configuration

- **`MockVisualAnalysisService` (`VISUAL_ANALYSIS_PROVIDER=mock`, default):** Completely offline; validates every manifest frame exists via `VideoStorage`, emits deterministic Hinglish cooking observations (`chopping`, `adding_ingredients`, `stirring`, `frying`, `cooking`) anchored to exact manifest timestamps with `visual_confidence=null` and explicit mock notice warnings, handles empty frames explicitly, and supports `simulate_failure`.
- **`AWSBedrockVisualAnalysisService` (`VISUAL_ANALYSIS_PROVIDER=aws_bedrock`):** Uses lazy `boto3` `bedrock-runtime` `Converse` API (`boto3 1.45.2`) with JPEG image content blocks, sequential batching (`BEDROCK_MAX_FRAMES_PER_REQUEST=8`), `temperature=0.0`, `maxTokens=2048`, `stopReason == "max_tokens"` truncation detection, and strict JSON/manifest validation.
- **Artifact persistence:** Stored at `videos/{video_id}/visual_analysis.json` via `VideoStorage.put_file` (works on both `LocalVideoStorage` and `S3VideoStorage`), readback-verified, temp-file cleaned, and reused on worker restarts without SQLite schema changes.
- **Configuration variables:** `VISUAL_ANALYSIS_PROVIDER` (`mock`), `BEDROCK_MODEL_ID` (`""`), `BEDROCK_MAX_FRAMES_PER_REQUEST` (`8`), `BEDROCK_MAX_IMAGE_BYTES` (`3500000`), `BEDROCK_MAX_RETRIES` (`3`), `BEDROCK_TIMEOUT_SECONDS` (`60`).

#### 2.60 Retry, recovery, security, cost controls, and dependencies

- **Retry & recovery:** Throttling, timeouts, 5xx, and transient storage outages map to retryable errors (`WORKER_MAX_ATTEMPTS`); missing model ID, `AccessDeniedException`, invalid credentials, missing frames, `max_tokens` truncation, and malformed JSON/unknown frame references fail permanently on attempt 1. Restarted workers reuse existing `manifest.json`, `transcript.json`, and `visual_analysis.json`.
- **Security & cost controls:** Never logs image bytes, credentials, signed URLs, or raw AWS error messages; bounded frames per request (`8`), per-image byte cap (`3.5 MB`), sequential batching (no unbounded fan-out), and `D-008` unapproved-model guard.
- **Dependency changes:** None (verified existing `boto3 1.45.2` includes `bedrock-runtime` `Converse`).

#### 2.61 Commands executed and actual test results

| Command | Result |
|---|---|
| `.\backend\.venv\Scripts\python.exe -c "... has_converse ..."` | Confirmed `boto3: 1.45.2 has_converse: True` |
| `python -m pytest -q tests/test_visual_analysis.py -rs` (from `backend/`) | **7 passed, 0 skipped, 1 warning in 1.57s** |
| `python -m pytest -q -rs` (from `backend/`) | **111 passed, 0 skipped, 1 warning in 16.07s** (non-blocking upstream Starlette `httpx` deprecation warning in `fastapi.testclient`) |

#### 2.62 Known limitations, AWS prerequisites, and next recommended task

- **Known limitations:** Verified exclusively against `MockVisualAnalysisService`, mocked Bedrock Runtime clients, and Moto S3 — **zero live AWS Bedrock calls were executed** and **zero AWS resources were created**.
- **Outstanding AWS prerequisites:** Owner must approve a vision-capable Bedrock model and region (`D-008`), enable model access in the AWS account, grant `bedrock:InvokeModel` IAM permission, and set `BEDROCK_MODEL_ID`.
- **Next recommended task (Task 09):** Implement deterministic speech-to-visual alignment (combining `videos/{video_id}/transcript.json` and `videos/{video_id}/visual_analysis.json` on the shared original-video timeline into an alignment artifact, advancing `PIPELINE_MODE=standard` from `aligning` to `generating_recipe` while continuing to enforce `D-023`).


---

### TASK 08.1 — VISUAL ANALYSIS VERIFICATION AUDIT (2026-12-17)

#### 2.63 Files inspected

- `backend/app/schemas/visual_analysis.py`
- `backend/app/services/visual_analysis.py`
- `backend/app/services/visual_analysis_factory.py`
- `backend/app/services/storage_keys.py`
- `backend/app/worker/pipeline.py`
- `backend/app/worker/runner.py`
- `backend/app/config.py`
- `backend/tests/test_visual_analysis.py`
- `backend/tests/test_transcription.py`
- `docs/DECISIONS.md`
- `docs/DEVELOPMENT_REPORT.md`

#### 2.64 Test coverage matrix

| Area | Requirement | Audit Status |
|---|---|---|
| Schema integrity | Invalid timestamps rejected (`end_time < start_time`, negative, non-finite) | Already covered (`end_time < start_time`, negative evidence ts) + **newly tested** (negative `start_time`, `float("inf")`) |
| Schema integrity | Confidence outside `0..1` rejected | Already covered (`1.5`) + **newly tested** (`-0.1`) |
| Schema integrity | Missing confidence remains `null` | Already covered |
| Schema integrity | Unknown frame keys & empty `evidence_frames` rejected | Already covered (unknown `frame_key`) + **newly tested** (empty `evidence_frames`, unknown `frame_key` in Bedrock JSON) |
| Schema integrity | Evidence timestamps anchored to manifest timestamps | Already covered |
| Schema integrity | Empty frame manifests handled explicitly | Already covered (mock) + **newly tested** (`AWSBedrockVisualAnalysisService` with 0 Bedrock calls) |
| Mock provider | Works without AWS credentials | Already covered + **newly strengthened** (AWS env vars explicitly unset) |
| Mock provider | Deterministic output & simulated failure | Already covered |
| Mock provider | Evidence references correspond to actual manifest frames | **Newly tested** (explicit `frame_key` and `timestamp` match assertions) |
| Bedrock provider | Converse request uses expected JPEG image blocks | **Newly tested** (explicit `format == "jpeg"` and exact byte-payload assertions) |
| Bedrock provider | Model ID configurable (constructor & factory) | Already covered (constructor) + **newly tested** (factory `build_visual_analysis_service`) |
| Bedrock provider | Malformed JSON, truncation (`max_tokens`), throttling (retryable), access denied (permanent) | Already covered |
| Bedrock provider | Invalid model configuration (empty ID & runtime `ValidationException`) | Already covered (empty ID) + **newly tested** (runtime `ValidationException` -> permanent) |
| Bedrock provider | No live AWS requests during tests | Already covered + **newly verified** on factory/empty-manifest paths |
| Storage & recovery | Local & Moto S3 artifact persistence | Already covered |
| Storage & recovery | Readback verification & cleanup on failure | **Newly tested** (`store_and_verify_visual_analysis` readback returning `None` deletes unverified object) |
| Storage & recovery | Corrupted artifact handling (invalid JSON schema & invalid UTF-8 bytes) | Already covered (bad JSON schema) + **newly tested** (non-UTF-8 binary corruption) |
| Storage & recovery | Existing valid artifact reused after restart; 0 duplicate Bedrock calls | Already covered (mock exploding stub) + **newly tested** (`AWSBedrockVisualAnalysisService` with `_FakeBedrockRuntimeClient`, `len(calls) == 1` across run + restart) |
| Worker & `D-023` | Advances to `aligning`, `status="processing"`, `recipe_id=null`, retry classification, `mock`/`media` unchanged | Already covered (verified across `test_visual_analysis.py`, `test_transcription.py`, `test_worker.py`, `test_ffmpeg_media.py`) |

#### 2.65 Defects found and exact fixes

1. **Non-finite floats accepted by schema bounds (`backend/app/schemas/visual_analysis.py`):**
   - `ConfidenceScore` and `TimestampSeconds` used `Field(ge=0.0, ...)` without `allow_inf_nan=False`, allowing `float("inf")` to pass `ge=0.0`.
   - **Fix:** Added `allow_inf_nan=False` to both `ConfidenceScore` and `TimestampSeconds`.
2. **Corrupted non-UTF-8 artifact raised uncaught `UnicodeDecodeError` (`backend/app/services/visual_analysis.py`):**
   - `load_visual_analysis()` only caught `ValidationError`, leaving `UnicodeDecodeError` from binary-corrupted files uncaught (which `WorkerPipeline` would misclassify as a retryable `TRANSIENT_PROCESSING_ERROR`).
   - **Fix:** Moved `local_path.read_text(encoding="utf-8")` inside the `try` block and caught `(ValidationError, UnicodeDecodeError)` to raise permanent `VisualAnalysisMalformedOutputError`.

No architectural decisions changed; `docs/DECISIONS.md` was left unchanged (`D-008` remains `Proposed`).

#### 2.66 Exact files modified

- `backend/app/schemas/visual_analysis.py`
- `backend/app/services/visual_analysis.py`
- `backend/tests/test_visual_analysis.py`
- `docs/DEVELOPMENT_REPORT.md`

#### 2.67 Actual test results

| Command (from `backend/`) | Result |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_visual_analysis.py -rs` | **10 passed, 0 skipped, 1 warning in 1.89s** |
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_contracts.py -rs` | **3 passed, 0 skipped, 1 warning in 0.09s** |
| `.\.venv\Scripts\python.exe -m pytest -q -rs` | **114 passed, 0 skipped, 1 warning in 21.85s** |

- **Warnings:** Only the single pre-existing upstream `StarletteDeprecationWarning` (`httpx` vs `httpx2` in `fastapi.testclient`).
- **Live AWS calls / resources:** None.

#### 2.68 Remaining limitations

- Live Amazon Bedrock Converse execution (real model selection under `D-008`, real IAM `bedrock:InvokeModel` enforcement, real region/model access enablement, and real multimodal response quality on Indian cooking frames) remains unverified until owner approval of `D-008`.


---

### TASK 09 — SPEECH-TO-VISUAL ALIGNMENT (2026-12-17)

#### 2.69 Implementation summary

Implemented a deterministic, zero-LLM speech-to-visual alignment engine (`backend/app/schemas/alignment.py`, `backend/app/services/alignment.py`) that loads `videos/{video_id}/transcript.json` and `videos/{video_id}/visual_analysis.json` through `VideoStorage`, aligns spoken segments with visual cooking observations on the original video timeline, persists and readback-verifies `videos/{video_id}/alignment.json`, and advances `PIPELINE_MODE=standard` from `aligning` to `generating_recipe` while keeping `status="processing"` and `recipe_id=null` per `D-023`.

#### 2.70 Alignment algorithm and scoring rules

- **Timeline preservation:** Transcript segment timestamps (`start_time`, `end_time`), visual observation timestamps, and frame timestamps are never rewritten or shifted. Single-frame point observations (`start_time == end_time`) inside a segment are treated as `exact_overlap` (`temporal_score = 1.0`).
- **Temporal relation (`temporal_score` in `[0.0, 1.0]`):**
  - *Overlap (`seg_start <= obs_end and obs_start <= seg_end`):* `temporal_gap_seconds = 0.0`, `overlap_seconds = min(seg_end, obs_end) - max(seg_start, obs_start)`. For positive-duration intervals, `temporal_score = 0.5 * IoU + 0.5 * containment`; classified as `exact_overlap` when one interval contains the other or `IoU >= 0.8`, otherwise `partial_overlap`.
  - *Proximity (`0 < gap <= ALIGNMENT_PROXIMITY_WINDOW_SECONDS`, default `5.0s`):* `match_type = "temporal_proximity"`, `overlap_seconds = 0.0`, linear decay capped at `0.60 * (1 - gap / window)` so proximity never outranks strong overlap.
  - Beyond `ALIGNMENT_PROXIMITY_WINDOW_SECONDS`: excluded from candidates.
- **Semantic relevance (`semantic_score` in `[0.0, 1.0]`):** Deterministic lowercase tokenization + stopword filtering + Hinglish/Hindi-to-English cooking lexicon expansion (matching only; original transcript text is never translated or altered), scored as `|shared_tokens| / max(1, min(|speech_tokens|, |visual_tokens|))`.
- **Combined score & tie-breaking:** `combined_score = ALIGNMENT_TEMPORAL_WEIGHT * temporal_score + ALIGNMENT_SEMANTIC_WEIGHT * semantic_score` (default `0.70` temporal + `0.30` semantic). Candidates below `ALIGNMENT_MIN_SCORE` (`0.20`) are rejected. Deterministic ranking key: `(-combined_score, -temporal_score, -semantic_score, temporal_gap_seconds, obs.start_time, obs.observation_id)`. Top `ALIGNMENT_MAX_MATCHES_PER_SEGMENT` (`3`) matches are retained.
- **Confidence separation & uncertainty:**
  - `speech_confidence`: mean of non-null `TranscriptItem.confidence` for pronunciation items in the segment (`null` if unavailable).
  - `visual_confidence`: copied strictly from the primary matched `VisualObservation.visual_confidence` (`null` if unavailable or unmatched).
  - `alignment_confidence`: `primary.combined_score` when matched, strictly `null` when unmatched. Confidences are never copied across modalities.
  - Explicit `is_uncertain=True` with structured `uncertainty_reasons` (`LOW_ALIGNMENT_SCORE`, `PROXIMITY_ONLY_NO_OVERLAP`, `NO_SEMANTIC_OVERLAP`, `AMBIGUOUS_CANDIDATE_TIE`).
  - Unmatched transcript segments and unmatched visual observations are preserved explicitly with reasons and warnings.

#### 2.71 New and modified files

- **Created:**
  - `backend/app/schemas/alignment.py` (`AlignmentEvidenceFrame`, `AlignedVisualMatch`, `AlignedSegmentEntry`, `UnmatchedTranscriptSegment`, `UnmatchedVisualObservation`, `AlignmentMetadata`, `AlignmentDocument`, `validate_alignment_against_sources`)
  - `backend/app/services/alignment.py` (`AlignmentConfig`, `SpeechVisualAlignmentService`, `DeterministicAlignmentService`, `load_alignment`, `store_and_verify_alignment`, structured `AlignmentError` hierarchy)
  - `backend/tests/test_alignment.py` (7 comprehensive tests covering schema, algorithm, local & Moto S3 storage, and worker `D-023` lifecycle)
- **Modified:**
  - `backend/app/services/storage_keys.py` (added `alignment_key` and whitelisted `videos/{video_id}/alignment.json`)
  - `backend/app/config.py` & `backend/.env.example` (added `ALIGNMENT_PROXIMITY_WINDOW_SECONDS`, `ALIGNMENT_TEMPORAL_WEIGHT`, `ALIGNMENT_SEMANTIC_WEIGHT`, `ALIGNMENT_MIN_SCORE`, `ALIGNMENT_UNCERTAINTY_THRESHOLD`, `ALIGNMENT_MAX_MATCHES_PER_SEGMENT`)
  - `backend/app/schemas/__init__.py` & `backend/app/services/__init__.py` (exported alignment schemas, service, errors, and persistence helpers)
  - `backend/app/worker/pipeline.py` & `backend/app/worker/runner.py` (added `_run_alignment_stage`, artifact reuse on restart, and `stage="generating_recipe"` handoff per `D-023`)
  - `backend/tests/test_transcription.py` & `backend/tests/test_visual_analysis.py` (updated `PIPELINE_MODE=standard` final-stage assertions from `aligning`/`85` to `generating_recipe`/`92` while keeping `status="processing"` and `recipe_id=null`)
  - `backend/README.md`, `docs/DEVELOPMENT_REPORT.md`
- **Deleted:** None. **New dependencies:** None. **`docs/DECISIONS.md`:** Unchanged (follows existing `VideoStorage` artifact pattern and `D-023`).

#### 2.72 Schema and storage design

- Stored through `VideoStorage` at `videos/{video_id}/alignment.json` (works on both `LocalVideoStorage` and `S3VideoStorage` with zero SQLite schema changes).
- References `transcript_key`, `visual_analysis_key`, `segment_index`, `observation_id`, and `frame_key` rather than duplicating full source artifacts.
- `validate_alignment_against_sources()` verifies every segment, observation, and evidence-frame reference and timestamp against the source artifacts.
- `store_and_verify_alignment()` performs atomic temp-file staging, readback validation, and best-effort cleanup if verification fails; `load_alignment()` maps both `ValidationError` and `UnicodeDecodeError` to permanent `AlignmentMalformedOutputError`.

#### 2.73 Pipeline integration and D-023 confirmation

- `PIPELINE_MODE=standard` now executes: `media extraction -> transcription -> visual_analysis -> aligning -> generating_recipe`.
- On alignment completion, the worker advances the job to `stage="generating_recipe"`, `progress=92`, `status="processing"`, `recipe_id=null` and releases the lease.
- **D-023 confirmed:** Alignment never marks a job `completed`, and recipe generation is **not** implemented in Task 09. `PIPELINE_MODE=mock`, `PIPELINE_MODE=media`, and all `/api/v1` API contracts remain untouched.
- Restarted workers load and source-validate an existing `alignment.json` and reuse it with zero duplicate alignment computation.

#### 2.74 Test cases added

- `test_alignment_schema_validation_and_source_reference_checks` (valid doc, invalid/non-finite timestamps, invalid confidence, empty-match confidence guard, invalid segment/observation/frame references)
- `test_alignment_handles_empty_transcript_and_empty_visual_observations`
- `test_alignment_exact_partial_proximity_unmatched_and_confidence_separation` (exact overlap, partial overlap, proximity without overlap, unmatched segment & observation, strict separation of speech/visual/alignment confidence, missing confidence stays `null`)
- `test_alignment_multiple_candidates_deterministic_tie_breaking_and_point_granularity` (multi-candidate ranking, input-order-independent deterministic tie-breaking, point vs range timestamp granularity, original timeline preservation)
- `test_alignment_storage_local_moto_s3_corruption_and_readback_failure` (local & Moto S3 persistence/readback, broken JSON, invalid schema, readback verification failure cleanup)
- `test_worker_standard_pipeline_advances_to_generating_recipe_and_reuses_alignment_on_restart`
- `test_worker_alignment_retryable_and_permanent_failure_classification`

#### 2.75 Exact test commands and actual results

| Command (from `backend/`) | Result |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_alignment.py -rs` | **7 passed, 0 skipped, 1 warning in 1.51s** |
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_alignment.py tests/test_visual_analysis.py tests/test_transcription.py -rs` | **29 passed, 0 skipped, 1 warning in 6.02s** |
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_contracts.py -rs` | **3 passed, 0 skipped, 1 warning in 0.09s** |
| `.\.venv\Scripts\python.exe -m pytest -q -rs` | **121 passed, 0 skipped, 1 warning in 18.19s** |

- **Warnings:** Only the single pre-existing upstream `StarletteDeprecationWarning` (`httpx` / `fastapi.testclient`).
- **Skipped tests:** `0 skipped`.
- **Live AWS services used:** **NO** (zero live AWS calls, zero AWS resources provisioned).
- **Unresolved limitations:** Lexicon-based semantic matching is intentionally lightweight and deterministic; regional Hinglish synonyms outside the static lexicon rely on temporal overlap/proximity until downstream recipe synthesis (Task 10) interprets full aligned context.


---

### TASK 09.1 — ALIGNMENT SEMANTICS AND WORKER HANDOFF AUDIT (2026-12-17)

#### 2.76 Audit scope and files inspected

Inspected `backend/app/schemas/alignment.py`, `backend/app/services/alignment.py`, `backend/app/worker/pipeline.py`, `backend/app/worker/runner.py`, `backend/app/repositories/job_repository.py`, `backend/tests/test_alignment.py`, `docs/DEVELOPMENT_REPORT.md`, and `docs/DECISIONS.md`.

#### 2.77 Defects found and exact corrections

1. **Heuristic alignment score mislabeled as calibrated `alignment_confidence` (`backend/app/schemas/alignment.py`, `backend/app/services/alignment.py`):**
   - **Defect:** `DeterministicAlignmentService.align()` assigned the deterministic weighted heuristic `primary.combined_score` (`0.70 * temporal_score + 0.30 * semantic_score`) directly to `AlignedSegmentEntry.alignment_confidence`, conflating an uncalibrated ranking heuristic with a calibrated probability.
   - **Fix:** Added explicit `HeuristicScore` type alias and `AlignedSegmentEntry.alignment_score` (`primary.combined_score` when matched, `null` when unmatched), and set `alignment_confidence = null`. `speech_confidence`, `visual_confidence`, `uncertainty_reasons`, `is_uncertain`, and deterministic ranking remain completely unchanged. Public API contracts (`/api/v1/*`, `contracts/recipe.schema.json`) were unaffected.
2. **Incomplete heartbeat clearance on stage handoff (`backend/app/repositories/job_repository.py`):**
   - **Defect:** `JobRepository.advance_stage_and_release_lease()` set `worker_id = NULL` but wrote `heartbeat_at = now` instead of `heartbeat_at = NULL`.
   - **Fix:** Updated `advance_stage_and_release_lease()` to set both `worker_id = NULL` and `heartbeat_at = NULL`.
3. **Abandoned-job recovery falsely swept cleanly handed-off (`worker_id IS NULL`) `processing` jobs (`backend/app/repositories/job_repository.py`):**
   - **Defect:** `JobRepository.recover_abandoned_jobs()` queried `WHERE status = 'processing' AND COALESCE(heartbeat_at, started_at, updated_at) < ?` without checking `worker_id IS NOT NULL`. Once `stale_timeout_seconds` elapsed after a clean handoff to `stage='generating_recipe'`, `recover_abandoned_jobs()` would treat the unleased parked job as a crashed worker, reset it to `queued`, burn through `WORKER_MAX_ATTEMPTS`, and falsely fail it with `ABANDONED_MAX_ATTEMPTS`.
   - **Fix:** Restricted `recover_abandoned_jobs()` with `AND worker_id IS NOT NULL` so only genuinely leased jobs from crashed workers are recovered as abandoned, while cleanly handed-off (`worker_id IS NULL`) jobs remain safely parked without burning retry attempts.
4. **Resuming unleased handed-off `processing` jobs across worker restarts/upgrades (`backend/app/repositories/job_repository.py`, `backend/app/worker/pipeline.py`, `backend/app/worker/runner.py`):**
   - **Defect:** `JobRepository.claim_next_queued_job()` previously only claimed `status = 'queued'`, providing no path for a subsequent/upgraded worker to resume a cleanly handed-off (`status = 'processing' AND worker_id IS NULL`) job at an executable stage without manual intervention.
   - **Fix:** Added backward-compatible `resumable_stages: Collection[JobStage] = ()` to `claim_next_queued_job()` and `WorkerPipeline.resumable_stages` (`uploading`, `extracting_frames`, `transcribing`, `visual_analysis`, `aligning` in Task 09 `standard` mode; intentionally excluding `generating_recipe` until Task 10 implements recipe generation). Current Task 09 workers exit cleanly after advancing to `generating_recipe` without spinning, while unleased handed-off jobs at any implemented stage (and `generating_recipe` once added in Task 10) are atomically claimed without burning extra retry attempts. Crashed workers (`worker_id IS NOT NULL`) continue to recover after `stale_timeout_seconds` and reuse persisted artifacts (`manifest.json`, `transcript.json`, `visual_analysis.json`, `alignment.json`).

#### 2.78 Exact files modified

- `backend/app/schemas/alignment.py`
- `backend/app/services/alignment.py`
- `backend/app/repositories/job_repository.py`
- `backend/app/worker/pipeline.py`
- `backend/app/worker/runner.py`
- `backend/tests/test_alignment.py`
- `docs/DEVELOPMENT_REPORT.md`
- (`docs/DECISIONS.md` unchanged — corrections enforce existing `D-003`, `D-015`, and `D-023` invariants.)

#### 2.79 Actual test results

| Command (from `backend/`) | Result |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_alignment.py -rs` | **8 passed, 0 skipped, 1 warning in 2.05s** |
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_worker.py tests/test_contracts.py -rs` | **13 passed, 0 skipped, 1 warning in 2.80s** |
| `.\.venv\Scripts\python.exe -m pytest -q -rs` | **122 passed, 0 skipped, 1 warning in 17.88s** |

- **Warnings:** Only the single pre-existing upstream `StarletteDeprecationWarning` (`httpx` / `fastapi.testclient`).
- **Live AWS calls:** None.
- **D-023 confirmation:** Jobs in `PIPELINE_MODE=standard` remain `status="processing"`, `stage="generating_recipe"`, `progress=92`, `recipe_id=null` after alignment and never complete prematurely without a validated `recipe_id`.

#### 2.80 Remaining limitations

- Until Task 10 implements recipe generation & validation and adds `JobStage.GENERATING_RECIPE` to `WorkerPipeline.resumable_stages`, `PIPELINE_MODE=standard` jobs intentionally remain parked at `status="processing"`, `stage="generating_recipe"`, `progress=92`, `recipe_id=null` (`worker_id=null`, `heartbeat_at=null`).


---

### TASK 10 — EVIDENCE-GROUNDED RECIPE GENERATION AND VALIDATION (2026-12-17)

#### 2.81 Implementation summary

Implemented the final evidence-grounded recipe generation and strict validation stage (`backend/app/schemas/recipe_generation.py`, `backend/app/services/recipe_generation.py`, `backend/app/services/recipe_generation_factory.py`) and integrated it into `RecipeRepository`, `WorkerPipeline`, and `WorkerRunner` (`PIPELINE_MODE=standard`). The worker now loads `transcript.json`, `visual_analysis.json`, and `alignment.json` from `VideoStorage`, synthesizes a structured recipe via `MockRecipeGenerationService` (default offline) or `BedrockRecipeGenerationService` (Amazon Bedrock Runtime `Converse`), strictly validates every reference/timestamp/quantity/confidence against source evidence without silent repair, persists the recipe idempotently in SQLite, verifies persistence by reading the recipe back, and **only then** marks the job `completed` with a valid non-null `recipe_id` (`D-023`). `D-008` remains `Proposed`; zero live AWS calls were made.

#### 2.82 Exact files created and modified

- **Created:**
  - `backend/app/schemas/recipe_generation.py` (`GeneratedIngredientDraft`, `GeneratedStepDraft`, `GeneratedRecipeDraft`, `detect_evidence_contradictions`, `is_uncertain_visual_text`, `validate_and_build_recipe_response`)
  - `backend/app/services/recipe_generation.py` (`RecipeGenerationService`, `MockRecipeGenerationService`, `BedrockRecipeGenerationService`, `build_evidence_prompt_payload`, `translate_recipe_bedrock_error`, structured `RecipeGenerationError` hierarchy)
  - `backend/app/services/recipe_generation_factory.py` (`build_recipe_generation_service`)
  - `backend/tests/test_recipe_generation.py` (7 comprehensive tests covering mock synthesis, strict validator rejections, Bedrock Converse + JSON Schema fallback + error classification, prompt payload cap, readback verification failure guard, silent/empty/missing-visual/contradiction cases, and end-to-end local & Moto S3 worker completion)
- **Modified:**
  - `backend/app/config.py` & `backend/.env.example` (added `RECIPE_GENERATION_PROVIDER`, `BEDROCK_RECIPE_MODEL_ID`, `BEDROCK_RECIPE_USE_JSON_SCHEMA`, `BEDROCK_RECIPE_MAX_OUTPUT_TOKENS`, `BEDROCK_RECIPE_MAX_INPUT_CHARS`)
  - `backend/app/repositories/recipe_repository.py` (added `get_record_by_video_id`, `save_recipe`, and `complete_job_with_verified_recipe` while preserving `save_and_complete_job`)
  - `backend/app/worker/pipeline.py` & `backend/app/worker/runner.py` (added `_run_recipe_generation_and_persist_stage`, top-of-pipeline idempotent recipe reuse, `JobStage.GENERATING_RECIPE` & `JobStage.VALIDATING` in `resumable_stages`, readback verification before completion)
  - `backend/app/schemas/__init__.py` & `backend/app/services/__init__.py` (exported new recipe-generation schemas, services, errors, and factory)
  - `backend/tests/test_transcription.py`, `backend/tests/test_visual_analysis.py`, `backend/tests/test_alignment.py` (updated `PIPELINE_MODE=standard` end-to-end assertions for Task 10 completion while preserving intermediate stage-handoff and artifact-reuse coverage)
  - `backend/README.md`, `docs/AWS_SETUP.md`, `docs/DEVELOPMENT_REPORT.md`
- **Deleted:** None. **Public API contracts (`backend/app/schemas/recipe.py`, `contracts/*`):** Unchanged. **`docs/DECISIONS.md`:** Unchanged (`D-008` remains `Proposed`).

#### 2.83 Provider architecture and configuration variables

- **Providers (`RECIPE_GENERATION_PROVIDER=mock|aws_bedrock`, default `mock`):**
  - `MockRecipeGenerationService`: Offline, deterministic evidence-grounded synthesizer consuming actual `(transcript, visual_analysis, alignment)` inputs and validating through `validate_and_build_recipe_response`.
  - `BedrockRecipeGenerationService`: Lazy `boto3` `bedrock-runtime` `Converse` client (`temperature=0.0`, bounded retries/timeouts/input chars/output tokens). Supports optional Converse JSON Schema `outputConfig.textFormat` (`BEDROCK_RECIPE_USE_JSON_SCHEMA=true`) with automatic single-step fallback to controlled JSON mode if the selected model or client rejects `outputConfig`.
- **Configuration variables:**
  - `RECIPE_GENERATION_PROVIDER` (`mock` | `aws_bedrock`, default `mock`)
  - `BEDROCK_RECIPE_MODEL_ID` (default `""`; falls back to `BEDROCK_MODEL_ID`, raises `ValueError` if both empty in `aws_bedrock` mode)
  - `BEDROCK_RECIPE_USE_JSON_SCHEMA` (default `false`)
  - `BEDROCK_RECIPE_MAX_OUTPUT_TOKENS` (default `4096`, range `256..8192`)
  - `BEDROCK_RECIPE_MAX_INPUT_CHARS` (default `48000`, range `2000..200000`)

#### 2.84 Validation rules and worker integration (`D-023` verification)

- **Strict validation (`validate_and_build_recipe_response`, zero silent repair):**
  - Rejects unknown `segment_index`, `observation_id`, or `evidence_frame_key` (and frames not owned by the step's referenced observations).
  - Rejects step timestamps that drift from the exact bounding `[min_start, max_end]` of referenced source evidence, non-sequential step numbers, or non-chronological steps.
  - Preserves verbatim `original_speech` for speech-backed steps and requires `original_speech=null`, `speech_confidence=null` for silent/visual-only steps (and `visual_cue=null`, `visual_confidence=null`, `evidence_frames=[]` when visual observations are absent).
  - Enforces `alignment_confidence=null` (`alignment_score` is heuristic, not calibrated confidence) and rejects fabricated `speech_confidence`, `visual_confidence`, or `ingredient.confidence`.
  - Enforces `quantity=null` for `"andaaz se"`, `"thoda"`, `"swaad anusaar"` / unquantified statuses and visual-only ingredients.
  - Rejects promoting uncertain-only visual labels (e.g., `"likely ..."`, `"?"`) to confirmed ingredients without spoken confirmation, and requires explicit `warnings` whenever contradictions (`detect_evidence_contradictions`), missing modalities, unquantified ingredients, or alignment uncertainty exist.
  - Rejects generating a recipe when both transcript segments and visual observations are empty (`RecipeInsufficientEvidenceError`).
- **Worker integration & `D-023`:**
  - Added `JobStage.GENERATING_RECIPE` and `JobStage.VALIDATING` to `WorkerPipeline.resumable_stages` so jobs parked at `generating_recipe` resume atomically.
  - Worker restarts reuse `manifest.json`, `transcript.json`, `visual_analysis.json`, `alignment.json`, and any already-persisted SQLite recipe row with zero duplicate paid model calls.
  - `save_recipe()` persists idempotently first, `get_by_id()` verifies SQLite readback + Pydantic validation, and **only then** `complete_job_with_verified_recipe()` sets `status="completed", stage="completed", progress=100, recipe_id=<non-null>`. Any generation, validation, or readback failure marks/retries the job without ever marking it `completed`.

#### 2.85 Tests executed, command outputs, and AWS verification

| Command (from `backend/`) | Result |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_recipe_generation.py -rs` | **7 passed, 0 skipped, 1 warning in 2.45s** |
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_transcription.py tests/test_visual_analysis.py tests/test_alignment.py tests/test_contracts.py -rs` | **33 passed, 0 skipped, 1 warning in 6.80s** |
| `.\.venv\Scripts\python.exe -m pytest -q -rs` | **129 passed, 0 skipped, 1 warning in 20.52s** |

- **Warnings:** Only the single pre-existing upstream `StarletteDeprecationWarning` (`httpx` / `fastapi.testclient`).
- **Live AWS calls made:** **0** (all Bedrock and S3 interactions verified via deterministic mocks and Moto; zero AWS resources created).
- **Known limitations:** Live Amazon Transcribe and Amazon Bedrock Converse inference remain unexecuted pending owner approval of `D-008` (model ID, region, model access enablement, and IAM policy attachment as documented in `docs/AWS_SETUP.md` §14).


---

### REPOSITORY RESTRUCTURING — CONSOLIDATE BACKEND INTO DEDICATED `backend/` FOLDER (2026-12-18)

#### 2.86 Original vs. new project structure

- **Original structure (prior to reorganization):** `backend/` already housed `app/`, `tests/`, `.venv/`, `.env.example`, `.env`, `requirements.txt`, and `backend/README.md`, while several backend-specific configuration/launcher files and caches (`pyproject.toml`, `scripts/start.ps1`, `scripts/stop.ps1`, `run.bat`, `run-standard.bat`, `stop.bat`, `.run/`, `.pytest_cache/`) sat at the repository root and no project-level root `README.md` existed.
- **New structure (ready for sibling `frontend/` integration):**
  - Root (`d:\PROJECTS\Andaaz Se\`): `.git/`, `.gitignore`, `README.md`, `backend/`, `contracts/`, `docs/` (cleanly ready for `frontend/`).
  - `backend/`: `app/`, `tests/`, `scripts/` (`start.ps1`, `stop.ps1`), `.venv/` (preserved in place without recreation), `.env.example`, `.env` (git-ignored), `pyproject.toml`, `requirements.txt`, `README.md`, `run.bat`, `run-standard.bat`, `stop.bat`.

#### 2.87 Files moved, created, and intentionally kept at root

- **Moved into `backend/`:**
  - `pyproject.toml` → `backend/pyproject.toml`
  - `scripts/start.ps1` → `backend/scripts/start.ps1`
  - `scripts/stop.ps1` → `backend/scripts/stop.ps1`
  - `run.bat` → `backend/run.bat`
  - `run-standard.bat` → `backend/run-standard.bat`
  - `stop.bat` → `backend/stop.bat`
  - Removed root runtime/cache directories `.run/` and `.pytest_cache/` (now scoped strictly inside `backend/` and git-ignored).
- **Created at root:**
  - `README.md` (project-level overview, directory layout for `frontend/` + `backend/`, quickstart, and links to shared `contracts/` and `docs/`).
- **Intentionally kept at root:**
  - `.git/` and `.gitignore` (covers `.env`, `.venv/`, `*.db*`, `media/`, `.pytest_cache/`, `.run/` across all subdirectories)
  - `contracts/` (`openapi.yaml`, `recipe.schema.json`, `examples/*.json` — shared API contract between `frontend/` and `backend/`)
  - `docs/` (`AWS_SETUP.md`, `DECISIONS.md`, `DEVELOPMENT_REPORT.md` — shared project-wide documentation)

#### 2.88 Path and configuration updates

- `backend/pyproject.toml`: updated `readme = "README.md"` (was `"backend/README.md"`) and `[tool.pytest.ini_options]` to `pythonpath = ["."]`, `testpaths = ["tests"]`.
- `backend/scripts/start.ps1` & `backend/scripts/stop.ps1`: updated `$BackendDir` resolution to `(Resolve-Path (Join-Path $PSScriptRoot "..")).Path` and `$RunDir` to `Join-Path $BackendDir ".run"`.
- `backend/README.md`: updated one-click launcher, contract export (`.\.venv\Scripts\python.exe -m app.contracts`), and pytest (`.\.venv\Scripts\python.exe -m pytest -q -rs`) commands to run directly from `backend/`.
- Verified `backend/app/contracts.py` (`REPO_ROOT = Path(__file__).resolve().parents[2]` → root `contracts/`) and `backend/tests/test_worker.py` (`BACKEND_DIR = Path(__file__).resolve().parents[1]` → `backend/`) required zero changes and remain 100% accurate. No application logic, API routes, schemas, SQLite structures, or AWS provider behaviors were altered.

#### 2.89 Commands executed, test results, and remaining issues

| Command (from `backend/`) | Result |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q -rs` | **129 passed, 0 skipped, 1 warning in 30.78s** |
| `.\.venv\Scripts\python.exe -c "... get_settings(); app; FFmpegMediaService ..."` | Verified settings (`sqlite:///./andaaz_se.db`), FastAPI app import, and WinGet FFmpeg 9.1 / ffprobe binary resolution |
| `.\.venv\Scripts\python.exe -m app.worker.main --once` | Exited cleanly with code `0` |
| `.\run.bat -Detached -NoBrowser` followed by `.\stop.bat` | Started FastAPI (`127.0.0.1:8000`) + worker, verified `GET /api/v1/health` returned `{"status": "ok"}`, and stopped both PIDs cleanly |

- **Remaining issues:** None. `frontend/` can now be added directly at the repository root without any file collisions or backend path conflicts.


---

### BACKEND ACCEPTANCE & INTEGRATION READINESS AUDIT (2026-12-18)

#### 2.90 Phase 1 — Read-only frontend inspection summary

Inspected `frontend/` (Next.js `16.5.3`, React `19.3.1`, TypeScript `^5`, Tailwind CSS `4.3.3`, Vitest `5.1.2`, npm; dev origin `http://localhost:3000`; env vars `NEXT_PUBLIC_API_BASE_URL`, `NEXT_PUBLIC_USE_MOCK_API`, `NEXT_PUBLIC_MOCK_SCENARIO`) without modifying any frontend files. Created `docs/FRONTEND_COMPATIBILITY_REPORT.md` documenting full endpoint/CORS parity and **5 concrete contract discrepancies** between `frontend/src/lib/api-client.ts` and the locked backend contracts (`quantity_status` enum values, `EvidenceFrame.image_url` nullability in local/mock mode, `JobStatusResponse.error` string vs `{code, message}` object on failed jobs, `RecipeStep.original_speech` nullability on silent videos, and `Recipe.language`/`summary` nullability).

#### 2.91 Phase 2 — 15-item backend acceptance audit matrix

| # | Acceptance Criterion | Classification | Evidence |
|---|---|---|---|
| 1 | API contract & OpenAPI export | **PASS** | `python -m app.contracts` + `tests/test_contracts.py` (3/3 passed) + live `/openapi.json` |
| 2 | Health endpoint (`GET /api/v1/health`) | **PASS** | `tests/test_health.py` + live HTTP `200 {"status": "ok"}` |
| 3 | Upload validation (size, type, extension, duration) | **PASS** | Synchronous size/extension/MIME validation in `VideoService` + async `MAX_VIDEO_SECONDS` FFmpeg probe in `FFmpegMediaService` |
| 4 | Fast process endpoint & job creation | **PASS** | Immediate `202 Accepted` `{job_id, video_id, status: "queued"}`, verified live + tests |
| 5 | Stable job status fields & allowed states/stages | **PASS** | All 4 statuses & 8 stages enforced in Pydantic + SQLite `CHECK` constraints *(failed `error` object mismatch vs frontend noted for integration)* |
| 6 | Consistent error response format | **PASS** | `{"error": {"code", "message"}}` across all error handlers; verified live on `415 INVALID_VIDEO_FORMAT` |
| 7 | CORS configuration | **PASS** | `http://localhost:3000` verified live on both `OPTIONS` preflight and `415` error responses |
| 8 | Private S3 storage & short-lived presigned URLs | **BLOCKED** (live AWS) / **PASS** (Moto) | SSE, key whitelist, streaming uploads, and 900s presigned URLs verified via Moto S3; live AWS S3 verification blocked pending AWS credentials/bucket |
| 9 | Recipe schema & evidence URLs | **PASS** | Matches `contracts/recipe.schema.json`; `video_url` & `image_url` dynamically signed in S3 mode and `null` in local mode |
| 10 | Mock mode completing upload-to-recipe retrieval | **PASS** | Verified end-to-end against live Uvicorn + independent background worker (`upload -> process -> poll -> completed -> GET recipe`) |
| 11 | Automated contract & API tests | **PASS** | 129/129 pytest tests passing (`0 skipped`) |
| 12 | Repeatability & idempotency | **PASS** | Partial unique index `uq_jobs_non_failed_video` verified live (duplicate `POST /process` returns same `job_id`), idempotent recipe persistence, artifact reuse |
| 13 | Safe logging & secret protection | **PASS** | No hardcoded secrets; `.env` git-ignored; AWS error translators log only error codes/HTTP status; sanitized FFmpeg stderr |
| 14 | Worker recovery & failure handling | **PASS** | Atomic `BEGIN IMMEDIATE` claiming, heartbeats, `worker_id IS NOT NULL` abandoned recovery, `resumable_stages`, `D-023` verified persistence |
| 15 | README, `.env.example`, & developer handoff | **PASS** | `README.md`, `backend/README.md`, `backend/.env.example`, `docs/AWS_SETUP.md`, and `docs/FRONTEND_COMPATIBILITY_REPORT.md` complete |

No backend code defects were found in Phase 3; locked API contracts and frontend files were preserved untouched.

#### 2.92 Phase 4 — Verification commands and actual results

| Verification | Command (from `backend/`) | Actual Result |
|---|---|---|
| Complete backend test suite | `.\.venv\Scripts\python.exe -m pytest -q -rs` | **129 passed, 0 skipped, 1 warning in 19.67s** (pre-existing upstream `StarletteDeprecationWarning` for `httpx`) |
| Contract export sync | `.\.venv\Scripts\python.exe -m app.contracts` | Exited `0`; synchronized with `contracts/openapi.yaml`, `contracts/recipe.schema.json`, `contracts/examples/*.json` |
| Live mock API + independent worker E2E | `.\run.bat -Detached -NoBrowser` → live `httpx` check (`GET /api/v1/health`, `GET /openapi.json`, `OPTIONS` CORS preflight, `415` error + CORS header, `POST /videos`, duplicate `POST /process`, poll `GET /jobs/{id}`, `GET /recipes/{id}`) → `.\stop.bat` | **PASSED (`LIVE_MOCK_FLOW_OK`)**: `health=ok`, `cors_preflight=http://localhost:3000`, `cors_on_415=http://localhost:3000`, `error_code=INVALID_VIDEO_FORMAT`, `job_status=completed`, `recipe_id=rcp_231bbdb074ed4cd1`, `steps=3`, `video_url=None`, clean shutdown |

- **AWS-dependent verification:** **0 live AWS calls made**; S3, Transcribe, and Bedrock adapters are verified via Moto/mocks only. Live AWS verification remains **BLOCKED** on owner approval of `D-008` (Bedrock model & region) and AWS account credentials/bucket provisioning.

#### 2.93 Files created/modified

- **Created:** `docs/FRONTEND_COMPATIBILITY_REPORT.md`
- **Modified:** `backend/README.md`, `docs/DEVELOPMENT_REPORT.md` (`docs/DECISIONS.md` unchanged; `frontend/` untouched; zero backend code files modified)


---

### API CONTRACT RECONCILIATION — `D-027` (2026-12-18)

#### 2.94 Implementation summary

Implemented all five owner-approved API contract reconciliations (`D-027`) strictly within `backend/` and `contracts/` (zero modifications to `frontend/`, zero live AWS calls):

1. **`quantity_status` mapping with semantic preservation:** Public `Ingredient.quantity_status` and `RecipeStep.quantity_status` now enforce `Literal["observed", "spoken", "inferred", "not_observable"]`. Internal `GeneratedIngredientDraft` / `GeneratedStepDraft` preserve all 6 granular statuses (`spoken_explicit`, `andaaz_se_unquantified`, `swaad_anusaar_unquantified`, `approximate_unquantified`, `visual_only_unquantified`, `unknown`). `spoken_explicit` maps to `spoken`; all 5 unquantified internal statuses map to `not_observable` with subject-specific `QUANTITY_NOTICE (...)` warnings preserving the exact original distinction.
2. **Persisted vs. public `EvidenceFrame` separation:** Separated `PersistedEvidenceFrame` / `PersistedRecipeStep` / `PersistedRecipe` (persisted in SQLite with `image_url=null` and original timestamps retained per `D-018`) from public `EvidenceFrame(image_url: str)` / `RecipeStep` / `RecipeResponse`. `RecipeService.get_recipe()` includes only frames with genuine usable URLs, omits unsigned frames in local mode or when an S3 object is missing (never fabricating URLs or returning `image_url: null`), and appends `EVIDENCE_FRAMES_UNAVAILABLE` warning.
3. **Failed job `error` object:** Updated `JobStatusResponse.error` to `ErrorDetail | None = None` (`{"code", "message"}`). `JobService.get_job()` uses persisted `error_code` (falling back to `"VIDEO_PROCESSING_FAILED"` only when missing) and safe `error` message.
4. **Silent/visual-only `original_speech`:** Public `RecipeStep.original_speech` is `str = ""` (`""` for silent/visual-only steps), while internal `GeneratedStepDraft.original_speech` remains `None`, `speech_confidence` stays `null`, and `SILENT_OR_EMPTY_TRANSCRIPT` warning is preserved.
5. **Public `language` and `summary`:** `RecipeResponse.language` preserves known BCP-47 language codes and falls back to `"und"` only when undetermined; `RecipeResponse.summary` uses `""` only when genuinely unavailable.

#### 2.95 Exact files created and modified

- **Created:** `backend/tests/test_contract_reconciliation.py`
- **Modified:**
  - `backend/app/schemas/recipe.py`, `backend/app/schemas/job.py`, `backend/app/schemas/recipe_generation.py`, `backend/app/schemas/__init__.py`
  - `backend/app/repositories/recipe_repository.py`
  - `backend/app/services/recipe_service.py`, `backend/app/services/job_service.py`, `backend/app/services/recipe_generation.py`
  - `backend/app/processing/mock_processor.py`, `backend/app/worker/pipeline.py`, `backend/app/contracts.py`
  - `backend/tests/test_api_lifecycle.py`, `backend/tests/test_s3_storage.py`, `backend/tests/test_schemas_and_db.py`, `backend/tests/test_recipe_generation.py`
  - `contracts/openapi.yaml`, `contracts/recipe.schema.json`, `contracts/examples/recipe-response.json`
  - `backend/README.md`, `docs/DECISIONS.md` (added `D-027`), `docs/FRONTEND_COMPATIBILITY_REPORT.md`, `docs/DEVELOPMENT_REPORT.md`

#### 2.96 Exact verification commands and actual results

| Command (from `backend/`) | Actual Result |
|---|---|
| `.\.venv\Scripts\python.exe -m app.contracts` | Exported synchronized `contracts/openapi.yaml`, `contracts/recipe.schema.json`, and `contracts/examples/*.json` |
| `.\.venv\Scripts\python.exe -m pytest -q tests/test_contract_reconciliation.py tests/test_contracts.py -rs` | **7 passed, 0 skipped, 1 warning in 1.50s** |
| `.\.venv\Scripts\python.exe -m pytest -q -rs` | **133 passed, 0 skipped, 1 warning in 21.80s** (only pre-existing upstream `StarletteDeprecationWarning` for `httpx`) |
| Live mock upload-to-recipe lifecycle (`.\run.bat -Detached -NoBrowser` → `httpx` upload/process/poll/recipe + `RecipeResponse` & frontend validator mirror assertions → `.\stop.bat`) | **PASSED (`LIVE_RECONCILED_FLOW_OK`)**: `video_id=vid_eaae89ac82a146ad`, `job_id=job_cd13fccc75e14768`, `recipe_id=rcp_a7d1aa31d4ad46da`, `language=hi-IN`, `ingredients=6`, `steps=3`, `warnings=6`, all `evidence_frames=[]` in local mode, clean shutdown |

#### 2.97 Remaining limitations & compatibility risks

- **Live browser integration pending:** Responses have been verified against Python mirrors of `frontend/src/lib/api-client.ts` validators, not yet against the running Next.js frontend with `NEXT_PUBLIC_USE_MOCK_API=false` (intentionally deferred until integration phase).
- **Local mode evidence frames:** In `STORAGE_BACKEND=local`, public `evidence_frames` is `[]` (no public media URLs exist without S3); full evidence frame thumbnails require `STORAGE_BACKEND=s3` (or a future local static media endpoint if desired for local demos).
- **Live AWS verification (`D-008` Proposed):** Still requires owner approval of Bedrock model & region plus AWS credentials/bucket before running live S3/Transcribe/Bedrock tests.


---

### FRONTEND–BACKEND LOCAL INTEGRATION (2026-12-18)

#### 2.98 Integration summary

Connected the existing Next.js `16.5.3` frontend (`frontend/`) directly to the local FastAPI API server and independent SQLite background worker (`backend/`, `PIPELINE_MODE=mock`, `STORAGE_BACKEND=local`, zero AWS credentials, zero backend contract changes under `D-027`). Verified the complete live user journey in real Chromium against `http://localhost:3000` ↔ `http://localhost:8000`.

#### 2.99 Integration bugs discovered and exact fixes

1. **Missing backend health check on startup (`frontend/src/features/recipe/HomeWorkspace.tsx`):**
   - **Finding:** Although `checkHealth()` existed in `src/lib/api-client.ts`, the workspace never called `GET /api/v1/health` on load, leaving users unaware when the local backend was offline until an upload failed.
   - **Fix:** Added a non-blocking `checkHealth()` call on mount when `!isMockMode`, displaying a calm `"Backend unreachable · Retry check"` recovery button in the workspace header if the backend is offline.
2. **Active processing job lost on page refresh (`frontend/src/features/upload/use-recipe-processing.ts`):**
   - **Finding:** Refreshing the browser while a job was queued or processing discarded the in-memory `jobId` and forced the user to re-upload the video.
   - **Fix:** Added `sessionStorage` persistence (`andaaz_se_active_job_v1`) for `{ jobId, videoId }` when `persistSession` is enabled (live mode) and a `resumeFromSession()` flow that resumes polling `GET /api/v1/jobs/{job_id}` and loads the completed recipe automatically. Cleared on completion, failure, reset, or selecting a new file.
3. **Resumed job UI hidden when in-memory `File` is `null` (`frontend/src/components/UploadPanel.tsx`):**
   - **Finding (caught during real Chromium E2E testing):** `UploadPanel` gated its active processing/completed card on `{selected ? ...}`. After a page reload, `selected` (the browser `File` object) is `null`, so the resumed job status and `"View your recipe"` button were not rendered even though polling succeeded.
   - **Fix:** Updated the render condition to `{selected || processing.phase !== "idle" ? ...}` and guarded `selected`-specific preview/filename elements with safe fallbacks (`"Uploaded recording"` / `"your recording"`).

#### 2.100 Files created and modified

- **Created (local, git-ignored):**
  - `frontend/.env.local` (`NEXT_PUBLIC_API_BASE_URL=http://localhost:8000`, `NEXT_PUBLIC_USE_MOCK_API=false`)
- **Modified:**
  - `frontend/src/features/recipe/HomeWorkspace.tsx`
  - `frontend/src/features/upload/use-recipe-processing.ts`
  - `frontend/src/components/UploadPanel.tsx`
  - `frontend/src/features/upload/__tests__/recipe-processing.test.ts` (added Vitest regression test for `sessionStorage` active-job resumption across page refresh)
  - `docs/FRONTEND_COMPATIBILITY_REPORT.md`
  - `docs/DEVELOPMENT_REPORT.md`
  - `backend/README.md`
  - `README.md`
- **Backend code & contracts (`backend/app/**`, `contracts/**`):** Unchanged (`D-027` preserved).

#### 2.101 Verification commands and actual results

| Suite / Check | Command | Actual Result |
|---|---|---|
| Frontend production build | `npm.cmd run build` (from `frontend/`, with `.env.local`) | **PASSED** — Next.js `16.5.3` Turbopack compiled in `552ms`, TypeScript in `2.0s`, 4 static pages generated |
| Frontend TypeScript check | `npm.cmd run typecheck` (`tsc --noEmit`) | **PASSED** — `0` errors |
| Frontend ESLint | `npm.cmd run lint` | **PASSED** — `0` errors, `0` warnings |
| Frontend Vitest suite | `npm.cmd test` (`vitest run`) | **PASSED** — **9 test files, 99 passed (99), 0 failed, 0 skipped in 2.43s** |
| Backend pytest suite | `.\.venv\Scripts\python.exe -m pytest -q -rs` (from `backend/`) | **PASSED** — **133 passed, 0 failed, 0 skipped, 1 pre-existing upstream warning in 24.03s** |
| Real Chromium E2E integration | Headless Chromium (`playwright-core` in scratch dir) against live `http://localhost:3000` ↔ live FastAPI (`127.0.0.1:8000`) + independent worker | **PASSED (`BROWSER_E2E_PASSED`)** — `console_errors: 0`, `page_errors: 0`, `mobile_overflow_px: 0`, `broken_images: 0` |

**Verified live network & UI journey in Chromium:**
- `GET /api/v1/health` → `200 OK` (mock demo badge absent; live mode confirmed).
- Invalid `.txt` upload rejected client-side before network upload.
- Real synthetic MP4 uploaded via `POST /api/v1/videos` (`201 Created`) → `POST /api/v1/videos/{video_id}/process` (`202 Accepted`) → polled `GET /api/v1/jobs/{job_id}` (`200 OK`) until `completed` → fetched `GET /api/v1/recipes/{recipe_id}` (`200 OK`).
- Rendered recipe card (`Homestyle Jeera Aloo (Mock Demo Fixture)`), measured & `not_observable` (`"Amount not clear from the recording."`) ingredients, all 3 steps, all warnings (`MOCK_MODE_NOTICE`, `QUANTITY_NOTICE`, `EVIDENCE_FRAMES_UNAVAILABLE`), and empty evidence frames (`"No visual evidence frames were returned for this step."`) cleanly on both desktop (`1440x900`) and mobile (`390x844`).
- Verified browser `page.reload()` resuming an active `jobId` from `sessionStorage`, polling `GET /api/v1/jobs/{job_id}`, and opening the completed recipe.
- Verified offline backend state renders `"Backend unreachable · Retry check"`.

#### 2.102 Remaining limitations & blockers

- **Local mode media URLs:** In `STORAGE_BACKEND=local`, `video_url` is `null` and public `evidence_frames` is `[]` (no fabricated URLs per `D-027`); video playback and frame thumbnails require `STORAGE_BACKEND=s3` with presigned URLs.
- **Live AWS verification (`D-008` Proposed):** Live S3, Amazon Transcribe, and Amazon Bedrock testing remains intentionally unexecuted pending explicit owner approval of `D-008` (Bedrock model ID & region) and AWS environment setup.
- **Next.js `typecheck` prerequisite:** On a fresh checkout without `.next/types/`, run `npm run build` (or `npx next typegen`) before `npm run typecheck` so Next.js generates `LayoutProps` type definitions.


---

### THREE-STAGE ROADMAP & ONE-CLICK WINDOWS LAUNCHER (2026-12-18)

#### 2.103 Summary of deliverables

Prepared the repository for the three-stage development roadmap (Stage 1 Local-First without AWS, Stage 2 Real AI without AWS evaluation, Stage 3 AWS migration plan) and implemented a verified root-level one-click Windows development launcher (`START-ANDAAZ-SE.bat`, `STOP-ANDAAZ-SE.bat`, `RESTART-ANDAAZ-SE.bat`, `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/status.ps1`). Zero backend code, database schemas, or `D-027` API contracts were modified, and zero live AI/AWS calls or resources were created.

#### 2.104 Bugs caught and fixed during real Windows launcher testing

1. **Windows path-with-spaces in PowerShell 5.1 `Start-Process` (`scripts/start.ps1`):**
   - Passing the absolute path `D:\PROJECTS\Andaaz Se\frontend\node_modules\next\dist\bin\next` unquoted inside `Start-Process -ArgumentList` split on the space in `Andaaz Se` (`MODULE_NOT_FOUND`). Fixed by passing the relative path `node_modules\next\dist\bin\next` with `-WorkingDirectory $FrontendDir`, which is immune to spaces in the project root.
2. **React 19 Strict Mode double-mount on session resume in `next dev` (`frontend/src/features/upload/use-recipe-processing.ts`):**
   - Running the real Chromium browser E2E test against the launcher-started `next dev` server revealed that React 19 Strict Mode's Mount 1 → Unmount → Mount 2 cycle left `state.phase="processing"` + `jobId` set after Unmount cancelled Mount 1's `pollOnce`, causing Mount 2's `resumeFromSession()` to return early without restarting polling. Fixed `resumeFromSession()` to detect an unpolled revived `"processing"` state (`pollTimer === null && abortController === null`) and restart `pollOnce(jobId, token)`.

#### 2.105 Exact files created and modified

- **Created:**
  - `START-ANDAAZ-SE.bat`, `STOP-ANDAAZ-SE.bat`, `RESTART-ANDAAZ-SE.bat`
  - `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/status.ps1`
  - `docs/AI_PROVIDER_EVALUATION.md` (Stage 2 non-AWS & local AI provider comparison and recommended architecture)
  - `docs/AWS_MIGRATION_PLAN.md` (Stage 3 AWS migration mapping, IAM, cost estimates, security, migration order, rollback strategy)
- **Modified:**
  - `.gitignore` (added `.andaaz-se/`, `logs/`, `*.pid`)
  - `frontend/src/features/upload/use-recipe-processing.ts` (React Strict Mode `dev`-mode session-resume fix)
  - `README.md`, `backend/README.md`, `docs/DEVELOPMENT_REPORT.md`

#### 2.106 Verification commands and actual results

| Verification Suite | Actual Result |
|---|---|
| Launcher end-to-end verification (`START-ANDAAZ-SE.bat` from external CWD `C:\Windows\Temp`, `scripts/status.ps1`, repeated startup duplicate prevention, `RESTART-ANDAAZ-SE.bat`, unrelated Python process safety, `STOP-ANDAAZ-SE.bat` port/data/log verification, port `8000` conflict detection, `.env`/`.env.local` SHA-256 non-overwrite check) | **ALL 8 LAUNCHER TESTS PASSED (`ALL_LAUNCHER_TESTS_PASSED`)** |
| Real Chromium Browser E2E against launcher-started stack (`http://localhost:3000` `next dev` ↔ `http://127.0.0.1:8000` FastAPI + worker) | **PASSED (`BROWSER_E2E_PASSED`)** — `console_errors: 0`, `page_errors: 0`, `mobile_overflow_px: 0`, `POST /videos` `201` → `POST /process` `202` → `GET /jobs` `200` → `GET /recipes` `200`, page-refresh resume verified |
| Frontend (`npm.cmd run build`, `typecheck`, `lint`, `test`) | **PASSED** — Turbopack build `491ms`, `0` TS errors, `0` ESLint errors/warnings, **99 passed (99), 0 failed, 0 skipped in 2.37s** |
| Backend (`.\.venv\Scripts\python.exe -m pytest -q -rs`) | **PASSED** — **133 passed, 0 failed, 0 skipped**, 1 pre-existing upstream warning in `22.48s` |

#### 2.107 Remaining blockers

- **Stage 2 approval:** Owner selection of preferred non-AWS transcription and multimodal/recipe providers (and paid zero-training vs local privacy preference) in `docs/AI_PROVIDER_EVALUATION.md`.
- **Stage 3 approval (`D-008` Proposed):** Owner approval of Amazon Bedrock model ID & AWS region plus AWS account/budget setup before any live AWS verification or deployment.


---

### STAGE 2 — LOCAL-FIRST HYBRID AI IMPLEMENTATION (`faster-whisper` + Ollama) (2026-12-18)

#### 2.108 Implementation summary

Implemented zero-cost, offline local AI adapters behind the existing `TranscriptionService`, `VisualAnalysisService`, and `RecipeGenerationService` protocols and factories, plus explicit cloud/paid AI policy guardrails (`CLOUD_AI_ENABLED=false`, `PAID_AI_ENABLED=false`, `ALLOW_CLOUD_FALLBACK=false`) enforced on live worker startup (`validate_ai_provider_policy`). Preserved `mock` as the default for Stage 1 and CI, preserved all existing AWS adapters, preserved `D-023` and `D-027`, and made zero modifications to `frontend/` or `contracts/`.

#### 2.109 Exact files created and modified

- **Created:**
  - `backend/app/services/local_whisper.py` (`LocalWhisperTranscriptionService`, `normalize_faster_whisper_output`)
  - `backend/app/services/ollama_ai.py` (`OllamaVisualAnalysisService`, `OllamaRecipeGenerationService`)
  - `backend/tests/test_local_ai_providers.py` (6 comprehensive unit & worker integration tests)
  - `backend/scripts/benchmark_local_ai.py` (reproducible local FFmpeg + `faster-whisper` + Ollama benchmark script)
- **Modified:**
  - `backend/app/config.py` (added `local_whisper` & `ollama` provider values, `LOCAL_WHISPER_*`, `OLLAMA_*`, `CLOUD_AI_ENABLED`, `PAID_AI_ENABLED`, `ALLOW_CLOUD_FALLBACK`, and `validate_ai_provider_policy`)
  - `backend/app/worker/main.py` (enforced `validate_ai_provider_policy(cfg)` before worker startup)
  - `backend/app/schemas/transcript.py` & `backend/app/schemas/visual_analysis.py` (added `"local_whisper"` and `"ollama"` provider provenance literals)
  - `backend/app/services/visual_analysis.py` (allowed `"ollama"` in `build_empty_visual_analysis`)
  - `backend/app/services/transcription_factory.py`, `backend/app/services/visual_analysis_factory.py`, `backend/app/services/recipe_generation_factory.py`, `backend/app/services/__init__.py`
  - `backend/requirements.txt` (added `faster-whisper>=1.1.0,<2.0.0` and `av>=11.0.0,<16.0.0` to prevent `av 19.x` `metadata_errors` incompatibility caught during live benchmarking)
  - `backend/.env.example`, `backend/README.md`, `docs/AI_PROVIDER_EVALUATION.md`, `docs/DEVELOPMENT_REPORT.md`
  - `scripts/start.ps1`, `scripts/stop.ps1`, `scripts/status.ps1` (hardened to pure ASCII dashes for PowerShell 5.1 Windows-1252 safety)

#### 2.110 Verification commands and actual results

| Verification Suite | Command | Actual Result |
|---|---|---|
| Stage 2 local AI unit & worker tests | `.\.venv\Scripts\python.exe -m pytest -q tests/test_local_ai_providers.py -rs` | **6 passed, 0 failed, 0 skipped in 0.46s** |
| Full backend pytest suite | `.\.venv\Scripts\python.exe -m pytest -q -rs` (from `backend/`) | **139 passed, 0 failed, 0 skipped, 0 warnings in 24.12s** |
| Frontend checks | `npm.cmd run build && typecheck && lint && test` (from `frontend/`) | **PASSED** — Turbopack build `416ms`, `0` TS errors, `0` ESLint errors, **99 passed (99) in 3.02s** |
| Launcher status check | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\status.ps1` | **PASSED** (exit `0`, clean ASCII output) |
| Real local AI benchmark | `.\.venv\Scripts\python.exe scripts\benchmark_local_ai.py --whisper-device cpu --whisper-model small --whisper-compute-type int8` | **FFmpeg `0.264s` + real `faster-whisper small int8 cpu` `6.485s`** (total `6.991s`, `18.03 MB` Python traced peak, `0` validation failures, RTX 3050 `2778 MiB` free VRAM untouched). **Ollama stages `SKIPPED_OLLAMA_NOT_INSTALLED_OR_MODELS_MISSING`** because `ollama` is not installed on this Windows host yet. |

#### 2.111 Remaining limitations & host prerequisites

- **Ollama runtime not installed on host:** `OllamaVisualAnalysisService` and `OllamaRecipeGenerationService` are fully implemented and tested via mocked HTTP transports, but live inference benchmarking of `qwen2.5vl:3b` and `qwen2.5:3b` requires the owner to install Ollama (`winget install --id Ollama.Ollama -e`), pull both models, and run `backend/scripts/benchmark_local_ai.py`.
- **4 GB VRAM hardware constraint:** This machine has an `NVIDIA GeForce RTX 3050 Laptop GPU` (`4096 MiB` total / `~2.7 GiB` free VRAM) and `13.76 GiB` RAM. Recommend `LOCAL_WHISPER_DEVICE=cpu` (`int8`) + `OLLAMA_KEEP_ALIVE=0s` + `OLLAMA_MAX_FRAMES_PER_REQUEST=4` so Ollama can unload `qwen2.5vl:3b` before loading `qwen2.5:3b` and fall back to partial CPU offload without OOM.
- **Zero paid API calls / zero AWS calls:** Confirmed. All cloud and paid AI switches remain disabled by default.


---

### STAGE 2 COMPLETION — AUTONOMOUS OLLAMA SETUP, MODEL PULL & LIVE E2E VERIFICATION (2026-12-18)

#### 2.112 Ollama diagnosis, PATH resolution, and hardware verification

- **Installation & PATH diagnosis:** `ollama.exe` (`0.40.23`) was already installed at `%USERPROFILE%\AppData\Local\Programs\Ollama\ollama.exe` and already registered in Windows **User PATH**; the user's open PowerShell window only lacked a refreshed process `PATH`. Both `ollama.exe` and `ollama app.exe` were running and `http://127.0.0.1:11434/api/tags` returned `200 OK` (zero duplicate instances launched).
- **Verified machine resources:** AMD Ryzen 7 6800H (8C/16T), `13.76 GiB` RAM, NVIDIA GeForce RTX 3050 Laptop GPU (`4096 MiB` total VRAM), `139.93 GiB` free on `C:`, `56.32 GiB` free on `D:`, Python `3.12.10` in `backend/.venv`.
- **Models pulled & verified (`ollama list`):**
  - `qwen2.5vl:3b` (`fb90415cde1e`, `3.2 GB`)
  - `qwen2.5:3b` (`357c53fb659c`, `1.9 GB`)

#### 2.113 Real-inference defects caught and fixed without weakening validation

1. **Ollama 4096-token default context exceeded by 4-frame vision batch (`backend/app/config.py`, `backend/app/services/ollama_ai.py`, factories, `.env.example`, `.env`):**
   - Live 4-frame `qwen2.5vl:3b` inference returned HTTP 400 (`request (4159 tokens) exceeds the available context size (4096 tokens)`).
   - Fixed by adding configurable `OLLAMA_NUM_CTX=8192` passed in Ollama `options.num_ctx`, preserving 4-frame batches without dropping frames or resolution.
2. **Small 3B model omitted optional citation fields under loose `"format": "json"` (`backend/app/services/ollama_ai.py`):**
   - Added `_build_ollama_strict_recipe_schema()` derived from `GeneratedRecipeDraft.model_json_schema()` with all fields marked `required` for Ollama's structured-output grammar sampler. `validate_and_build_recipe_response()` remained 100% untouched and strict.

#### 2.114 Environment configuration & live end-to-end results

- Backed up `backend/.env` → `backend/.env.stage1.bak` (git-ignored) and configured `backend/.env` for Stage 2 (`PIPELINE_MODE=standard`, `STORAGE_BACKEND=local`, `TRANSCRIPTION_PROVIDER=local_whisper`, `VISUAL_ANALYSIS_PROVIDER=ollama`, `RECIPE_GENERATION_PROVIDER=ollama`, `LOCAL_WHISPER_DEVICE=cpu`, `LOCAL_WHISPER_COMPUTE_TYPE=int8`, `OLLAMA_NUM_CTX=8192`, `OLLAMA_KEEP_ALIVE=0s`, `CLOUD_AI_ENABLED=false`, `PAID_AI_ENABLED=false`, `ALLOW_CLOUD_FALLBACK=false`). `backend/.env.example` keeps Stage 1 `mock` defaults.
- **Full live Stage 2 E2E (`spoken_jeera_aloo.mp4` — offline spoken cooking narration + visual frames):**
  - **Outcome:** **`STAGE2_FULL_E2E_PASSED`** (`video_id=vid_81286cbe746f45e1`, `job_id=job_33d314439190483c`, `recipe_id=rcp_c7eca2ac75e84bba`, `status=completed`, `progress=100`).
  - **Stage timings:** FFmpeg `0.406s`, `faster-whisper` (`small`, `int8`, `cpu`) `7.092s` (4 segments / 42 word+punctuation items), Ollama `qwen2.5vl:3b` (2 × 4-frame batches) `75.802s`, deterministic alignment `0.002s`, Ollama `qwen2.5:3b` `11.791s`; full API-to-Worker E2E total `99.859s`.
  - **Memory & VRAM unload:** Python peak traced `33.83 MB`; RTX 3050 VRAM `3144 MiB` free before → `3184 MiB` free after (models unloaded cleanly between stages via `OLLAMA_KEEP_ALIVE=0s`).
  - **Evidence integrity:** Passed unchanged `validate_and_build_recipe_response()` and public `D-027` `RecipeResponse` validation with `CONTRADICTION_WARNING` and `QUANTITY_NOTICE` preserved.

#### 2.115 Regression verification results

| Suite | Result |
|---|---|
| Backend pytest (`.\.venv\Scripts\python.exe -m pytest -q -rs`) | **139 passed, 0 failed, 0 skipped, 0 warnings in 24.56s** |
| Frontend (`build`, `typecheck`, `lint`, `vitest`) | **PASSED** (`build` `268ms`, `0` TS errors, `0` ESLint errors, **99 passed (99)**) |
| Launcher Stage 1 mock regression (`START-ANDAAZ-SE.bat -Mode mock -NoBrowser` → `scripts/status.ps1` → `STOP-ANDAAZ-SE.bat`) | **PASSED (`LAUNCHER_STAGE1_MOCK_REGRESSION_PASSED`)** |
| Paid API calls / AWS calls | **0** |
