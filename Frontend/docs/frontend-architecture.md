# Andaaz Se — Frontend Architecture

Audience: any developer (frontend or backend) who needs to understand how the Stage 1–5 frontend is put together, where each behaviour lives, and what should **not** be rewritten during Stage 6.

This document describes the code as it exists in this package. It does not propose changes to the API contract; see `docs/frontend-backend-contract.md` for the locked contract and `docs/stage-6-integration-guide.md` for integration requirements and open questions.

> **Status:** Stages 1–5 are complete against the mock API, fixtures, automated tests and a headless-browser QA pass. Stage 6 (real backend integration) is **pending**. Live backend processing, real signed video streaming and real evidence-frame retrieval have **not** been verified.

---

## 1. Overview and directory map

Andaaz Se is a single-page Next.js App Router application. Everything the user does — choosing a recording, uploading, watching processing, reading the recipe, playing the recording, seeking from steps or evidence frames — happens inside one client-side workspace. There is no routing between "upload" and "recipe": `HomeWorkspace` swaps which view it renders while keeping the selected `File`, its object URL, and the completed `Recipe` alive in memory.

```text
src/
├── app/
│   ├── layout.tsx           # Root HTML shell, Fraunces + Instrument Sans fonts, metadata, skip link
│   ├── page.tsx             # Server component: builds the static "How Andaaz Se works" section, renders HomeWorkspace
│   ├── globals.css          # Design tokens (CSS variables + Tailwind v4 @theme), editorial utility classes
│   └── icon.svg             # Handi favicon (route /icon.svg)
├── components/              # Presentation components (no API calls except UploadPanel through hooks)
│   ├── Header.tsx / Footer.tsx / BrandMark.tsx / SectionHeading.tsx / icons.tsx
│   ├── UploadPanel.tsx      # Selection UI, upload progress, processing status, error and completion states
│   ├── ProcessingStatus.tsx # Stage headline, progress bar, seven-stage timeline, transient poll warning
│   ├── ErrorState.tsx       # Error panel with kind-specific title and actions
│   ├── RecipeHeader.tsx     # Recipe title, summary, demo badge, preserve-another action
│   ├── IngredientList.tsx   # Ingredients with certainty labels
│   ├── RecipeStep.tsx       # One method step: speech, instruction, visual cue, timestamps, evidence
│   ├── VideoPlayer.tsx      # Native HTML5 player bound to the shared playback controller
│   └── VideoEvidence.tsx    # Per-step evidence frame gallery
├── features/
│   ├── upload/
│   │   ├── validate-video-file.ts      # video/* + non-empty + single-file check
│   │   ├── use-video-selection.ts      # Selected file + object URL ownership/revocation
│   │   ├── use-file-drop.ts            # Drag-and-drop with depth counter + page-level drop guard
│   │   ├── VideoPreview.tsx            # Local <video> preview + duration measurement + unplayable fallback
│   │   └── use-recipe-processing.ts    # RecipeProcessingController + useRecipeProcessing hook
│   └── recipe/
│       ├── HomeWorkspace.tsx           # Client coordinator: hero, upload panel, recipe view, reset
│       ├── RecipeView.tsx              # Recipe layout; owns the single playback controller
│       ├── RecipeWarnings.tsx          # Warnings with demo / uncertainty / note classification
│       ├── RecipeMeta.tsx              # Language, ingredient count, step count, source filename
│       ├── recipe-formatters.ts        # Language label, MM:SS formatting, range formatting, step sort, warning class
│       ├── quantity-display.ts         # Ingredient/step quantity certainty text and tone
│       ├── recipe-media-utils.ts       # Source resolution, URL safety, seek validity, active step, evidence prep
│       ├── use-video-playback.ts       # Shared playback controller
│       └── __tests__/                  # Stage 4–5 tests (7 test files + shared helper)
├── lib/
│   ├── types.ts             # Locked TypeScript API contract + JOB_STATUSES / JOB_STAGES / QUANTITY_STATUSES
│   ├── config.ts            # Public env parsing: base URL, mock mode, mock scenario, isMockMode
│   ├── api-client.ts        # Live backend transport, upload XHR+progress+abort, validators, ApiClientError
│   ├── mock-api.ts          # In-memory mock API, deterministic job sequence, fixtures
│   ├── api.ts               # Single façade that switches between mock and real API
│   ├── brand.ts             # Brand promise string
│   ├── format-file-size.ts  # Human-readable byte sizes
│   ├── format-time.ts       # Clock and spoken-duration formatters
│   └── __tests__/api.test.ts
└── mocks/                   # JSON fixtures used by mock mode and tests
    ├── upload-response.json
    ├── job-processing.json
    ├── job-completed.json
    ├── job-failed.json
    └── recipe-response.json
```

**Layering rule:** UI components and feature hooks call the API **only** through `@/lib/api` (`src/lib/api.ts`). They never call `fetch`, `XMLHttpRequest`, `api-client.ts` or `mock-api.ts` directly. The only exceptions are test files, which import `resetMockApiState` / `setMockUploadStepDelayMs` from `@/lib/mock-api` to make mock tests deterministic.

---

## 2. Runtime entry and top-level coordination

| File | Type | Responsibility |
| :--- | :--- | :--- |
| `src/app/layout.tsx` | Server component | Loads `Fraunces` (display, italic + `SOFT`, `WONK`, `opsz` axes) and `Instrument_Sans` via `next/font/google`, sets `<html lang="en">`, body theme classes, metadata (`Andaaz Se — Preserve your family's recipes`), theme colour `#f6efe3`, and a "Skip to content" link targeting `#main`. |
| `src/app/page.tsx` | Server component (`/`) | Defines the three static workflow steps and builds the server-rendered `#how-it-works` section, passed as `workflowSection` into `HomeWorkspace`. |
| `src/features/recipe/HomeWorkspace.tsx` | Client component | The single stateful coordinator. Renders `Header`, then either `RecipeView` or the hero + `UploadPanel` + `workflowSection`, then `Footer`. |

What `HomeWorkspace` owns:

- `useVideoSelection()` — selected `File`, preview `blob:` URL, validation error.
- `useRecipeProcessing(Boolean(videoSelection.selected))` — the processing controller/state.
- `viewingRecipe` — `false` until the user clicks "View your recipe" in the completed confirmation; when `true` and a recipe exists, `RecipeView` renders instead of the upload screen.
- `sourceDurationSeconds` — duration measured by the local preview during selection, passed to `RecipeView` so the player can show a duration/validate seeks before its own metadata arrives.
- `handleViewRecipe` — sets `viewingRecipe` and scrolls to top.
- `handlePreserveAnother` — leaves the recipe view, clears the measured duration, resets processing to idle, clears the selection (which revokes the object URL), and scrolls to top.
- `retainedSourceVideo` — passes the selected `File` name, its `previewUrl`, and the measured duration to `RecipeView`; the `File` and URL themselves stay owned by `useVideoSelection`.
- Demo labels: when `isMockMode` is true, `HomeWorkspace` and `UploadPanel` render "Demo mode · Simulated processing" (and `RecipeHeader` shows the badge via `isDemoMode`).

