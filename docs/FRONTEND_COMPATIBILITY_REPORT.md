# Andaaz Se — Frontend Compatibility Report

**Inspection Date:** 2026-12-18  
**Inspection Scope:** Read-only audit of `frontend/` against the completed `backend/` implementation and shared `contracts/`. No frontend files were modified.

---

## 1. Frontend Stack & Configuration

| Aspect | Verified Value (from `frontend/`) |
|---|---|
| Framework & Runtime | **Next.js `16.5.3`**, **React `19.3.1`**, **TypeScript `^5`**, **Tailwind CSS `4.3.3`** (`@tailwindcss/turbopack`) |
| Package Manager & Test Runner | **npm** (`package-lock.json`), **Vitest `5.1.2`**, **ESLint `^10`**, **Testing Library React `^16.3.3`** |
| API Layer | `src/lib/api.ts` → dispatches to `src/lib/api-client.ts` (live) or `src/lib/mock-api.ts` (mock); canonical types in `src/lib/types.ts` |
| Environment Variables (`frontend/.env.example`) | `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000` (default), `NEXT_PUBLIC_USE_MOCK_API=true` (set `false` for live backend), `NEXT_PUBLIC_MOCK_SCENARIO=success` |
| Development Origin | `http://localhost:3000` (cross-origin to `http://localhost:8000`; no cookies or `Authorization` headers sent) |
| Production Assumptions | HTTPS API & HTTPS self-authorizing media URLs (`video_url`, `evidence_frames[].image_url`); HTTP `Range` (206) support recommended on video host |

---

## 2. Endpoint, Transport, and CORS Alignment

| Capability | Frontend Expectation (`src/lib/api-client.ts`) | Backend Implementation (`backend/`) | Status |
|---|---|---|---|
| Health check | `GET /api/v1/health` → `200` `{"status": "ok"}` | `GET /api/v1/health` → `200` `{"status": "ok"}` | **MATCH** |
| Video upload | `POST /api/v1/videos` (`multipart/form-data`, field `file`, browser boundary via XHR) → `200`/`201` `{video_id, filename, status: "uploaded"}` | `POST /api/v1/videos` (field `file`) → `201` `{video_id, filename, status: "uploaded"}` | **MATCH** |
| Start processing | `POST /api/v1/videos/{video_id}/process` (empty POST body, no `Content-Type`) → `200`/`202` `{job_id, video_id, status: "queued"}` | `POST /api/v1/videos/{video_id}/process` (empty body accepted) → `202` `{job_id, video_id, status: "queued"}` | **MATCH** |
| Job polling | `GET /api/v1/jobs/{job_id}` every ~2.5s; statuses `queued\|processing\|completed\|failed`; all 8 stages; `progress` `0..100`; non-empty `recipe_id` when `completed` | Identical statuses, 8 stages, `0..100` progress, non-null `recipe_id` enforced by `D-023`, structured `ErrorDetail \| null` on `failed` (`D-027`) | **MATCH** |
| Recipe retrieval | `GET /api/v1/recipes/{recipe_id}` → `200` snake_case recipe JSON | `GET /api/v1/recipes/{recipe_id}` → `200` reconciled `RecipeResponse` (`D-027`) | **MATCH** |
| HTTP error envelope | Non-2xx JSON `{"error": {"code": "...", "message": "..."}}` with CORS headers | Exact envelope on all 4xx/5xx handlers with CORS `Access-Control-Allow-Origin` | **MATCH** |
| CORS | `http://localhost:3000` (`GET`, `POST`, `OPTIONS`) on 2xx and 4xx/5xx | `CORSMiddleware` configured with `CORS_ORIGINS=["http://localhost:3000"]` (verified on `OPTIONS` and `415`) | **MATCH** |
| Media & Signed URLs | Plain browser `GET` (`<video>` / `<img>`, no auth headers); uses URLs verbatim; `video_url` may be `null` or omitted | `S3VideoStorage` generates short-lived presigned GET URLs (`PRESIGNED_URL_EXPIRES_SECONDS=900`); unsigned frames omitted in `local` mode (`D-027`) | **MATCH** |

---

