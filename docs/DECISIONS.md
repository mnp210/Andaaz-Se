# Andaaz Se — Architecture & Design Decisions

> **Project context:** Andaaz Se was developed for **AWS Winter Hacks 2026**. The AWS adapters are
> implemented and tested with mocks; live AWS access is not verified.

Status values: **Proposed** (awaiting approval), **Accepted**, **Rejected**, **Superseded**.

---

## D-001 — Initialize backend from scratch
- **Status:** Accepted (fact, from Task 01 audit)
- **Context:** Workspace `%PROJECT_ROOT%` is empty; no Git repo, no code.
- **Decision:** Backend will be created new; no migration of existing code is required.

## D-002 — Fixed API contract
- **Status:** Accepted (mandated by spec)
- **Decision:** Routes `GET /api/v1/health`, `POST /api/v1/videos` (field `file`), `POST /api/v1/videos/{video_id}/process`, `GET /api/v1/jobs/{job_id}`, `GET /api/v1/recipes/{recipe_id}`; job statuses `queued|processing|completed|failed`. No renames without explicit approval.

## D-003 — Recipe response & error format source
- **Status:** Accepted (resolved in Task 02)
- **Context:** Original backend specification defines the exact recipe and error structures.
- **Decision:**
  - **Recipe response:** `recipe_id`, `title`, `language`, `summary`, `video_url`, `ingredients`, `steps`, `warnings`.
  - **Ingredient fields:** `name`, `quantity`, `unit`, `quantity_status`, `confidence`.
  - **Step fields:** `step_number`, `start_time`, `end_time`, `original_speech`, `instruction`, `visual_cue`, `quantity_status`, `speech_confidence`, `visual_confidence`, `alignment_confidence`, `evidence_frames`.
  - **Evidence frame fields:** `timestamp`, `image_url`.
  - **Error structure:** `error.code` and `error.message`.
  - Use `null` for unavailable values; never invent confidence scores.

## D-004 — Project layout: one package, two processes
- **Status:** Accepted (Task 02)
- **Decision:** `backend/app/` package with `api/` and `worker/` modules, sharing `schemas/`, `services/`, `repositories/`, and `processing/`.

## D-005 — Persistence: SQLite first
- **Status:** Accepted (Task 02)
- **Decision:** SQLite (`DATABASE_URL=sqlite:///./andaaz_se.db`) behind a repository interface; single worker initially. DynamoDB deferred until multi-host scale is required.

## D-006 — Job hand-off: DB polling (no SQS initially)
- **Status:** Accepted (Task 04)
- **Decision:** Independent worker (`python -m app.worker.main`) polls SQLite (`WORKER_POLL_INTERVAL`) and atomically claims `queued` jobs via `BEGIN IMMEDIATE` + `UPDATE ... RETURNING *`. No Redis, Celery, RabbitMQ, or SQS required; SQS can replace polling later behind the same repository interface.

## D-007 — Transcribe language strategy
- **Status:** Superseded (by `D-025` in Task 07)
- **Original Options:** (a) fixed `hi-IN`; (b) automatic language identification limited to `hi-IN`, `en-IN`.
- **Resolution:** Task 07 adopted option (a) — fixed `hi-IN` (`TRANSCRIBE_LANGUAGE_CODE=hi-IN`, see `D-025`) — for the implemented Amazon Transcribe batch integration. Automatic language identification (`hi-IN` / `en-IN`) is **not** implemented and is preserved only as a possible future experiment if live Hinglish accuracy testing justifies evaluating it.

## D-008 — Bedrock model & region
- **Status:** Proposed — needs owner input
- **Context:** Requires a vision-capable model enabled in the AWS account (e.g., Anthropic Claude Sonnet family or Amazon Nova Pro). Region must support both the chosen model and Transcribe Hindi.

## D-009 — Secrets handling
- **Status:** Accepted (Task 02)
- **Decision:** No credentials in code or repo. Default AWS credential chain only; `backend/.env.example` with placeholder names; `.env` git-ignored; application starts without AWS credentials.

## D-010 — Python version
- **Status:** Accepted (Task 02)
- **Decision:** Target Python 3.12 (verified with Python 3.12.10 in `backend/.venv`), compatible with 3.11+.