`Header` receives `onReturnToUpload` only while a recipe is being viewed, giving a second route back to the upload screen.

When `RecipeView` is shown, the upload screen (including `UploadPanel` and its preview `<video>`) is unmounted, but the hook state and object URL live on in `HomeWorkspace` and remain valid. `RecipeView` only reads them.

---

## 3. Upload selection and object URL lifecycle

### 3.1 Validation — `features/upload/validate-video-file.ts`

`validateVideoFiles(files)` is a deliberately minimal, client-side courtesy check. It checks, in order:

1. Empty selection → `"No file was selected. Please choose a video."`
2. More than one file → `"Please choose one recording at a time."`
3. `file.type` does not start with `"video/"` → rejects with a message naming the kind of file chosen.
4. `file.size === 0` → rejects as empty.

`ACCEPTED_VIDEO_TYPES = "video/*"` is passed to the hidden file input's `accept` attribute. **No maximum size, maximum duration or codec/container list is enforced** — those limits are not confirmed with the backend owner (see the integration guide, Section 11).

### 3.2 Selection and object URL ownership — `features/upload/use-video-selection.ts`

`useVideoSelection()` holds `{ selected: { file, previewUrl } | null, error: string | null }` and exposes `select`, `clear`, `dismissError`.

Object URL rules:

- `select(files)` validates first. Only on success does it call `URL.createObjectURL(file)`, revoke the **previous** URL (if any), store the new URL in a ref, and set `selected`. An invalid choice sets `error` and **never discards a valid file already selected**.
- `clear()` revokes the current URL, clears `selected` and `error`.
- On unmount, an effect cleanup revokes any remaining URL.
- `useVideoSelection` is the **only** code that creates or revokes the local video object URL. `VideoPreview`, `VideoPlayer`, `useVideoPlayback` and `RecipeView` never create or revoke URLs; they only read `previewUrl`.

The URL stays alive across the upload → processing → recipe transition because `useVideoSelection` lives in `HomeWorkspace`, and it is revoked only when the user removes/replaces the file, preserves another recording, or leaves the page.

### 3.3 Picker, drag-and-drop, replace and remove — `components/UploadPanel.tsx`, `features/upload/use-file-drop.ts`

- **Picker:** a hidden `<input type="file" accept="video/*">` is triggered by "Choose a video" / "Replace" / "Choose another video". The input value is reset after each change so re-picking the same file still fires `change`. While a run is busy (uploading/starting/queued/processing/loading recipe) the input and Replace/Remove buttons are disabled and drag-drop/picker handlers return early.
- **Drag-and-drop:** `useFileDrop(acceptFiles)` is attached to the panel root. A depth counter keeps `isDragging` stable while crossing child elements. While mounted, it installs window-level `dragover`/`drop` listeners that `preventDefault()` file drags, so dropping a file outside the target does not navigate the page away. An overlay ("Release to add this recording" / "Release to replace this recording") indicates the active drop zone.
- **Replace:** reopens the picker (or drops a new file); a valid new file is accepted via `select`, triggering `syncFilePresence(true)` on the processing controller; the previous object URL is revoked.
- **Remove:** calls `resetProcessing(false)`, `clear()` (revokes URL), clears local duration state, returns focus to "Choose a video", and announces "Recording removed. You can choose another video."
- **Accessibility:** focus moves to the file-name heading after a selection and to the choose button after removal/return to empty; a polite `aria-live` region announces selections, upload start, removals and retries; validation errors render in a `role="alert"` banner with a dismiss button.

### 3.4 Preview and duration — `features/upload/VideoPreview.tsx`

`VideoPreview` renders a native `<video controls playsInline preload="metadata" src={previewUrl}>` keyed by `previewUrl` so each file gets a fresh element and fresh failure state. On `loadedmetadata` it reports `duration` via `onDuration`, which `UploadPanel` stores together with the URL it belongs to (so a stale duration from a previous file is ignored) and forwards to `HomeWorkspace.onDurationMeasured`. On `error` it replaces the video with: "Your browser can't preview this video format, but the file is selected and ready." — the file remains selected and uploadable. The preview is shown during selection, upload and failures, and is hidden once processing completes.

---

## 4. API client architecture

### 4.1 Files and responsibilities

| Module | Responsibility |
| :--- | :--- |
| `src/lib/types.ts` | Canonical snake_case API types and `as const` tuples: `JOB_STATUSES` (`queued`, `processing`, `completed`, `failed`), `JOB_STAGES` (eight stages in order), `QUANTITY_STATUSES` (`observed`, `spoken`, `inferred`, `not_observable`). Also `UploadProgress`, `UploadVideoOptions`, `ApiError`, `EvidenceFrame`, `Ingredient`, `RecipeStep`, `Recipe`. |
| `src/lib/config.ts` | Public runtime config. `normalizeApiBaseUrl` validates `http:`/`https:` and strips trailing slashes; `resolveUseMockApi` / `getUseMockApi` resolves `NEXT_PUBLIC_USE_MOCK_API` (`"true"` → mock, `"false"` → real, otherwise mock unless `NODE_ENV === "production"`); `resolveMockScenario` / `getMockScenario` maps anything other than `failure` to `success`; `isMockMode` is a module-level boolean for UI badges. |
| `src/lib/api-client.ts` | Live transport. `request()` wraps `fetch`, maps network failures to `NETWORK_ERROR`, parses `{ error: { code, message } }` on non-2xx with `sanitizeServerMessage`, maps invalid 2xx JSON/shape to `MALFORMED_RESPONSE`. `uploadVideo` uses `XMLHttpRequest` when available (real upload `progress` events, `AbortSignal` → `xhr.abort()` → `UPLOAD_ABORTED`, never sets `Content-Type`, appends `FormData` field `"file"`), with a `fetch` fallback for non-browser test environments. Path IDs are `encodeURIComponent`-encoded. Also exports every `validate*` function and `ApiClientError`. |
| `src/lib/mock-api.ts` | In-memory mock. Deterministic upload ticks `[20, 55, 85, 100]` every 150 ms (abortable, `UPLOAD_ABORTED` on signal); health; `startProcessing` creates a job in a `Map`; each `getJob` advances a fixed sequence: success = `queued/uploading/5 → processing/transcribing/20 → processing/extracting_frames/35 → processing/visual_analysis/55 → processing/aligning/70 → processing/generating_recipe/85 → processing/validating/95 → completed/completed/100`; failure = `queued/uploading/5 → processing/transcribing/20 → failed/visual_analysis/45`. Unknown IDs raise `JOB_NOT_FOUND` / `RECIPE_NOT_FOUND`; `getRecipe` deep-clones and validates the fixture so callers cannot mutate shared state. Test helpers `resetMockApiState()` and `setMockUploadStepDelayMs(ms)` are exported here only. |
| `src/lib/api.ts` | The **single façade**. Re-exports `ApiClientError`, `isMockMode`, `getUseMockApi`, enums and types, and provides `getHealth`, `uploadVideo`, `startProcessing`, `getJob`, `getRecipe`. Each function checks `getUseMockApi()` at call time and delegates to `mockApi` or `realApi`. |

