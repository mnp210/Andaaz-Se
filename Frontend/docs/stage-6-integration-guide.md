# Stage 6 — Backend Integration Guide

Audience: the backend developer implementing the Andaaz Se API and connecting it to this frontend.

**Source of truth:** `docs/frontend-backend-contract.md` (the locked HTTP contract) together with the actual frontend code in `src/lib/api-client.ts`, `src/lib/config.ts`, `src/lib/types.ts`, `src/features/upload/use-recipe-processing.ts` and `src/features/recipe/use-video-playback.ts`. Everything below describes what this frontend actually sends, expects and does. Items that are not defined by the contract or code are explicitly marked **Needs confirmation**.

> **Integration status:** Stage 6 is **PENDING**. Live backend processing, real signed video streaming and real evidence-frame retrieval have **not** been verified against a running backend. The frontend has only been verified against its mock API, fixtures and automated tests.

---

## 1. Turning on live mode

The frontend selects mock or real API through `src/lib/api.ts` using `NEXT_PUBLIC_USE_MOCK_API` (`src/lib/config.ts`):

| Variable | Live-mode value | Notes |
| :--- | :--- | :--- |
| `NEXT_PUBLIC_API_BASE_URL` | e.g. `http://localhost:8000` | Must be `http://` or `https://`. Trailing slashes are stripped. A base path (e.g. `https://api.example.com/v1`) is kept and endpoint paths are appended to it. |
| `NEXT_PUBLIC_USE_MOCK_API` | `false` | `false` routes every call in `src/lib/api.ts` to `src/lib/api-client.ts`. Any value other than `true`/`false` falls back to the default (mock in development, real in production). |

`NEXT_PUBLIC_*` variables are read by Next.js at dev-server start / build time. Restart `npm run dev` or rebuild after changing them. No component changes are needed to switch to the live backend.

The API base URL is joined with paths such as `/api/v1/health`; `video_id`, `job_id` and `recipe_id` path segments are URL-encoded with `encodeURIComponent` before being inserted.