## D-011 — Storage interface abstraction and local streaming uploads
- **Status:** Accepted (Task 03)
- **Context:** Frontend integration requires real multipart video uploads without AWS S3, while future tasks must swap in S3 without changing API routes or leaking local filesystem paths.
- **Decision:** Introduce `VideoStorage` (`Protocol`) with `LocalVideoStorage` streaming uploads in 64 KiB chunks into `MEDIA_DIR` (`videos/{video_id}/original.<ext>`) via `.part` temporary files, enforcing `MAX_VIDEO_MB`, cleaning up partial files on any validation/I/O/DB failure, and never exposing local filesystem paths in API responses.

## D-012 — SQLite relational schema, WAL mode, and idempotent job uniqueness
- **Status:** Accepted (Task 03)
- **Decision:** Initialize `videos`, `jobs`, and `recipes` tables automatically with `PRAGMA journal_mode = WAL`, `PRAGMA foreign_keys = ON`, `CHECK` constraints on job status/stage/progress, and a partial unique index `uq_jobs_non_failed_video ON jobs(video_id) WHERE status IN ('queued', 'processing', 'completed')`. Repeated `POST /api/v1/videos/{video_id}/process` requests return the existing active or completed job idempotently, while failed jobs remain eligible for retry.

## D-013 — Local mock processing rules (`PIPELINE_MODE=mock`)
- **Status:** Accepted (Task 03)
- **Decision:** Dispatch mock processing via FastAPI `BackgroundTasks` so `POST /api/v1/videos/{video_id}/process` returns immediately with `status="queued"`. The mock processor advances through `transcribing`, `extracting_frames`, `visual_analysis`, `aligning`, `generating_recipe`, `validating`, and `completed`, persisting a schema-validated recipe fixture whose confidence scores and unmeasured *"andaaz se"* ingredient quantities are strictly `null` and whose `warnings` explicitly identify mock output.

## D-014 — Automated API contract synchronization
- **Status:** Accepted (Task 03)
- **Decision:** Generate `contracts/openapi.yaml`, `contracts/recipe.schema.json`, and `contracts/examples/*.json` directly from the live FastAPI app and Pydantic v2 models (`python -m app.contracts`), and enforce zero-drift synchronization in `pytest` (`backend/tests/test_contracts.py`).

## D-015 — Independent background worker, atomic SQLite claiming, and crash recovery
- **Status:** Accepted (Task 04; supersedes in-process `BackgroundTasks` dispatch from `D-013` while retaining `D-013` mock recipe rules)
- **Context:** Video and multimodal processing must execute outside the FastAPI HTTP process with crash resilience, bounded retries, and zero duplicate processing.
- **Decision:**
  - `POST /api/v1/videos/{video_id}/process` strictly enqueues `queued` jobs in SQLite without executing the pipeline inside FastAPI.
  - `python -m app.worker.main` claims FIFO `queued` jobs atomically using `BEGIN IMMEDIATE` + `UPDATE ... WHERE job_id = (...) AND status = 'queued' RETURNING *`, closing transactions immediately so no DB lock is held during pipeline stages.
  - Non-destructive `PRAGMA table_info(jobs)` migration adds `attempt_count`, `worker_id`, `started_at`, `heartbeat_at`, `completed_at`, and `error_code` to existing SQLite databases.
  - A per-job background heartbeat refreshes `heartbeat_at` every `WORKER_HEARTBEAT_INTERVAL` seconds; abandoned-job recovery uses a stale threshold of at least `max(30s, 6x WORKER_HEARTBEAT_INTERVAL)` (never `< 3x` heartbeat interval) so briefly delayed heartbeats never trigger false failure/recovery.
  - Recoverable failures re-queue while `attempt_count < WORKER_MAX_ATTEMPTS`; permanent validation/domain failures fail immediately on attempt 1 without retry; `RecipeRepository.save_and_complete_job` prevents duplicate recipes per job/video idempotently.

## D-016 — Storage backend selection and extended VideoStorage interface
- **Status:** Accepted (Task 05)
- **Decision:** `STORAGE_BACKEND=local|s3` (default `local`) selects the adapter via `build_storage(settings)`. `LocalVideoStorage` is preserved unchanged (local key layout `videos/{id}/original.<ext>`). The `VideoStorage` protocol is extended (backwards-compatible optional `filename`/`content_type` on `save_upload`) with `exists`, `download_to_path`, `local_copy`, `put_file`, `generate_presigned_url`, `delete`, and `supports_presigned_urls`. The S3 client is created lazily, so local mode never imports credentials or calls AWS. Each video row stores its `storage_backend`; mismatches are rejected by the worker (`STORAGE_BACKEND_MISMATCH`) and yield null recipe URLs.