### 4.2 Error model

`ApiClientError` carries `code: string`, `message: string` (safe for users) and optional HTTP `status`. Codes produced by the frontend itself:

- `NETWORK_ERROR` — fetch/XHR could not reach the server or was blocked (e.g. CORS).
- `MALFORMED_RESPONSE` — 2xx body was not JSON or failed a validator.
- `HTTP_<status>` — non-2xx without a usable `{ error: { code, message } }` body.
- `UPLOAD_ABORTED` — upload cancelled by reset/remove/unmount (not surfaced as an error).
- Backend-provided codes from error bodies or a failed job's `error.code` are passed through unchanged.

`sanitizeServerMessage` keeps only the first line, rejects empty or >240-character messages, and replaces stack-trace/SQL-looking text (`Traceback`, `Exception`, `Error: …`, `at … (…)`, `SELECT … FROM`) with "The request could not be completed."

### 4.3 Validator strictness

Validators strip unknown extra fields (returning fresh objects) and reject missing required keys:

- `validateHealthResponse`: `{ status: "ok" }` exactly.
- `validateUploadResponse`: non-empty `video_id`, non-empty `filename`, `status === "uploaded"`.
- `validateProcessResponse`: non-empty `job_id`, non-empty `video_id`, `status === "queued"`.
- `validateJobResponse`: non-empty `job_id`; valid `status`; valid `stage`; finite `progress` in `[0, 100]`; `recipe_id` key present as string or `null`; `error` key present as `null` or `{ code, message }` (sanitised); completed jobs must have a non-empty `recipe_id`.
- `validateRecipe`: non-empty `recipe_id`, `title`, `language`; `summary` string (may be empty); optional `video_url` must be `undefined`, `null` or string; `ingredients`, `steps`, `warnings` arrays; each ingredient/step/frame validated as in the integration guide. Nullable inner keys must be present as `null`.

---

## 5. Mock and real API modes

| Aspect | Mock mode (`NEXT_PUBLIC_USE_MOCK_API=true`) | Live mode (`NEXT_PUBLIC_USE_MOCK_API=false`) |
| :--- | :--- | :--- |
| Selection, validation, preview, object URLs | Real browser behaviour — identical in both modes | Identical |
| Upload | Simulated progress ticks every 150 ms; no network request; returns a mock `video_id` | XHR `POST {base}/api/v1/videos` with multipart `file`, real byte progress, abortable |
| Start processing | In-memory job registration, returns `job_mock_gajar_halwa` or `job_mock_N` | `POST /api/v1/videos/{video_id}/process` |
| Job polling | Each `GET` advances the deterministic sequence above | `GET /api/v1/jobs/{job_id}` every 2500 ms |
| Recipe | Always `src/mocks/recipe-response.json` ("Dadi's Gajar Ka Halwa"), cloned and validated; `video_url: null`, every `evidence_frames: []` | Full recipe from `GET /api/v1/recipes/{recipe_id}` |
| Scenario switch | `NEXT_PUBLIC_MOCK_SCENARIO=failure` makes the job fail with `VIDEO_PROCESSING_FAILED` | n/a |
| UI badge | "Demo mode · Simulated processing" visible in upload, processing, completed and recipe header | Badge hidden |
| Playback | Retained local preview plays; mock step timestamps (12–18 s, 24–42 s, 55–78 s, 92–110 s) seek when within the selected clip's duration; steps beyond show the out-of-range notice | Local preview plays; `video_url` is fallback |

Selection mechanics are identical in both modes because `config.ts` resolves the mode from `NEXT_PUBLIC_*` values inlined by Next.js at build/dev-start.

---

## 6. Processing state machine

### 6.1 Controller vs hook — `features/upload/use-recipe-processing.ts`

`RecipeProcessingController` is a framework-agnostic class holding state, listeners, timers and an `AbortController`. `useRecipeProcessing(hasSelectedFile, options)` creates one controller (`useState` initialiser), subscribes on mount, calls `revive()` (so React Strict Mode double-effects do not leave it destroyed), and destroys it on unmount. Options: `pollIntervalMs` (default `2500`), `maxTransientPollRetries` (default `3`), `onRecipeReady(recipe)`.

Key state fields: `phase`, `uploadProgress`, `videoId`, `jobId`, `job` (latest `JobResponse`), `recipeId`, `recipe` (validated recipe), `error` (`ProcessingError | null`), `pollWarning` (non-fatal notice during transient retries).

### 6.2 Phases and transitions

```text
idle ──(file selected)──▶ selected ──(Preserve this recipe / start)──▶ uploading
                                 ▲                                         │ uploadVideo resolves
                                 │ reset / syncFilePresence                ▼
                                 │                                      starting
                                 │                                         │ startProcessing resolves
                                 │                                         ▼
                                 │                                      queued ◀─────────────┐
                                 │                                         │ poll: queued        │ poll: queued/processing
                                 │                                         ▼                     │ (schedule 2500 ms)
                                 │                                      processing ────────────┘
                                 │                                         │ poll: completed + recipe_id
                                 │                                         ▼
                                 │                                   loading_recipe
                                 │                                         │ getRecipe resolves
                                 │                                         ▼
                                 │                                     completed
                                 │
                                 └── failures at any step ──▶ failed (error.kind names the step)
```

