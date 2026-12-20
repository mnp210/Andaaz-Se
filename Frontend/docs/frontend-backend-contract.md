# Andaaz Se — Frontend ↔ Backend API Contract

This document defines the locked HTTP contract between the **Andaaz Se** Next.js frontend (`frontend/`) and the independent backend service.

All frontend network calls are centralised in `src/lib/api-client.ts`, mocked in `src/lib/mock-api.ts`, and exposed to UI components exclusively through `src/lib/api.ts`.

---

## 1. Base URL & Environment Configuration

Configure the frontend via `frontend/.env.local` (see `frontend/.env.example`):

```env
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
NEXT_PUBLIC_USE_MOCK_API=true
NEXT_PUBLIC_MOCK_SCENARIO=success
```

| Variable | Default | Description |
| :--- | :--- | :--- |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | Backend origin (trailing slashes are normalised automatically). Must be `http://` or `https://`. |
| `NEXT_PUBLIC_USE_MOCK_API` | `true` in development, `false` in production | Set to `false` to route all `src/lib/api.ts` calls to the live backend. |
| `NEXT_PUBLIC_MOCK_SCENARIO` | `success` | Local mock testing only (`success` or `failure`). Ignored when `NEXT_PUBLIC_USE_MOCK_API=false`. |

**Security rule:** Never place AWS credentials, presigning secrets, or private backend keys in any `NEXT_PUBLIC_*` variable.

---

## 2. Endpoints

### 2.1 Health Check

- **Method & Path:** `GET /api/v1/health`
- **Purpose:** Optional connectivity check.
- **Expected `200 OK` JSON:**

```json
{
  "status": "ok"
}
```

---

### 2.2 Upload a Video

- **Method & Path:** `POST /api/v1/videos`
- **Request:** `multipart/form-data`
  - **Required field name:** `file` (exact)
  - **Value:** Raw browser `File` object
  - **Header rule:** Frontend does **not** set `Content-Type` manually; the browser supplies the multipart boundary.
- **Expected `200 OK` / `201 Created` JSON:**

```json
{
  "video_id": "vid_123",
  "filename": "dadi_gajar_halwa.mp4",
  "status": "uploaded"
}
```

---

### 2.3 Start Processing

- **Method & Path:** `POST /api/v1/videos/{video_id}/process`
- **Path Parameter:** `video_id` (URL-encoded by frontend)
- **Expected `200 OK` / `202 Accepted` JSON:**

```json
{
  "job_id": "job_123",
  "video_id": "vid_123",
  "status": "queued"
}
```

---

### 2.4 Get Processing Status

- **Method & Path:** `GET /api/v1/jobs/{job_id}`
- **Polling cadence (Stage 3+):** Every 2–4 seconds; stops immediately on `completed` or `failed`.
- **Expected `200 OK` JSON (in progress):**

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

- **Expected `200 OK` JSON (completed):**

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

- **Expected `200 OK` JSON (failed):**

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

#### Allowed `status` values
`queued` | `processing` | `completed` | `failed`

#### Allowed `stage` values
`uploading` | `transcribing` | `extracting_frames` | `visual_analysis` | `aligning` | `generating_recipe` | `validating` | `completed`

#### Rules
- `progress` must be a finite number from `0` to `100`.
- When `status === "completed"`, `recipe_id` must be a non-empty string.
- When `status === "failed"`, `error` should be populated with `{ code, message }` (nullable if unavailable).

---

### 2.5 Get Completed Recipe

- **Method & Path:** `GET /api/v1/recipes/{recipe_id}`
- **Expected `200 OK` JSON:**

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

#### Allowed `quantity_status` values (both `Ingredient` and `RecipeStep`)
`observed` | `spoken` | `inferred` | `not_observable`

#### Nullable / Optional Fields Tolerated by Frontend
- `Recipe.video_url`: `string | null | undefined` (may be omitted or `null`)
- `Ingredient.quantity`: `string | number | null`
- `Ingredient.unit`: `string | null`
- `Ingredient.confidence`: `number | null`
- `RecipeStep.visual_cue`: `string | null`
- `RecipeStep.speech_confidence`: `number | null`
- `RecipeStep.visual_confidence`: `number | null`
- `RecipeStep.alignment_confidence`: `number | null`
- `RecipeStep.evidence_frames`: `EvidenceFrame[]` (empty array `[]` supported)
- `Recipe.warnings`: `string[]` (empty array `[]` supported)

---

## 3. Standard Error Format

For non-2xx HTTP responses, the backend should return:

```json
{
  "error": {
    "code": "VIDEO_PROCESSING_FAILED",
    "message": "Unable to process this video."
  }
}
```

- The frontend preserves `code`, safe `message`, and HTTP `status` via `ApiClientError`.
- Stack traces or internal backend error strings are never surfaced to users.
- Network failures raise `ApiClientError` with `code: "NETWORK_ERROR"`.
- Malformed or schema-mismatched 2xx payloads raise `ApiClientError` with `code: "MALFORMED_RESPONSE"`.

---

## 4. Document Comparison & Discrepancies Noted

Compared against `frontend/README.md` and the agreed **Andaaz Se — Frontend Build Guide** (`README_FRONTEND.md`):

1. **`Recipe.video_url` nullability (raised for backend alignment):**
   - `README_FRONTEND.md` Section 6 declares `video_url?: string;` (optional string, not explicitly nullable).
   - The Stage 2 contract JSON example returns `"video_url": null` and states optional `video_url` may also be absent.
   - **Frontend handling:** `src/lib/types.ts` types `video_url?: string | null;` and `validateRecipe()` accepts `string`, `null`, or omitted `undefined`. Backend may return either `null` or omit the field without breaking the frontend, but both teams should confirm the preferred representation.
2. **All other endpoints, HTTP methods, upload field name (`file`), statuses, stages, and snake_case field names** match identically across the build guide and Stage 2 contract.
3. **Upload limits (`max_file_size`, `max_duration`, accepted formats):** Not yet confirmed with the backend owner; frontend currently enforces only preliminary `video/*` + non-empty checks.

---

## 5. Switching from Mock Mode to Live Backend

1. Start the backend server (e.g. `http://localhost:8000`) with CORS enabled for `http://localhost:3000`.
2. In `frontend/.env.local`, set:
   ```env
   NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
   NEXT_PUBLIC_USE_MOCK_API=false
   ```
3. Restart `npm run dev`. No component code changes are required.