## D-017 — S3 security model
- **Status:** Accepted (Task 05)
- **Decision:** Private bucket only (Block Public Access ON; the app never creates/configures buckets or ACLs/policies). Credentials only from boto3's default chain (IAM role in deployed environments). Server-side encryption on every write (`S3_SSE=AES256` default, optional `aws:kms` + `S3_KMS_KEY_ID`). Object keys follow a strict whitelist regex (`videos/{video_id}/original/{filename}`, `frames/{frame_id}.jpg`, `audio/audio.flac`, `transcript.json`); filenames are sanitized for keys while the original filename stays in SQLite. Raw keys and bucket names never appear in API responses. Only AWS error *codes* are logged: never messages, signed URLs or credentials.

## D-018 — Presigned URLs generated at response time, never persisted
- **Status:** Accepted (Task 05)
- **Decision:** Persisted recipe JSON keeps `video_url` and `image_url` as `null`. `GET /api/v1/recipes/{id}` attaches presigned GET URLs per request (`PRESIGNED_URL_EXPIRES_SECONDS`, default 900, validated 1-3600), only for assets that exist (`HEAD`), and returns `null` when the asset is missing or storage fails. Evidence-frame object keys are derived deterministically from the step timestamp (`frame_{milliseconds:09d}`), so the recipe schema and API contract are unchanged.

## D-019 — Streaming S3 uploads and worker downloads via local temp files
- **Status:** Accepted (Task 05)
- **Decision:** Uploads stream in 64 KiB chunks to a temp file on disk (size limit enforced while streaming; never fully in memory), then `upload_fileobj` (managed multipart) sends it to S3; the temp file is always removed and partial S3 objects are deleted best-effort on failure. The worker obtains the video through `storage.local_copy(key)` (local path for `local`; temp download for `s3`, deleted afterwards), so the processing pipeline only ever receives a local `Path`. AWS errors map to `StorageObjectNotFoundError` (404, permanent), `StorageConfigurationError` (500, permanent) and `StorageUnavailableError` (503, retryable by the worker).

## D-020 — FFmpeg audio extraction and frame-sampling parameters
- **Status:** Accepted (Task 06)
- **Context:** Downstream Amazon Transcribe and Amazon Bedrock stages require clean speech audio and bounded, timestamp-accurate cooking frames from variable-frame-rate phone videos without inflating token/request costs.
- **Decision:**
  - **Audio:** Extract FLAC (`videos/{video_id}/audio/audio.flac`) using `-vn -sn -dn -ac 1 -ar 16000 -c:a flac` (configurable via `AUDIO_SAMPLE_RATE=16000`, `AUDIO_CHANNELS=1`). If `ffprobe` reports no audio stream (`has_audio=false`), skip FLAC extraction gracefully by default (`REQUIRE_AUDIO_STREAM=false`, `manifest.audio=null`) so silent cooking videos still yield visual frames; strict rejection can be enabled via `REQUIRE_AUDIO_STREAM=true`.
  - **Frames:** Sample JPEG frames (`videos/{video_id}/frames/frame_{millis:09d}.jpg`) using `-vf "select='isnan(prev_selected_t)+gte(t-prev_selected_t,{interval})',scale='min(1280,iw)':-2,showinfo" -vsync vfr -q:v 3 -frames:v 60` (`FRAME_SAMPLE_INTERVAL_SECONDS=2.0`, `MAX_EXTRACTED_FRAMES=60`, `FRAME_MAX_DIMENSION=1280`, `FRAME_JPEG_QUALITY=3`). Parse `pts_time` from `showinfo` so every frame preserves its exact presentation timestamp on the original video timeline (and deterministically matches `RecipeService` presigned frame URL resolution).
  - **Amendment (Task 06 Fix — FFmpeg 9.1 compatibility):** Replaced legacy `-vsync vfr` (removed in FFmpeg 8+/9.1) with `-fps_mode vfr` (standard across FFmpeg 5.1–9.x), preserving identical VFR `showinfo` `pts_time` behavior.

## D-021 — Storage-backed MediaArtifactManifest without SQLite schema changes
- **Status:** Accepted (Task 06)
- **Decision:** Persist probed metadata, audio artifact metadata, and ordered frame timestamps/keys as a Pydantic-validated JSON manifest at `videos/{video_id}/manifest.json` via `VideoStorage.put_file(...)` (loaded via `load_media_manifest`). Avoids adding binary blobs or premature columns to SQLite, works identically on `LocalVideoStorage` and `S3VideoStorage`, and rolls back partially uploaded derived artifacts on mid-upload failures while preserving the original uploaded video.