- `uploading` — `uploadProgress` starts at `{ percent: 0, loaded: 0, total: file.size || null, indeterminate: false }` and is replaced by real XHR progress events (or mock ticks). Once upload resolves, `uploadProgress` is cleared so browser byte percentage is never mixed with backend progress.
- `starting` — upload response validated; `videoId` stored; `startProcessing(videoId)` in flight.
- `queued` — process response validated; `jobId` stored; first `getJob` is called **immediately** (no initial delay).
- `processing` — job status `processing`; latest `job` snapshot kept; next poll scheduled 2500 ms after the previous response is processed (`setTimeout`, never overlapping).
- `loading_recipe` — job reported `completed` with a non-empty `recipe_id`; `getRecipe` in flight.
- `completed` — recipe validated and stored; `onRecipeReady` fired; polling stopped.
- `failed` — error stored; polling stopped; the selected file and preview remain so the user can retry or choose another file.
- `idle` / `selected` — no run active. `syncFilePresence(hasFile)` and `reset(hasFile)` cancel any in-flight run and return to a clean state (`selected` or `idle`).

### 6.3 Run isolation, cancellation and lifecycle

- Every run gets a monotonically increasing `runId` token. `cancelInFlight()` increments `runId`, clears the poll timer, resets the consecutive-error counter, and aborts the `AbortController` (cancelling an in-flight upload). Any async result whose token no longer matches is ignored, so stale responses never mutate state or schedule timers.
- `start(file)` ignores duplicate calls while a phase is active.
- `reset(hasSelectedFile)` — used by Remove and by `HomeWorkspace.handlePreserveAnother`; aborts and returns to `selected`/`idle`.
- `syncFilePresence(present)` — used after a new file is selected; same cancellation guarantees.
- `destroy()` — called on unmount; aborts upload, clears timers, marks the controller destroyed and clears listeners.
- `revive()` — re-enables the controller after Strict Mode remount.

### 6.4 Polling, transient errors and recovery

- Poll interval 2500 ms, recursive `setTimeout`; first poll immediate after `startProcessing`.
- **Transient network errors:** only `ApiClientError` with `code === "NETWORK_ERROR"` during polling is retried. `consecutivePollErrors` increments; while it is below `maxTransientPollRetries` (3 — i.e. the first two failures), the controller sets `pollWarning = "Connection hiccup while checking processing status. Retrying automatically…"` and schedules another poll. On the **third consecutive** failure it clears timers and enters `failed` with `kind: "poll_network"`, code `"NETWORK_ERROR"`, message "We lost connection while checking your video's progress. Your recording may still be processing—resume checking status below." `resumePolling()` re-enters `queued`/`processing` (based on the last job status) and polls the existing `jobId` again without re-uploading. Any successful poll resets the counter to 0.
- **Non-network poll errors** (HTTP error status, `MALFORMED_RESPONSE`, etc.) fail immediately as `kind: "unexpected"` with no automatic retry.
- **`status: "failed"`** in a job snapshot → `kind: "backend_job"`; message/code come from `job.error`, falling back to `"Unable to process this video."` / `"VIDEO_PROCESSING_FAILED"`.
- **Completed without `recipe_id`** → `kind: "recipe_retrieval"`, code `"MISSING_RECIPE_ID"`, message "Processing finished, but no recipe reference was returned."
- **Recipe retrieval failure** → `kind: "recipe_retrieval"`; `recipeId` is kept; `retryRecipeRetrieval()` re-enters `loading_recipe` and calls `getRecipe(recipeId)` again without re-uploading.
- There is no overall polling timeout.

### 6.5 Error kinds and UI actions — `components/ErrorState.tsx`

| `error.kind` | Title | Primary action | Other actions |
| :--- | :--- | :--- | :--- |
| `upload` | Could not upload this recording | "Try uploading again" → re-runs the whole flow | Start over, Choose another video |
| `start_processing` | Could not start recipe processing | "Start over" (solid) | Choose another video |
| `poll_network` | Connection paused while checking progress | "Resume status check" → `resumePolling()` | Start over |
| `backend_job` | Unable to finish processing this recording | "Try again" → re-runs the whole flow | Start over, Choose another video |
| `recipe_retrieval` | Recipe is ready, but could not be loaded | "Retry loading recipe" → `retryRecipeRetrieval()` | Start over |
| `unexpected` | Something interrupted the process | "Start over" (solid) | Choose another video |

The error `code` (when present) is shown as a small monospace badge. "Start over" resets processing to `selected` (same file); "Choose another video" opens the picker.

### 6.6 Processing status UI — `components/ProcessingStatus.tsx`

Shown for phases `starting`, `queued`, `processing`, `loading_recipe`. It renders:

- An eyebrow (`Starting` / `Queued` / `Preserving` / `Loading recipe`) and optional demo badge.
- A headline and detail resolved from the phase and `job.stage` (e.g. `starting` → "Starting recipe preservation"; `loading_recipe` → "Your family recipe is ready" / "Loading your prepared recipe now."; `queued` with no job or `stage: "uploading"` → waiting/preparing copy; otherwise `STAGE_LABELS[job.stage]` with `STAGE_DESCRIPTIONS[job.stage]`).
- File name and percentage. Percentage comes only from a valid backend `job.progress` (0–100); it is rounded and capped at 99 until `job.status === "completed"`; `loading_recipe` shows the full timeline as done. No fabricated progress is displayed before a job snapshot arrives; the bar is indeterminate in that case.
- A seven-item timeline (`TIMELINE_STAGES` = `JOB_STAGES` without `completed`): stages before the current index are done (check icon), the current one is highlighted with `aria-current="step"`, later ones are muted. `loading_recipe` or `job.status === "completed"` marks all seven done.
- The transient `pollWarning`, when set.

`STAGE_LABELS` / `STAGE_DESCRIPTIONS` live in this file and are keyed by `JobStage | "queued"`.

---

## 7. Recipe view architecture

`RecipeView` (`features/recipe/RecipeView.tsx`) is a client component that receives the validated `Recipe` plus optional `sourceFileName`, `localPreviewUrl`, `sourceDurationSeconds`, `isDemoMode` and `onPreserveAnother` from `HomeWorkspace`. **It makes no backend calls.** It:

1. Sorts steps once with `useMemo(() => sortRecipeSteps(recipe.steps), [recipe.steps])` — ascending `step_number`, then `start_time`; the original array is not mutated.
2. Creates the single playback controller: `useVideoPlayback({ localPreviewUrl, backendVideoUrl: recipe.video_url ?? null, steps: orderedSteps, initialDurationSeconds: sourceDurationSeconds })`.
3. Computes `canWatchRecording = playback.source !== null && playback.playbackError === null`.
4. Renders the editorial layout.

### 7.1 Layout