No authentication headers, API keys or cookies are sent by the frontend (see [CORS](#8-cors-requirements)).

---

## 2. Endpoint overview

| # | Method & path | Called by frontend when | Documented success |
| :--- | :--- | :--- | :--- |
| 1 | `GET /api/v1/health` | Available via `getHealth()`; **not called by any UI screen** (tests only) | `200` `{ "status": "ok" }` |
| 2 | `POST /api/v1/videos` | User clicks "Preserve this recipe" | `200` / `201` upload response |
| 3 | `POST /api/v1/videos/{video_id}/process` | Immediately after upload response is validated | `200` / `202` process response |
| 4 | `GET /api/v1/jobs/{job_id}` | Immediately after process response, then every ~2.5 s until terminal status | `200` job response |
| 5 | `GET /api/v1/recipes/{recipe_id}` | Once a job reports `status: "completed"` with a `recipe_id` | `200` recipe response |

All request and response bodies are JSON except the multipart upload request. Response field names are snake_case and case-sensitive.

---

## 3. Endpoint details and frontend validation

The frontend performs strict runtime validation (`src/lib/api-client.ts`). A 2xx response that fails validation raises `ApiClientError` with code `MALFORMED_RESPONSE` and shows an error state in the UI. Unknown extra fields in responses are ignored (stripped by the validators).

### 3.1 `GET /api/v1/health`

- Optional connectivity check.
- **Success `200`:**

```json
{ "status": "ok" }
```

- **Validation:** body must be a JSON object whose `status` is exactly `"ok"`. Any other status value or shape → `MALFORMED_RESPONSE`.
- The current UI does not call this endpoint itself. It is exposed through `src/lib/api.ts` (`getHealth()`) for tests, tooling or future screens.

### 3.2 `POST /api/v1/videos`

- **Request:** `multipart/form-data` with exactly one part:
  - field name: **`file`** (exact, lowercase)
  - value: the raw browser `File` object selected by the user
- **Headers:** the frontend does **not** set `Content-Type`; the browser generates the multipart boundary. No `Authorization` or custom headers are sent.
- **Transport:** in browsers the upload uses `XMLHttpRequest` (so real upload progress events are available) and supports abort via `AbortController` (triggered by reset, remove/replace, or unmount). A `fetch` fallback exists for non-browser test environments.
- **Success `200` or `201`:**

```json
{
  "video_id": "vid_123",
  "filename": "dadi_gajar_halwa.mp4",
  "status": "uploaded"
}
```

- **Validation:** `video_id` non-empty string; `filename` non-empty string; `status` exactly `"uploaded"`.
  - The UI displays the locally selected file name, not the returned `filename`, but the field is still required and must be a non-empty string (echo the stored or original filename).
- **Progress:** upload progress percentages come from the browser's XHR upload events, not from the backend. If `lengthComputable` is false, the UI shows an indeterminate bar.
- **Errors:** any non-2xx response is handled as described in [Section 7](#7-error-response-behaviour). Network failure → `NETWORK_ERROR`. Abort → `UPLOAD_ABORTED` (not shown as an error because the run was cancelled).
- **Backend-side validation the frontend cannot do for you:** file size limit, duration limit, accepted containers/codecs. These limits are **not confirmed** (see [Section 11](#11-open-questions--needs-confirmation)); if you reject a file, return a non-2xx with the standard error shape and a safe `message` the user can understand.

### 3.3 `POST /api/v1/videos/{video_id}/process`

- **Path parameter:** `video_id` (URL-encoded by the frontend).
- **Request body / headers:** the frontend sends **no request body and no `Content-Type` header** (plain `POST`). **Needs confirmation:** backend should accept an empty POST body (the mock and contract assume this).
- **Success `200` or `202`:**

```json
{
  "job_id": "job_123",
  "video_id": "vid_123",
  "status": "queued"
}
```

- **Validation:** `job_id` non-empty string; `video_id` non-empty string; `status` exactly `"queued"`.
- Processing should begin asynchronously: the frontend starts polling `GET /api/v1/jobs/{job_id}` immediately after this response.

### 3.4 `GET /api/v1/jobs/{job_id}`

- **Path parameter:** `job_id` (URL-encoded).
- **Success `200`:** a job snapshot. Examples from the contract:

```json
{
  "job_id": "job_123",
  "status": "processing",
  "stage": "visual_analysis",
  "progress": 65,
  "recipe_id": null,
  "error": null
}
```

```json
{
  "job_id": "job_123",
  "status": "completed",
  "stage": "completed",
  "progress": 100,
  "recipe_id": "recipe_123",
  "error": null
}
```

```json
{
  "job_id": "job_123",
  "status": "failed",
  "stage": "visual_analysis",
  "progress": 45,
  "recipe_id": null,
  "error": {
    "code": "VIDEO_PROCESSING_FAILED",
    "message": "Unable to process this video."
  }
}
```

- **Validation rules applied by the frontend (all keys must be present):**

| Field | Type | Rules |
| :--- | :--- | :--- |
| `job_id` | string | non-empty |
| `status` | string | one of `queued`, `processing`, `completed`, `failed` |
| `stage` | string | one of `uploading`, `transcribing`, `extracting_frames`, `visual_analysis`, `aligning`, `generating_recipe`, `validating`, `completed`. Must be a valid stage value in **every** status, including `queued` (the mock uses `"uploading"` while queued). |
| `progress` | number | finite number between `0` and `100` inclusive. Fractional values are accepted; the UI displays `Math.round(progress)` and caps non-completed jobs at 99. |
| `recipe_id` | string \| null | key must be present. When `status === "completed"` it must be a non-empty string. |
| `error` | object \| null | key must be present. Must be `null` or `{ "code": non-empty string, "message": non-empty string }`. An error object while `status` is not `failed` is accepted but not expected. |

- **`status: "failed"`:** `error` should be populated. If `error` is `null`, the UI falls back to code `VIDEO_PROCESSING_FAILED` and message "Unable to process this video." The `message` is passed through client-side sanitisation: only the first line is kept, it must be at most 240 characters, and stack-trace-like text (`Traceback`, `Exception`, `Error: …`, `at … (…)`, SQL `SELECT … FROM`) is replaced with the generic "The request could not be completed." Write user-safe messages from the backend.
- **Statuses `queued` / `processing`:** `recipe_id` and `error` should be `null`; the frontend keeps polling.
- **Missing/omitted `recipe_id` or `error` keys are rejected** as `MALFORMED_RESPONSE` — send explicit `null`.

#### Polling behaviour (implemented in `src/features/upload/use-recipe-processing.ts`)

- Default poll interval: **2500 ms** (`DEFAULT_POLL_INTERVAL_MS`), which sits inside the contract's "every 2–4 seconds".
- The first poll happens **immediately** after `POST …/process` succeeds; there is no initial delay. Each following poll is scheduled 2500 ms **after the previous response is processed** (recursive `setTimeout`, not `setInterval`), so polls never overlap.
- Polling stops **immediately** on `completed`, on `failed`, on reset/remove/replace, and on unmount (timers cleared, in-flight work ignored through a run token).
- On `completed`: the frontend requires a non-empty `recipe_id` and immediately calls `GET /api/v1/recipes/{recipe_id}`. If `recipe_id` is missing it fails with code `MISSING_RECIPE_ID` ("Processing finished, but no recipe reference was returned.").
- On `failed`: polling stops and the error state shows `error.message` and `error.code` (or the fallbacks above). "Try again" restarts the whole flow (new upload + new job); "Start over" returns to the selected-file state.
- **Transient network errors:** only `NETWORK_ERROR` (the request never got an HTTP response) is treated as transient. The controller allows **3 consecutive poll attempts** to fail with `NETWORK_ERROR` (two automatic re-schedules, with the non-fatal notice "Connection hiccup while checking processing status. Retrying automatically…"); the third consecutive failure moves to the failed state (`code: "NETWORK_ERROR"`) and offers **"Resume status check"**, which calls `GET /api/v1/jobs/{job_id}` again without re-uploading or restarting the job. Any successful poll resets the counter.
- **Non-network errors during polling** (any HTTP error status, `MALFORMED_RESPONSE`, etc.) fail immediately without automatic retry. The user can choose "Start over" or "Choose another video".
- **Recipe retrieval failure:** if `GET /api/v1/recipes/{recipe_id}` fails, the UI keeps `recipe_id` and offers **"Retry loading recipe"**, which calls the recipe endpoint again without restarting processing.
- **No overall polling timeout** exists: a job is expected to eventually reach `completed` or `failed`. **Needs confirmation:** expected maximum processing time and how long finished jobs/recipes remain retrievable.
- The frontend does not send any "cancel job" request on reset/unmount; it only stops polling. **Needs confirmation:** whether abandoned jobs should be cancelled server-side or simply time out.

### 3.5 `GET /api/v1/recipes/{recipe_id}`

- **Path parameter:** `recipe_id` (URL-encoded).
- **Success `200`:** the complete recipe. Contract example:

```json
{
  "recipe_id": "recipe_123",
  "title": "Dadi's Gajar Ka Halwa",
  "language": "hi-IN",
  "summary": "Traditional winter carrot halwa.",
  "video_url": null,
  "ingredients": [
    {
      "name": "Ghee",
      "quantity": null,
      "unit": null,
      "quantity_status": "not_observable",
      "confidence": null
    }
  ],
  "steps": [
    {
      "step_number": 1,
      "start_time": 12.0,
      "end_time": 14.0,
      "original_speech": "Thoda sa ghee daal do",
      "instruction": "Add ghee to the pan.",
      "visual_cue": null,
      "quantity_status": "not_observable",
      "speech_confidence": null,
      "visual_confidence": null,
      "alignment_confidence": null,
      "evidence_frames": []
    }
  ],
  "warnings": [
    "Exact ghee quantity could not be determined."
  ]
}
```

#### Field-by-field rules

**Recipe (top level)**

| Field | Type | Presence | Validation / frontend behaviour |
| :--- | :--- | :--- | :--- |
| `recipe_id` | string | required | non-empty |
| `title` | string | required | non-empty; rendered as the recipe heading |
| `language` | string | required | non-empty; BCP-47 style tag such as `hi-IN` recommended (UI maps common language codes to English names via `Intl.DisplayNames` and falls back to generic labels for unknown/malformed tags) |
| `summary` | string | required | may be an empty string; rendered as a paragraph when non-blank |
| `video_url` | string \| null | optional | key may be omitted, `null`, or a URL string (see [Section 5](#5-videourl-behaviour)) |
| `ingredients` | `Ingredient[]` | required | array; may be empty (UI shows an honest empty-state sentence) |
| `steps` | `RecipeStep[]` | required | array; may be empty (UI shows an honest empty-state sentence) |
| `warnings` | `string[]` | required | array of strings; may be empty. Rendered in "Notes & things to verify" with demo / uncertainty / note styling based on keywords |

**Ingredient**

| Field | Type | Presence | Notes |
| :--- | :--- | :--- | :--- |
| `name` | string | required | non-empty |
| `quantity` | string \| number \| null | **key required** | may be `null`; UI pairs it with `unit` and `quantity_status` |
| `unit` | string \| null | **key required** | may be `null` |
| `quantity_status` | string | required | one of `observed`, `spoken`, `inferred`, `not_observable` |
| `confidence` | number \| null | **key required** | finite number or `null`. Range/scale is not validated or documented — **Needs confirmation** |

**RecipeStep**

| Field | Type | Presence | Notes |
| :--- | :--- | :--- | :--- |
| `step_number` | number | required | finite number; should be a positive integer. Steps are displayed sorted by `step_number`, then `start_time`. |
| `start_time` | number | required | seconds, finite, **must be ≥ 0** (negative values are rejected by the UI as invalid seek/display timestamps) |
| `end_time` | number | required | seconds, finite; should be `> start_time` (see [Section 6](#6-timestamps-and-seeking)) |
| `original_speech` | string | required | may be empty; when blank the UI shows "Original speech unavailable for this step." |
| `instruction` | string | required | non-empty |
| `visual_cue` | string \| null | **key required** | `null` or string; shown only when non-blank |
| `quantity_status` | string | required | one of `observed`, `spoken`, `inferred`, `not_observable` |
| `speech_confidence` | number \| null | **key required** | finite number or `null` |
| `visual_confidence` | number \| null | **key required** | finite number or `null` |
| `alignment_confidence` | number \| null | **key required** | finite number or `null` |
| `evidence_frames` | `EvidenceFrame[]` | required | array; may be empty `[]` (see [Section 5.2](#52-evidence_frames-schema)) |

**EvidenceFrame**

| Field | Type | Presence | Notes |
| :--- | :--- | :--- | :--- |
| `timestamp` | number | required | finite number, **seconds** on the recording timeline; must be ≥ 0 to be displayed/seekable |
| `image_url` | string | required | non-empty; must be a browser-loadable URL (see [Section 5.2](#52-evidence_frames-schema)) |

> **Important clarification — "nullable" does not mean "omittable":** the contract lists several inner fields as nullable. The frontend's runtime validators require those keys to be **present** with value `null` when there is no value. Omitting `quantity`, `unit`, `confidence`, `visual_cue`, `speech_confidence`, `visual_confidence`, `alignment_confidence`, `recipe_id` (job) or `error` (job) causes `MALFORMED_RESPONSE`. Only `Recipe.video_url` may be omitted entirely (or sent as `null`). **Recommendation:** always send explicit `null`.

---

## 4. Job statuses, stages and progress

- **Statuses:** `queued` → `processing` → `completed` | `failed`. The frontend tolerates any valid status on each poll (including `queued` again after `processing`); it simply renders the stage timeline from the reported `stage` and keeps polling until a terminal status.
- **Stages (ordered):**

  1. `uploading` — "Preparing your video"
  2. `transcribing` — "Listening to the cook's words"
  3. `extracting_frames` — "Finding the important moments"
  4. `visual_analysis` — "Understanding the cooking actions"
  5. `aligning` — "Connecting spoken instructions with what happens in the video"
  6. `generating_recipe` — "Preparing your family recipe"
  7. `validating` — "Checking the recipe details"
  8. `completed` — "Your family recipe is ready"

- The UI renders the seven non-terminal stages as a timeline, marking stages before the current `stage` as done and the current one as active. `status: "completed"` or the brief `loading_recipe` phase marks the whole timeline done.
- `progress` should increase monotonically towards 100 for a healthy job, but the frontend does not enforce monotonicity. `progress` is shown as reported (rounded, capped at 99 until completed); if it is absent/invalid the payload is rejected — there is no "indeterminate" backend progress.
- `completed` should carry `stage: "completed"` and `progress: 100` (not enforced beyond `stage` validity and `recipe_id` requirement).
- Job status values are **not** HTTP status codes: in-progress and failed jobs are returned as `200 OK` JSON bodies.

---

## 5. `video_url` behaviour and evidence frames

### 5.1 `Recipe.video_url`

The frontend resolves the video source in this order (`src/features/recipe/recipe-media-utils.ts`, `use-video-playback.ts`):

1. **Retained local preview** — the `blob:` object URL of the file the user selected in this browser session.
2. **`Recipe.video_url`** — used when no local preview exists, when the local preview URL is absent/unsafe, or as a **single fallback** if the local `<video>` fires an error and the backend URL is safe and different from the local URL.
3. **Unavailable** — if neither exists.

What this means in practice:

- In the normal single-session flow (upload → processing → "View your recipe"), the retained local file is available, so the player normally plays the user's local file. `video_url` is the fallback path when the local preview cannot be played (unsupported local playback in the browser) or when `RecipeView` is rendered without a local file (e.g. a future reload/share view).
- The fallback to `video_url` is attempted **at most once**. If the backend URL also fails, the player shows an error state and keeps the recipe readable. It never loops back to the local URL.
- Accepted by the UI safety check: absolute `http:`/`https:` URLs, root-relative paths starting with `/` (but not `//`), `blob:`, `data:image/` (the latter is not useful for video). Use absolute `https:` URLs in production.
- The URL is **used verbatim** (only surrounding whitespace is trimmed). The frontend never signs, re-signs, rewrites, appends to, or logs the URL or its query string. Signed query parameters are safe to include.
- If `video_url` is `null`/omitted and there is no local preview, the player shows "Original recording unavailable" with the message "The original video is not available in this session. You can still follow every step, the visual evidence, and the cook's words below." Watch buttons are hidden.
- If playback of the backend URL fails, the UI shows "Recording playback unavailable" with: "This recording could not be played. The video link may be unavailable or may have expired. The recipe steps and the cook's words remain available below." Watch buttons are hidden.
- There is **no automatic refresh** of an expired `video_url` and no retry loop. **Needs confirmation:** signed-URL TTL and whether a future stage should add a re-fetch/refresh mechanism.

### 5.2 `evidence_frames` schema

Each step carries `evidence_frames: EvidenceFrame[]`:

```json
{
  "timestamp": 14.5,
  "image_url": "https://media.example.com/frames/step-01-14.5.jpg?X-Amz-Signature=..."
}
```

Frontend behaviour (`prepareEvidenceFrames` in `recipe-media-utils.ts` and `VideoEvidence.tsx`):

- The `evidence_frames` key is **required** on every step and must be an array; an empty array `[]` is valid and shows "No visual evidence frames were returned for this step."
- **No fabricated frames:** only frames returned by the backend are shown. The frontend never generates thumbnails, invents timestamps, or modifies image URLs.
- **Validation/filtering at render time:** frames with a non-number, non-finite or negative `timestamp`, or with an empty/unsafe `image_url`, are dropped. (Note: the API validator only checks that `image_url` is a non-empty string; the UI then requires it to be `http(s):`, root-relative non-`//`, `blob:` or `data:image/`.) If raw frames were returned but none are displayable, the UI shows "No displayable visual evidence frames were returned for this step."
- **Sorting:** displayed ascending by `timestamp` (the original `Recipe` object is not mutated).
- **De-duplication:** frames with the **same `image_url`** are treated as one frame; the earliest timestamp is kept. Return distinct URLs for distinct frames.
- **Image display:** plain `<img>` with `loading="lazy"`, `decoding="async"`, `object-fit: contain` in a 16:9 area, descriptive alt text (`Evidence frame from the original recording at MM:SS for step N`). Maximum frames per step is not limited by the frontend — **Needs confirmation:** expected practical limit and image dimensions/format/byte size.
- **Broken/expired image:** an image error (or an image already failed before hydration) replaces that image once with the fallback text "This evidence image is currently unavailable." The timestamp and its "Watch at MM:SS" button remain usable. There are no retries.
- **Seeking from evidence:** the "Watch at MM:SS" button (visible label; accessible name includes the step) calls the shared player with the **exact numeric `frame.timestamp`**. If no playable video is available, those buttons are omitted; images and timestamps still show.
- **`timestamp` units:** seconds on the same recording timeline as step `start_time`/`end_time`. Display rounds to the nearest whole second (`MM:SS`); seeking uses the exact number (e.g. `12.25` seeks to 12.25 s and displays "00:12", `25.5` displays "00:26").
- **Frame load mechanism:** images are fetched by the browser with a plain GET from the `<img>` element — **no `Authorization` header, no cookies/credentials, no custom headers**. The URL must therefore be self-authorizing (signed query string) or publicly readable.

---

## 6. Timestamps and seeking

- **Units:** all recipe step timestamps (`start_time`, `end_time`) and `evidence_frames[].timestamp` are **numbers in seconds** (not milliseconds, not strings, not formatted clock text). Fractional values are supported and encouraged for accuracy (e.g. `12.25`).
- **Exact seeking:** clicking "Watch this moment" seeks the video to the **exact numeric `step.start_time`**; clicking "Watch at MM:SS" seeks to the **exact numeric `frame.timestamp`**. The displayed clock is rounded for humans only; the underlying `video.currentTime` assignment is not rounded.
- **Display formatting:** `formatRecordingTimestamp` rounds to the nearest whole second and formats as `MM:SS` (or `H:MM:SS` at one hour or more). Step ranges render as "In recording · 00:12–00:18"; if `end_time` is missing/invalid, earlier than `start_time`, or rounds to the same second as `start_time`, only the start timestamp is shown.
- **Out-of-range protection:** before seeking, the frontend compares the target against the actual media duration it measured. If `target > duration`, it does **not** seek and shows `Timestamp MM:SS is past the end of this recording (MM:SS).`
  - Keep step `start_time` values and evidence `timestamp` values inside the duration of the uploaded recording; otherwise those buttons show the out-of-range notice. (The mock fixture deliberately contains steps beyond a short test clip; that is only for demonstrating the fallback.)
  - **Needs confirmation:** whether evidence frames and step boundaries are guaranteed to lie within `[0, recording duration]` (recommended) and whether any tolerance is expected at the very end (the check is a strict `>` against the media duration; a target equal to the duration is permitted).
- **Active step highlighting (`findActiveStepNumber`):** driven by `video.currentTime` during playback, manual seeks via native controls, and `ended`.
  - Steps are ordered by `step_number` (then `start_time`) before matching.
  - Pass 1: the first step whose interval contains the time using half-open `[start_time, end_time)`. This means at a shared boundary the **later** step wins (e.g. if one step ends at 18.0 and the next starts at 18.0, time 18.0 highlights the later step).
  - Pass 2: if no half-open interval matched, a step is highlighted when `currentTime` equals its `end_time` exactly (keeps the last step highlighted at the very end of a recording).
  - Times outside all step intervals (gaps between steps, or before the first step) highlight **no** step.
  - Intervals with non-finite/negative values or `start_time > end_time` are ignored for highlighting. For a valid, seekable "Watch this moment" button, `start_time` must be finite and non-negative.
  - If intervals overlap, the **first matching step in `step_number` order** is highlighted. **Needs confirmation:** steps are expected to be non-overlapping and ordered, with `end_time > start_time` (or `>=` for single-instant steps); the API validator checks only that both are finite numbers.
- When playback crosses a step boundary (e.g. from a gap at 23.3 s into a step starting at 24.0 s), the active step updates during playback without user action.
- The UI never highlights an arbitrary step when no interval matches, and never claims a frame or step was "verified".

---

## 7. Error response behaviour

For any non-2xx HTTP response, return JSON:

```json
{
  "error": {
    "code": "VIDEO_PROCESSING_FAILED",
    "message": "Unable to process this video."
  }
}
```

Frontend handling (`src/lib/api-client.ts`):

| Situation | Resulting `ApiClientError` | Surfaced in UI |
| :--- | :--- | :--- |
| Non-2xx with valid `{ error: { code, message } }` | `code`, sanitised `message`, HTTP `status` | Error panel shows the message and the code badge |
| Non-2xx with invalid/absent error body | `HTTP_<status>` / "Request failed (HTTP <status>)." | Generic error with code badge |
| Network failure / CORS-blocked response / server unreachable | `NETWORK_ERROR` / "Unable to reach the Andaaz Se server. Please check your connection and try again." | Error panel; during job polling treated as transient (Section 3.4) |
| 2xx with invalid JSON or schema mismatch | `MALFORMED_RESPONSE` / "Received an unexpected response from the server (<detail>)." | Error panel; not retried automatically |
| Upload aborted by the user/reset | `UPLOAD_ABORTED` / "The upload was cancelled." | Not shown (run cancelled) |

Message sanitisation (`sanitizeServerMessage`): only the first line of `error.message` is kept; if it is empty, longer than 240 characters, or looks like a stack trace / SQL (`Traceback`, `Exception`, `Error: …`, `at … (…)`, `SELECT … FROM`), it is replaced with "The request could not be completed." Codes are not sanitised (keep them short, stable and machine-readable, e.g. `VIDEO_TOO_LARGE`, `UNSUPPORTED_FORMAT`, `VIDEO_PROCESSING_FAILED`).

Other error-path specifics:
- During polling, if the job itself reports `status: "failed"`, the UI uses `error.message` and `error.code` from the job payload (not an HTTP error).
- If `GET /recipes/{recipe_id}` fails, the user can retry just that call.
- **Needs confirmation:** specific HTTP status codes and error codes per failure type (e.g. whether oversized uploads return `413` with a specific code). The contract only requires non-2xx + standard error body; frontend accepts any 2xx as success and any non-2xx as an error.
- Error responses must also carry CORS headers; otherwise the browser blocks them and the frontend can only report `NETWORK_ERROR`.

---

## 8. CORS requirements

The frontend runs on its own origin (default dev: `http://localhost:3000`) and calls the API at `NEXT_PUBLIC_API_BASE_URL` (default `http://localhost:8000`). That is cross-origin.

**API endpoints (`/api/v1/...`) — CORS is required:**

- Return `Access-Control-Allow-Origin` with the exact frontend origin (e.g. `http://localhost:3000`) or `*` (the frontend sends no credentials, so `*` is acceptable if you do not need origin restrictions). Apply it to **all** responses, including 4xx/5xx error responses, so the frontend can read error bodies.
- Methods used: `GET`, `POST`. Handle `OPTIONS` preflight as a safe default (`Access-Control-Allow-Methods: GET, POST, OPTIONS`). The current frontend does not send custom headers and does not set `Content-Type` on POST requests (multipart uses the browser-generated safe content type), so simple requests should not trigger a preflight — but if your framework/proxy adds preflights, allow `Content-Type` in `Access-Control-Allow-Headers`.
- **No credentials:** `fetch` uses its default (`same-origin`) credentials mode and XHR does not set `withCredentials`. No cookies, session headers or `Authorization` header are sent. `Access-Control-Allow-Credentials` is not needed. If your backend requires cookie or token authentication, the frontend would need changes — authentication is not part of the current contract. **Needs confirmation:** whether any auth is planned.
- If the API is deployed on HTTPS while the frontend is served over HTTPS, use an HTTPS API URL (browsers block mixed content; `http://localhost` is exempt in development).

**Signed media URLs (`video_url`, `evidence_frames[].image_url`):**

- Media is loaded by native `<video src>` and `<img src>` elements without `crossorigin`, so the browser does **not** require CORS headers on the media host for playback or display. The URLs must simply be reachable from the user's browser and self-authorizing (signed query string or public).
- Video hosts should support HTTP `Range` requests (206 partial content) for reliable seeking and streaming. **Needs confirmation / recommendation:** verify your object storage / CDN configuration supports byte-range requests and correct `Content-Type` (`video/mp4`, `image/jpeg`, `image/png`, `image/webp`, etc.) without forcing `Content-Disposition: attachment`.
- If you later add `crossorigin` or canvas-based features, the media host would need `Access-Control-Allow-Origin` as well; not required today.
- Use HTTPS media URLs if the frontend is served over HTTPS.

---

## 9. Signed URL requirements (summary)

| Requirement | Detail |
| :--- | :--- |
| Format | Absolute `https://` URL (production) with `http://` acceptable for local development. Root-relative paths without a host only resolve against the frontend origin and are not suitable for an external backend/CDN. |
| Authorisation | Must work with a plain browser GET (and Range for video) — no custom headers, no cookies, no API key in the frontend. Use signed query parameters (e.g. S3 presigned URLs) or public URLs. |
| Immutability | The frontend uses the URL verbatim (only trims surrounding whitespace). It never appends, removes or re-encodes query parameters. |
| Expiry | Must remain valid for the whole viewing session. No refresh mechanism exists: an expired `video_url` leads to the playback error state; an expired evidence `image_url` shows "This evidence image is currently unavailable." for that frame. **Needs confirmation:** TTL and refresh expectations. |
| Secrecy | Signing secrets stay on the backend. The frontend never logs or renders media URLs; only same-origin API calls are made by application code. |
| Content | Video should be a browser-playable container/codec (e.g. MP4/H.264 + AAC is the safest cross-browser choice). **Needs confirmation:** accepted upload formats and the format in which the original recording is stored/returned. |

---

## 10. Live-mode end-to-end flow (what the frontend will do)

1. `POST /api/v1/videos` (multipart field `file`) → validate upload response.
2. `POST /api/v1/videos/{video_id}/process` → validate process response.
3. Loop: `GET /api/v1/jobs/{job_id}` immediately, then every ~2.5 s; render stage/progress; handle transient network errors; stop at terminal status.
4. On `completed` with `recipe_id`: `GET /api/v1/recipes/{recipe_id}` → validate recipe → show the prepared summary.
5. User clicks "View your recipe" → `RecipeView` renders header, warnings, ingredients, method steps, player and per-step evidence. The mock "Demo mode · Simulated processing" labels are absent because `NEXT_PUBLIC_USE_MOCK_API=false` in live mode (`isMockMode` is false).
6. Playback uses the retained local file; `video_url` is the fallback; step/evidence seek buttons call the shared controller; active step follows playback.
7. "Preserve another recording" / "New video" resets the workspace, revokes the local object URL and returns to the upload screen.

---

## 11. Open questions — Needs confirmation

Items the contract or frontend does not settle; confirm with the backend owner (and update this document / the contract when decided):

1. **Upload limits:** maximum file size, maximum duration, accepted containers/codecs/MIME types, and whether the backend wants the frontend to pre-validate any of them. The frontend currently checks only `video/*` MIME type, non-empty file, and one file at a time.
2. **`POST …/process` body:** confirm the backend accepts an empty POST body with no `Content-Type` header.
3. **Nullable field representation:** frontend currently rejects omitted nullable keys in ingredients, steps and job payloads; confirm the backend will always send explicit `null`. (`Recipe.video_url` is tolerated as omitted or `null`; confirm preferred form as already flagged in the contract.)
4. **HTTP status codes & error codes:** specific status codes for validation failures, oversized/unsupported uploads, missing resources, expired signed URLs and processing failures, plus the list of machine-readable `error.code` values.
5. **Authentication / authorisation:** none in the contract or frontend today; confirm whether any is planned (it would require frontend changes).
6. **Signed URL TTL & refresh:** validity window for `video_url` and evidence image URLs, and whether Stage 6 should add any refresh behaviour on expiry.
7. **Storage/streaming format:** container/codec of `video_url` output (browser playability, e.g. MP4/H.264 + AAC), byte-range support, and correct `Content-Type` headers.
8. **Evidence frame guidance:** expected maximum frames per step, image format/dimensions/size, and uniqueness of image URLs per frame (identical URLs are de-duplicated, keeping the earliest timestamp).
9. **Timestamp guarantees:** steps non-overlapping and ordered, `end_time > start_time` (or `>=` for single-instant steps), and all step/evidence timestamps within the uploaded recording's duration and ≥ 0.
10. **Confidence fields:** numeric scale/range for `Ingredient.confidence`, `speech_confidence`, `visual_confidence`, `alignment_confidence` (frontend only validates finite number or `null`).
11. **Job lifecycle:** expected maximum processing time, retention period for jobs/recipes, behaviour for abandoned jobs (the frontend only stops polling; it sends no cancel request), and rate limits if any.
12. **`GET /api/v1/health`:** confirm whether it should check dependencies (storage/database) or simply return `{"status":"ok"}` when the service is up.
13. **Multi-origin CORS:** which frontend origins (local dev, staging, production) must be allowed.

---

## 12. Stage 6 verification checklist (to run once the backend is live)

These steps have **not** been executed yet. Use them as the acceptance checklist for real integration:

- [ ] Set `NEXT_PUBLIC_USE_MOCK_API=false` and a reachable `NEXT_PUBLIC_API_BASE_URL`; restart `npm run dev`; confirm demo labels are gone.
- [ ] `GET /api/v1/health` returns `{"status":"ok"}` from the browser origin without CORS errors.
- [ ] Upload a real recording in a supported format → backend receives multipart field `file` → upload response shown as starting processing.
- [ ] Watch the UI advance through the real job stages; verify `progress` values render sensibly; verify polling stops on completion (no further `/jobs/{job_id}` requests in the network tab).
- [ ] Confirm a completed job returns a non-empty `recipe_id` and the full recipe loads without `MALFORMED_RESPONSE`.
- [ ] Verify recipe content: title, summary, language, warnings, ingredients with `quantity_status`, steps with instructions/speech/timestamps.
- [ ] Verify the original recording plays (local preview) and that `video_url` works as fallback when the local preview is unavailable or fails.
- [ ] Click "Watch this moment" on steps with real timestamps → video seeks to the exact time and plays; active step highlighting follows; steps beyond the recording duration show the out-of-range notice (and ideally do not occur with real data).
- [ ] Return real `evidence_frames` with signed image URLs: confirm images load lazily, are ordered by timestamp, duplicate URLs are de-duplicated, "Watch at MM:SS" seeks to the exact frame timestamp, and broken/expired URLs show the per-image fallback without breaking the step.
- [ ] Exercise failure paths with the real backend: upload error, start-processing error, job `status: "failed"` with `error`, transient network loss during polling ("Resume status check"), recipe retrieval failure ("Retry loading recipe"), backend playback URL failure.
- [ ] Reset via "Preserve another recording" / "New video" mid-flow and after completion: confirm upload abort/polling stop and a clean return to the upload screen.
- [ ] Check the browser console/network for CORS errors, mixed-content blocks, 404/403 media URLs and schema validation warnings.
- [ ] Re-run `npm run typecheck`, `npm run lint`, `npm run test`, `npm run build` after any frontend changes made during integration.