## D-022 — Subprocess safety, pipeline modes (`mock` vs `media`), and retry classification
- **Status:** Accepted (Task 06)
- **Decision:**
  - All `ffmpeg`/`ffprobe` invocations run with `shell=False`, `stdin=DEVNULL`, configurable binary paths (`FFMPEG_PATH`, `FFPROBE_PATH`), timeouts (`FFPROBE_TIMEOUT_SECONDS=30`, `FFMPEG_TIMEOUT_SECONDS=180`), and isolated per-attempt scratch directories unconditionally removed in `finally:`. Raw `stderr` and filesystem paths are never exposed in error responses.
  - `PIPELINE_MODE=mock` keeps `MEDIA_EXTRACTION_ENABLED=false` by default so local frontend development works without FFmpeg installed; `PIPELINE_MODE=media` (or `MEDIA_EXTRACTION_ENABLED=true` in `mock` mode) activates full FFmpeg probing and artifact extraction.
  - Subprocess timeouts and transient `503` storage errors retry up to `WORKER_MAX_ATTEMPTS`; missing binaries, corrupted containers, missing video streams, and duration/size violations fail permanently on attempt 1.

## D-023 — Integrated pipeline completion invariant (valid `recipe_id` required)
- **Status:** Accepted (pre-Task 07 guardrail)
- **Context:** In Task 06, the isolated `PIPELINE_MODE=media` development mode completes jobs with `recipe_id=null` after media extraction so extraction can be verified standalone.
- **Decision:** That behavior is strictly scoped to isolated `PIPELINE_MODE=media` development testing and must **not** be carried into Task 07 or the integrated production pipeline. In the integrated pipeline, intermediate stage completions (media extraction, transcription, visual analysis, alignment) must advance stage/progress without prematurely marking the job `completed`. Final `status="completed"` must only occur after successful recipe generation and schema validation, with a valid non-null `recipe_id`. Mock mode (`PIPELINE_MODE=mock`) and all existing `/api/v1` API contracts must remain preserved.

## D-024 — SQLite transcription metadata columns & VideoStorage-backed transcript artifact
- **Status:** Accepted (Task 07)
- **Context:** Worker crashes or timeouts during asynchronous Amazon Transcribe polling must recover the already-submitted external job without submitting duplicate paid jobs, while large transcript JSON payloads must not bloat SQLite.
- **Decision:** Add four nullable metadata columns to `jobs` via non-destructive `PRAGMA table_info(jobs)` migration (`transcription_job_name`, `transcription_provider`, `transcription_status`, `transcript_key`) and persist the normalized `TranscriptDocument` JSON artifact through `VideoStorage` at `videos/{video_id}/transcript.json`. Retries and abandoned-job recovery preserve `transcription_job_name` so restarted workers resume polling via `GetTranscriptionJob`.

## D-025 — Amazon Transcribe `hi-IN` batch integration, deterministic job recovery, and Hinglish handling
- **Status:** Accepted (Task 07; supersedes `D-007`)
- **Decision:**
  - Support `TRANSCRIPTION_PROVIDER=mock` (default, offline deterministic Hinglish fixture, never claims to be AWS) and `TRANSCRIPTION_PROVIDER=aws_transcribe` (requires `STORAGE_BACKEND=s3` + private `S3_BUCKET` in `AWS_REGION`).
  - Submit Amazon Transcribe batch jobs with `LanguageCode=hi-IN`, `MediaFormat=flac`, `MediaFileUri=s3://{bucket}/videos/{video_id}/audio/audio.flac`, and private `OutputBucketName`/`OutputKey=videos/{video_id}/transcribe_raw/{job_name}.json`.
  - Use deterministic job names (`{prefix}-{video_id}-{job_id}`) and check `GetTranscriptionJob` (plus handle `ConflictException`) before starting new jobs.
  - Preserve original Hindi/Hinglish wording without English translation or ingredient guessing; keep punctuation distinct from spoken words and preserve missing confidence as `null`.
  - Handle silent videos (`manifest.audio is None`) by writing an empty `is_silent=True`, `provider="none"` transcript artifact without invoking Amazon Transcribe.