- Root `<article aria-label={recipe.title} className="wrap py-10 sm:py-14 lg:py-16">`.
- Header block (`space-y-8`): `RecipeHeader` + `RecipeWarnings`.
- Body: `mt-10 flex flex-col gap-8 lg:mt-12 lg:grid lg:grid-cols-12 lg:gap-10`.
  - Left wrapper: `contents lg:col-span-5 lg:flex lg:flex-col lg:gap-6`. With `display: contents` on mobile/tablet, its children participate directly in the outer flex column, producing the mobile order **player (`order-1`) → method (`order-2`) → ingredients (`order-3`)**. At `lg+` the wrapper becomes a real 5-column flex column; the player is wrapped in `order-1 min-w-0 lg:sticky lg:top-24` so it stays in view while the method scrolls in the adjacent 7-column column, and ingredients sit beneath it (`order-3 min-w-0`).
  - Method: `<section aria-labelledby="steps-heading" className="order-2 min-w-0 lg:col-span-7">` with heading "Method", step count, an empty-state sentence when there are no steps ("No step-by-step instructions were returned for this recording yet."), or an `<ol>` of `RecipeStep`s keyed by `${step_number}-${start_time}`.
- Closing `<aside aria-label="Closing note">` with the brand promise and a "Preserve another recording" button when `onPreserveAnother` is provided.

This layout was verified in the browser at 1440, 1024, 768 and 390 px (see `docs/stage-5-qa/`).

### 7.2 Components

| Component | Key behaviour |
| :--- | :--- |
| `RecipeHeader` | Eyebrow "Preserved from a family recording", optional demo badge, optional "Preserve another recording" button, `<h1>` title, summary paragraph (only when non-blank), `RecipeMeta`. |
| `RecipeMeta` | Definition list showing formatted language, ingredient count, step count and source file name. Never fabricates times, servings, calories or region. |
| `RecipeWarnings` | Filters blank warnings; returns `null` when none. Classifies each warning (`classifyRecipeWarning`) as `demo` (matches demo/sample/static fixture/simulated), `uncertainty` (could not / not clear / not observable / uncertain / verify / estimat / approx / inferred / missing / unavailable) or `note`, with distinct styling, icon, and badge ("Demo notice" / "Check quantity" / "Note"). |
| `IngredientList` | Lists ingredients with name, optional amount, and certainty label from `resolveIngredientQuantity`. Shows an empty-state sentence when no ingredients were returned. |
| `RecipeStep` | Renders the step number, `formatRecordingTimestampRange` timestamp pill, optional "Watch this moment" button (only when `canWatch`, callback present and `start_time` formats), optional "Now playing" indicator, instruction, "Original words" blockquote (with `lang={languageCode}`; fallback "Original speech unavailable for this step." when blank), optional "What the recording appears to show" visual cue, `VideoEvidence`, and step quantity note. Active steps get `aria-current="step"` and a maroon tint + left inset bar. The Watch callback receives the **exact numeric `step.start_time`**. |

### 7.3 Quantity honesty — `features/recipe/quantity-display.ts`

- `resolveIngredientQuantity(ingredient)`:
  - If `quantity_status === "not_observable"` **or** quantity is missing/empty/non-positive (`null`, blank string, non-finite or `<= 0` number), returns no amount and `"Amount not clear from the recording."` (unavailable tone) — even if the payload inconsistently includes a quantity.
  - Otherwise formats `quantity` + optional `unit` and labels by status: `observed` → "Observed in recording" (reliable); `spoken` → "Mentioned by the cook" (reliable); `inferred` → "AI-inferred — please verify" (caution style); unknown status → unavailable.
- `resolveStepQuantityNote(status)`: `observed` → "Amounts observed in recording"; `spoken` → "Amounts mentioned by the cook"; `inferred` → "AI-inferred quantity — please verify"; `not_observable` → "Amount not clear from the recording."; unknown → `null`.

Certainty is always communicated with text and badge/border styling, never colour alone.

### 7.4 Recipe formatters — `features/recipe/recipe-formatters.ts`

- `formatRecipeLanguage(code)` — maps known base codes (`hi`, `pa`, `mr`, `gu`, `bn`, `ta`, `te`, `kn`, `ml`, `ur`, `en`) to English names, then tries `Intl.DisplayNames(["en"], { type: "language" })`, falling back to "Family kitchen language" for blank/`und`/`unknown` and "Spoken language in recording" for malformed tags.
- `formatRecordingTimestamp(totalSeconds)` — `null` for non-finite/negative; rounds to the nearest whole second; returns `MM:SS`, or `H:MM:SS` at one hour or more.
- `formatRecordingTimestampRange(start, end)` — `{ label, spoken }` e.g. `In recording · 00:12–00:18` / `In recording from 12 seconds to 18 seconds`. If the end is invalid, earlier than the start, or rounds to the same clock as the start, only the start marker is returned (`In recording · 00:12`). Returns `null` when the start is invalid.
- `sortRecipeSteps(steps)` — copy + sort by `step_number`, then `start_time`.
- `classifyRecipeWarning(warning)` — described above.

---

## 8. Video playback controller

### 8.1 Media utilities — `features/recipe/recipe-media-utils.ts`

- `isSafeMediaUrl(raw)` — trims; accepts root-relative paths starting with `/` but not `//`, `blob:`, `data:image/`, or absolute `http:`/`https:` URLs; rejects everything else. URLs are used verbatim apart from trimming — never signed, rewritten, appended to, decoded or logged.
- `resolveInitialVideoSource(localPreviewUrl, backendVideoUrl)` — returns `{ kind: "local", url }` if the local URL is safe, else `{ kind: "backend", url }` if `video_url` is safe, else `null`.
- `getFallbackVideoSource(currentKind, currentUrl, backendVideoUrl, hasTriedFallback)` — returns `{ kind: "backend", url }` only when the current source is `local`, a fallback has not already been tried, `video_url` is safe, and its trimmed value differs from the current URL; otherwise `null`. This enforces a single, one-way fallback.
- `isValidSeekTimestamp(seconds)` — `typeof === "number"`, finite, `>= 0`.
- `findActiveStepNumber(steps, currentTime)` — see Section 9.
- `prepareEvidenceFrames(frames)` — see Section 10.

### 8.2 Controller — `features/recipe/use-video-playback.ts`

`useVideoPlayback` is the single source of truth for media state shared by `VideoPlayer`, `RecipeStep` and `VideoEvidence` (via props threaded by `RecipeView`). It returns refs (`videoRef`, `playerContainerRef`), derived state (`source`, `isLoading`, `isReady`, `isPlaying`, `currentTime`, `duration`, `playbackError`, `statusNotice`, `activeStepNumber`, `pendingSeek`), actions (`seekAndPlay`, `clearNotice`) and event `handlers`. It never creates or revokes object URLs.

**Source resolution and fallback**