## 3. Contract Discrepancies — Status: ALL 5 RESOLVED (`D-027`, 2026-12-18)

All five discrepancies identified during the read-only audit have been resolved on the backend and synchronized into `contracts/openapi.yaml`, `contracts/recipe.schema.json`, and `contracts/examples/recipe-response.json` (zero changes to `frontend/`):

1. **`quantity_status` enum mismatch — RESOLVED:** Public `Ingredient.quantity_status` and `RecipeStep.quantity_status` now emit strictly `observed | spoken | inferred | not_observable`. All 6 granular internal statuses remain enforced in `recipe_generation.py`, with subject-specific `QUANTITY_NOTICE (...)` warnings preserving `"andaaz se"`, `"swaad anusaar"`, `"approximate"`, `"visual-only"`, and `"unknown"` distinctions.
2. **`EvidenceFrame.image_url` nullability — RESOLVED:** Separated `PersistedEvidenceFrame` (SQLite, retains timestamps with `image_url=null`) from public `EvidenceFrame(image_url: str)`. `RecipeService.get_recipe()` includes only frames with genuine usable URLs and omits unsigned frames in local mode or when S3 objects are missing (appending `EVIDENCE_FRAMES_UNAVAILABLE` warning, never fabricating URLs).
3. **`JobStatusResponse.error` shape on failed jobs — RESOLVED:** `JobStatusResponse.error` is now `ErrorDetail | None` (`{"code", "message"}`) using persisted `error_code` (fallback `VIDEO_PROCESSING_FAILED`) and safe `error` message.
4. **`RecipeStep.original_speech` on silent videos — RESOLVED:** Public `RecipeStep.original_speech` is `str` (`""` for silent/visual-only steps), while internal `GeneratedStepDraft.original_speech` remains `None`, `speech_confidence` stays `null`, and `SILENT_OR_EMPTY_TRANSCRIPT` warning is preserved.
5. **`Recipe.language` & `Recipe.summary` nullability — RESOLVED:** Public `RecipeResponse.language` is a non-empty `str` (preserves known codes; `"und"` fallback only when undetermined) and `summary` is `str` (`""` only when genuinely unavailable).

*Live Browser Integration Status (2026-12-18):* **VERIFIED.** The Next.js `16.5.3` frontend (`NEXT_PUBLIC_USE_MOCK_API=false`, `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000`) was tested end-to-end in real Chromium against the live local FastAPI server and independent SQLite background worker (`PIPELINE_MODE=mock`, `STORAGE_BACKEND=local`). All live endpoints (`GET /api/v1/health`, `POST /api/v1/videos`, `POST /api/v1/videos/{video_id}/process`, `GET /api/v1/jobs/{job_id}`, `GET /api/v1/recipes/{recipe_id}`), invalid-file rejection, recipe rendering (`not_observable` quantities, warnings, empty evidence frames), mobile responsiveness (`390x844`, `0px` overflow), active-job resumption across browser refresh (`sessionStorage`), and offline-backend health check recovery passed with `0` console errors, `0` page errors, and `0` broken images. Zero backend contract changes were required.

---

## 4. Answers to Frontend Open Questions (`frontend/docs/stage-6-integration-guide.md` §11)

- **Upload limits:** `MAX_VIDEO_MB=200`, `MAX_VIDEO_SECONDS=300` (enforced by FFmpeg probe in `media`/`standard` modes), accepted extensions `.mp4`, `.mov`, `.m4v`, `.webm`, `.mkv`, `.avi` and matching `video/*` MIME types.
- **`POST /api/v1/videos/{video_id}/process` body:** Empty POST body with no `Content-Type` header is accepted and verified.
- **Nullable key presence:** Backend Pydantic serialization always emits explicit `null` for nullable fields (never omits keys).
- **Signed URL TTL:** Configurable via `PRESIGNED_URL_EXPIRES_SECONDS` (default `900` seconds = 15 minutes; range `1..3600`).
- **Authentication:** None currently implemented or required by either frontend or backend.
- **Confidence scale:** `0.0` to `1.0` inclusive (or `null` when unavailable; `alignment_confidence` is strictly `null`).