## D-026 — Multimodal visual-analysis provider abstraction, Bedrock Converse batching, and artifact persistence
- **Status:** Accepted (Task 08; `D-008` remains **Proposed** awaiting owner approval of a specific Bedrock model and region)
- **Context:** Cooking frame analysis must remain vendor-isolated, work completely offline in local development, enforce strict frame-timestamp integrity against `manifest.json`, bound multimodal payload/token costs, and respect `D-023`.
- **Decision:**
  - Introduce `VisualAnalysisService` (`Protocol`) with `VISUAL_ANALYSIS_PROVIDER=mock|aws_bedrock` (default `mock`) via `build_visual_analysis_service(settings)`.
  - `AWSBedrockVisualAnalysisService` uses boto3 `bedrock-runtime` `Converse` API (`boto3 1.45.2`) with JPEG image blocks and a strictly constrained JSON prompt; `BEDROCK_MODEL_ID` is configurable and never hardcoded.
  - Frames are retrieved exclusively through `VideoStorage` (never direct S3/filesystem shortcuts) and processed in bounded sequential batches (`BEDROCK_MAX_FRAMES_PER_REQUEST=8`, `BEDROCK_MAX_IMAGE_BYTES=3_500_000`, `BEDROCK_TIMEOUT_SECONDS=60`, `BEDROCK_MAX_RETRIES=3`).
  - Every observation is validated against `manifest.frames`; unknown `frame_key`s are rejected, and `start_time`/`end_time`/`evidence_frames[*].timestamp` are always anchored to the original manifest timestamps. Missing confidence remains `null`.
  - Persist the normalized `VisualAnalysisDocument` via `VideoStorage` at `videos/{video_id}/visual_analysis.json` (no SQLite schema changes); worker restarts reuse an existing valid artifact to prevent duplicate model calls, and visual-analysis completion advances `PIPELINE_MODE=standard` to `stage="aligning"` (`status="processing"`, `progress=85`, `recipe_id=null`) per `D-023`.

## D-027 — Public API Contract Reconciliation with Frontend Runtime Validators
- **Status:** Accepted (2026-12-18; supersedes affected public response field types in `D-003` while preserving `D-002`, `D-018`, and `D-023`)
- **Context:** Read-only inspection of `frontend/src/lib/api-client.ts` and `frontend/src/lib/types.ts` identified five strict runtime-validation mismatches between the frontend and the initial backend response field types. Resolving them on the backend without modifying `frontend/` or weakening backend evidence guarantees establishes a single synchronized public contract.
- **Decision:**
  1. **`quantity_status` enum:** Public `Ingredient.quantity_status` and `RecipeStep.quantity_status` use `Literal["observed", "spoken", "inferred", "not_observable"]`. Internal `GeneratedIngredientDraft`/`GeneratedStepDraft` preserve all 6 granular statuses (`spoken_explicit`, `andaaz_se_unquantified`, `swaad_anusaar_unquantified`, `approximate_unquantified`, `visual_only_unquantified`, `unknown`). `spoken_explicit` maps to `spoken`; all 5 unquantified internal statuses map to `not_observable` (never `observed`), with subject-specific `QUANTITY_NOTICE (...)` warnings preserving the exact semantic distinction.
  2. **Persisted vs. public `EvidenceFrame`:** Separate `PersistedEvidenceFrame(timestamp, image_url: str | None = None)` / `PersistedRecipe` (stored in SQLite with `image_url=null` per `D-018`) from public `EvidenceFrame(timestamp, image_url: str)` / `RecipeResponse`. `RecipeService.get_recipe()` includes only frames with genuine non-empty URLs (never fabricating URLs or emitting `image_url: null`), omitting unsigned frames in local mode or when an S3 object is missing and appending `EVIDENCE_FRAMES_UNAVAILABLE` warning.
  3. **Failed job `error` object:** `JobStatusResponse.error` is `ErrorDetail | None = None` (`{"code", "message"}`), populated from persisted `error_code` (falling back to `"VIDEO_PROCESSING_FAILED"` only when missing) and safe `error` message.
  4. **Silent/visual-only `original_speech`:** Public `RecipeStep.original_speech` is `str = ""` (`""` when silent/visual-only); internal `GeneratedStepDraft.original_speech` remains `str | None = None`, preserving `speech_confidence=null` and `SILENT_OR_EMPTY_TRANSCRIPT` warning.
  5. **Public `language` & `summary`:** `RecipeResponse.language` is a non-empty `str` preserving known BCP-47 codes and falling back to `"und"` only when undetermined; `RecipeResponse.summary` is `str = ""` when genuinely unavailable.