- `baseSource` is memoised from `resolveInitialVideoSource(localPreviewUrl, backendVideoUrl)`; `baseKey` is `${kind}:${url}` or `"none"`.
- A `fallback` state `{ baseKey, source }` is considered active only while its `baseKey` matches the current `baseKey` (so if props change, stale fallback state is ignored). `source = fallbackActive ? fallback.source : baseSource`.
- `activeKey = baseKey|initial` or `baseKey|fallback:<kind>:<url>`.

**Source-keyed render state**

All mutable media UI state (`MediaUiState`: `isLoading`, `isReady`, `isPlaying`, `currentTime`, `duration`, `playbackError`, `statusNotice`, `pendingSeek`, `activeStepNumber`) is stored together with the `key` it belongs to. If the current `activeKey` differs from the stored key, a fresh default state is **derived during render** (`createMediaUiState`) rather than mutated in an effect — so loading/error/pending-seek state from a previous source can never leak into the new player. `patch(updater)` drops updates whose `activeKey` no longer matches the current render's key (`activeKeyRef`).

**Pending seeks**

`pendingSeekRef` holds at most one `{ key, seconds }`. If `seekAndPlay` is called before the `<video>` has metadata (`!video || video.readyState < 1`), the target is stored with the current `activeKey`, `pendingSeek` is reflected in state, and `VideoPlayer` shows "Loading recording to jump to MM:SS…". `onLoadedMetadata` applies it only if its key still matches; a source change or an error clears it.

**`seekAndPlay(seconds)` flow**

1. Invalid timestamp → notice "That recording timestamp is unavailable or invalid." (no scroll/seek).
2. No source or `playbackError` set → notice "The original recording cannot be played right now." (normally unreachable because Watch buttons are hidden, but defensive).
3. Scrolls `playerContainerRef` into view with `scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" })`.
4. If metadata is not ready → queue pending seek and return (above).
5. Otherwise `applyValidatedSeek(video, seconds)`:
   - Re-validates timestamp.
   - Determines `mediaDuration = normaliseDuration(video.duration) ?? normaliseDuration(ui.duration)` (positive finite only). If a duration is known and `seconds > duration` → **no seek**, notice `Timestamp MM:SS is past the end of this recording (MM:SS).` (targets exactly equal to duration are allowed).
   - Sets `video.currentTime = seconds` (exact number, no rounding), computes `findActiveStepNumber(steps, seconds)`, clears the notice and pending seek, updates `currentTime`/`activeStepNumber`, then calls `attemptPlay(video, seconds)`.
6. `attemptPlay` calls `video.play()`. A synchronous throw or a rejected promise (browser autoplay policy) leaves the video positioned at the timestamp and sets the notice `Positioned at MM:SS. Press play to continue.`; a successful play clears only a "Positioned at …" notice (never an out-of-range/other notice).

**Event handlers**

| Handler | Behaviour |
| :--- | :--- |
| `onLoadedMetadata` | Sets `isReady: true`, `isLoading: false`, clears `playbackError`/`pendingSeek`, updates `duration` from `video.duration` when positive/finite; applies a matching queued seek. |
| `onLoadedData` / `onCanPlay` | Mark ready / not loading (idempotent). |
| `onTimeUpdate` | `syncTimeFromVideo(false)` — throttled: only updates state when the rounded whole second or the active step changes (timeupdate fires ~4×/s). |
| `onSeeking` / `onSeeked` | `syncTimeFromVideo(true)` — forced exact time + active step update (covers native-control scrubbing). |
| `onPlay` | `isPlaying: true`, clears any notice. |
| `onPause` | `isPlaying: false` when it was playing. |
| `onEnded` | `isPlaying: false`; syncs `currentTime` and active step from `video.currentTime` (keeps the final step highlighted via the inclusive `end_time` rule). |
| `onError` | Clears pending seek. Asks `getFallbackVideoSource(...)`; if a fallback exists, switches to `{ baseKey, source: backend }` once. Otherwise sets `playbackError` to the backend-URL message ("This recording could not be played. The video link may be unavailable or may have expired. The recipe steps and the cook's words remain available below.") when the failing source was `backend`, or "Your browser could not play this recording. The recipe steps and the cook's words remain available below." when it was `local`. Sets `isPlaying: false`, `isLoading: false`, `isReady: false`. |

All handlers and async play callbacks are guarded by `mountedRef` so nothing updates state after unmount.

### 8.3 Player component — `components/VideoPlayer.tsx`

- `<section ref={playerContainerRef} aria-labelledby="original-recording-heading">` with heading "Original recording", optional file name, and current/duration clock (`MM:SS / MM:SS`, `aria-label="Playback position …"`) when available.
- **Unavailable state** (`!source || playbackError`): a `role="status"` panel, titled "Original recording unavailable" (no source) or "Recording playback unavailable" (error), with the explanation text from the controller or the session-unavailable message: "The original video is not available in this session. You can still follow every step, the visual evidence, and the cook's words below." No `<video>` element is rendered.
- **Available state:** native `<video key={source.url} src={source.url} controls playsInline preload="metadata" aria-label="Original cooking recording for {title}" aria-describedby="original-recording-description">` with all handlers spread. No `poster`, no `autoPlay`, no `crossOrigin`, no `<track>`; the description is an sr-only paragraph explaining the built-in controls. `key={source.url}` remounts the element when the source (including fallback) changes.
- Loading strip (`role="status" aria-live="polite"`) while `isLoading && !isReady`: "Loading recording metadata…" or "Loading recording to jump to MM:SS…".
- Dismissible notice banner (`role="status" aria-live="polite"`) whenever `statusNotice` is set, with a close button labelled "Dismiss playback notice" calling `clearNotice`.

---

## 9. Active-step synchronisation

`findActiveStepNumber(steps, currentTime)` in `recipe-media-utils.ts` decides which step (if any) is "Now playing". `RecipeView` passes `orderedSteps` (already sorted by `step_number`, then `start_time`).

Rules:

1. Non-finite or negative `currentTime` → `null`.
2. An interval is valid when both `start_time` and `end_time` are finite, non-negative numbers and `start_time <= end_time`. Invalid intervals are ignored for highlighting.
3. **Pass 1 — half-open `[start_time, end_time)`:** the first valid step in sorted order with `start_time <= currentTime < end_time` is returned. At a shared boundary (step 1 ends at 18.0, step 2 starts at 18.0) this highlights the later step.
4. **Pass 2 — inclusive `end_time`:** if pass 1 matched nothing, the first valid step with `currentTime === end_time` is returned. This keeps the last step highlighted at the very end of the recording or at the end of a step that is followed by a gap.
5. Otherwise `null` — gaps between steps, before the first step, or outside all intervals highlight nothing; no arbitrary step is highlighted.
6. If intervals overlap, the earliest step in sorted order wins.

How `activeStepNumber` is kept in sync:

- Step/evidence seek: computed immediately in `applyValidatedSeek` from the exact target timestamp.
- Native playback: `onTimeUpdate` calls `syncTimeFromVideo(false)`, which recomputes on every `timeupdate` but only commits state when `Math.round(prev.currentTime) !== Math.round(time)` or the active step changed — limiting re-renders to roughly once per displayed second or boundary crossing.
- Manual scrubbing via native controls: `onSeeking`/`onSeeked` call `syncTimeFromVideo(true)` to commit exact time and step immediately.
- `onEnded`: recomputes from the final `video.currentTime`.

`RecipeStep` receives `isActive={playback.activeStepNumber === step.step_number}` and sets `aria-current="step"` on the `<li>`, adds the highlight background/inset bar, and renders the "Now playing" label. `VideoEvidence` receives `canSeek={showWatchAction}` — so evidence Watch buttons are only present when the step's own Watch button is present (`canWatchRecording` true and a valid `start_time`).

---

## 10. Visual evidence gallery

`VideoEvidence` (`components/VideoEvidence.tsx`), rendered inside every `RecipeStep` with `frames={step.evidence_frames ?? []}`.

- **Heading:** `<h3>` "Visual evidence".
- **Preparation:** `prepareEvidenceFrames(frames)` returns a new array; it does not mutate the recipe:
  1. Drop non-object entries, frames whose `timestamp` fails `isValidSeekTimestamp` (non-number, non-finite, negative), and frames whose `image_url` fails `isSafeMediaUrl` (so empty strings and `javascript:` etc. are dropped; `http:`, `https:`, root-relative non-`//`, `blob:` and `data:image/` pass). Valid URLs are trimmed.
  2. Sort ascending by `timestamp`.
  3. De-duplicate by `image_url`, keeping the **earliest** timestamp for each URL.
- **Empty states:** if the prepared list is empty, it shows "No visual evidence frames were returned for this step." when the raw array was empty, or "No displayable visual evidence frames were returned for this step." when frames were returned but none were valid/displayable.
- **List layout:** `<ul aria-label="Visual evidence for step N">` with `relative flex gap-3 overflow-x-auto overscroll-x-contain pb-1.5 sm:grid sm:grid-cols-2 sm:overflow-visible sm:pb-0 md:grid-cols-3 lg:grid-cols-2 xl:grid-cols-3`. On mobile it is a horizontal scroll strip of fixed-width cards (`w-48 shrink-0`); from `sm` up it is a responsive grid (`sm` 2, `md` 3, `lg` 2, `xl` 3 columns). The `relative` on the list contains absolutely positioned sr-only labels inside cards so the mobile strip never widens the document scroll width.
- **Per-frame card:** keyed by `${timestamp}-${image_url}`; a 16:9 (`aspect-video`) area with `object-contain`; footer row with the rounded `MM:SS` clock (prefixed for screen readers with "Evidence frame at") and, when `canSeek && onWatchTimestamp`, a "Watch at MM:SS" button whose accessible name is `Watch step {N} evidence at {clock} in the original recording` and which calls `onWatchTimestamp(frame.timestamp)` with the exact numeric timestamp.
- **Image loading:** plain `<img>` (ESLint `@next/next/no-img-element` disabled for that line) with `src={frame.image_url}`, descriptive alt `Evidence frame from the original recording at {clock} for step {N}`, `loading="lazy"`, `decoding="async"`. No `crossOrigin`, no `referrerPolicy`, no rewriting of the URL.
- **Failure handling:** `failedUrls` is a `Set<string>` of image URLs that failed. `onError` adds the URL; a ref callback also checks `node.complete && node.naturalWidth === 0` to catch images that failed before React attached the handler (e.g. during hydration) and marks them failed. A failed frame is replaced by a fallback panel with a video icon and "This evidence image is currently unavailable." — the frame's timestamp and its Watch button remain. There are no retries and no impact on other frames, the step, or the recipe.

---

## 11. Failure and fallback behaviour (summary)

| Situation | Behaviour | Where |
| :--- | :--- | :--- |
| Non-video / empty / multi-file selection | Inline `role="alert"` in `UploadPanel`; previous valid selection (if any) is kept | `validate-video-file.ts`, `use-video-selection.ts` |
| Browser cannot preview selected file | Preview area shows "Your browser can't preview this video format, but the file is selected and ready." Upload still possible | `VideoPreview.tsx` |
| Upload HTTP/network error | `ErrorState` kind `upload`; "Try uploading again" restarts the run; file and preview retained | `use-recipe-processing.ts`, `ErrorState.tsx` |
| Upload aborted by remove/reset/unmount | `UPLOAD_ABORTED` swallowed by stale-run check; UI resets cleanly | `RecipeProcessingController` |
| Start-processing failure | `ErrorState` kind `start_processing`; "Start over" returns to selected with the same file | same |
| Poll network hiccup (1st/2nd consecutive) | Non-fatal `pollWarning` notice inside `ProcessingStatus`; automatic re-poll after 2500 ms | `ProcessingStatus.tsx` |
| Poll network failure (3rd consecutive) | `ErrorState` kind `poll_network`; "Resume status check" re-polls the existing job | `use-recipe-processing.ts` |
| Poll non-network error (HTTP / malformed) | `ErrorState` kind `unexpected`; no automatic retry | same |
| Job reports `failed` | `ErrorState` kind `backend_job` with backend `error.message` / `error.code` (or defaults) | same |
| Job completes without `recipe_id` | `ErrorState` kind `recipe_retrieval` with `MISSING_RECIPE_ID` | same |
| Recipe fetch/validation fails | `ErrorState` kind `recipe_retrieval`; "Retry loading recipe" retries only `GET /recipes/{id}` | same |
| Recipe has no steps / no ingredients / no warnings | Honest empty-state sentences / sections omitted | `RecipeView`, `IngredientList`, `RecipeWarnings` |
| No playable video (no local URL and no valid `video_url`) | Player shows "Original recording unavailable" panel; all Watch buttons (steps and evidence) hidden; recipe remains fully readable | `VideoPlayer.tsx`, `use-video-playback.ts` |
| Local preview fails to play (`onError`) | One-way fallback to a safe, distinct `video_url` if present; otherwise error panel "Your browser could not play this recording…" | `use-video-playback.ts` |
| Backend `video_url` fails to play | Error panel "Recording playback unavailable" with expiry/unavailable explanation; no retry loop; recipe readable; Watch buttons hidden | same |
| Seek with invalid timestamp | Notice "That recording timestamp is unavailable or invalid." | same |
| Seek past known media duration | No seek; notice `Timestamp MM:SS is past the end of this recording (MM:SS).` | same |
| Autoplay/play policy blocks `video.play()` | Video stays positioned; notice `Positioned at MM:SS. Press play to continue.` | same |
| No source or playback error when seeking | Notice "The original recording cannot be played right now." (defensive) | same |
| Evidence image broken/expired | Per-image fallback "This evidence image is currently unavailable."; timestamp and Watch button remain; other images unaffected | `VideoEvidence.tsx` |
| Evidence frames missing / all invalid | Honest empty-state sentence in the gallery | `VideoEvidence.tsx` |
| Demo mode | "Demo mode · Simulated processing" badges in upload, processing, completed and recipe header | `HomeWorkspace`, `UploadPanel`, `ProcessingStatus`, `RecipeHeader` |

---

## 12. What is already implemented — do not rewrite unnecessarily

Stages 1–5 are complete and covered by tests and browser QA. **Stage 6 is an integration exercise, not a frontend rebuild.** Expected Stage 6 work is backend implementation, CORS/signed-URL configuration, environment switching (`NEXT_PUBLIC_USE_MOCK_API=false`), manual verification against the live backend, and any targeted fixes for real-world mismatches discovered during that verification.

Do **not** rewrite without a concrete, verified reason:

- **Selection & preview:** `validate-video-file.ts`, `use-video-selection.ts`, `use-file-drop.ts`, `VideoPreview.tsx`. Object URL creation/revocation and focus/announcement handling are deliberate and tested.
- **API layer:** `types.ts` (locked snake_case contract), `config.ts`, `api-client.ts` (XHR upload progress/abort, validators, error sanitisation), `mock-api.ts` (deterministic fixtures for tests/UI development), `api.ts` (single switch point). Components must keep importing only `@/lib/api`.
- **Processing controller & UI:** `RecipeProcessingController` / `useRecipeProcessing` (run tokens, abort, 2500 ms polling, transient network tolerance, resume, recipe retry, Strict Mode handling) and `ProcessingStatus.tsx` / `ErrorState.tsx`.
- **Workspace coordination:** `HomeWorkspace.tsx` (view switching, retained `File`/object URL/duration, reset), `page.tsx` workflow section, `Header`/`Footer`.
- **Recipe presentation:** `RecipeView.tsx`, `RecipeHeader.tsx`, `RecipeMeta.tsx`, `RecipeWarnings.tsx`, `IngredientList.tsx`, `RecipeStep.tsx`, `recipe-formatters.ts`, `quantity-display.ts` — including the responsive `contents`/grid/sticky layout and the quantity-honesty rules.
- **Playback & evidence:** `recipe-media-utils.ts`, `use-video-playback.ts`, `VideoPlayer.tsx`, `VideoEvidence.tsx` — including single-attempt local→backend fallback, per-source-keyed state, pending seek queue, exact-timestamp seeking, active-step rules, notice copy, and evidence filtering/sorting/dedupe/fallback.
- **Tests:** the 9 Vitest files and shared test helper (see Section 13).

If the contract itself changes (new field, renamed field, new status), update in one coordinated change: `docs/frontend-backend-contract.md`, `src/lib/types.ts`, the relevant validator in `src/lib/api-client.ts`, the mock fixtures/mock API if applicable, and the tests. Do not change the contract silently inside a component.

If a new UI feature is needed later, prefer extending existing props/utilities over duplicating playback state, URL handling, quantity rules or formatters.

---

## 13. Test map

Run with `npm run test` (Vitest, jsdom). 9 test files, 98 tests:

| Test file | Tests | Covers |
| :--- | ---: | :--- |
| `src/lib/__tests__/api.test.ts` | 15 | Config normalisation, mock/real switch, endpoint paths, validation, error mapping/sanitisation, upload field name |
| `src/features/upload/__tests__/recipe-processing.test.ts` | 8 | Validation, upload → start → polling → recipe, transient poll retries, resume, recipe retry, failure kinds, abort/reset |
| `src/features/recipe/__tests__/recipe-components.test.tsx` | 14 | `RecipeHeader`, `RecipeMeta`, `RecipeWarnings`, `IngredientList`, `RecipeStep`, quantity/format helpers |
| `src/features/recipe/__tests__/recipe-integration.test.tsx` | 5 | `HomeWorkspace` + `UploadPanel` mock flow to `RecipeView`, reset, retained source video |
| `src/features/recipe/__tests__/recipe-media-integration.test.tsx` | 5 | `RecipeView` with playback + evidence integration and fallback paths |
| `src/features/recipe/__tests__/recipe-media-utils.test.ts` | 16 | URL safety, source resolution/fallback, seek validity, active-step rules, evidence preparation |
| `src/features/recipe/__tests__/video-evidence.test.tsx` | 14 | Gallery sorting/dedupe/fallback, invalid/empty states, watch buttons |
| `src/features/recipe/__tests__/video-playback-seeking.test.tsx` | 12 | Exact seeking, pending seek, out-of-range/invalid notices, autoplay block, source-keyed reset, fallback |
| `src/features/recipe/__tests__/video-player.test.tsx` | 9 | Player rendering, unavailable/error states, controls, notices, handlers |

`src/features/recipe/__tests__/video-test-helpers.tsx` is a shared helper, not a test file.

**QA evidence:** `docs/stage-5-qa/01–26` are browser screenshots. `01–17` show the real upload → mock processing → recipe journey at 1440/1024/768/390 px. `18–26` show the evidence gallery, broken-image fallback, empty/invalid states, frame seeking, responsive layouts, no-video mode, local→backend fallback and backend-failure state; they were captured using a temporary synthetic QA-only harness (synthetic SVG frames labelled as test data) that was deleted and is **not** part of this package. Some screenshots show the dev-only Next.js "N" indicator. No real backend evidence frames exist yet.

---

## 14. Known limitations and unverified areas

- **Stage 6 not started:** no live backend call has been verified. Real processing, signed `video_url` streaming and real `evidence_frames` retrieval are unverified.
- **Mock fixture has `video_url: null` and empty `evidence_frames`**; real media enrichment requires backend data.
- **No signed-URL refresh:** expired `video_url` or evidence image URLs surface as playback/image fallback; nothing re-requests fresh URLs.
- **No authentication or user accounts** in the contract or frontend.
- **No overall polling timeout** and no server-side job-cancel request on reset/unmount.
- **Client-side validation is preliminary:** only `video/*`, non-empty, one file; size/duration/codec limits are unconfirmed.
- **Playback depends on browser codec support:** unsupported local files fall back to `video_url` once, then to the error panel.
- **Recipe view state is in memory only:** no URL route, persistence, reload/share view or history entry exists; reloading returns to the landing/upload screen.
- **`public/` is empty** and is omitted from this package.
