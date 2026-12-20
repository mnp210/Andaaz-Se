# Andaaz Se — Frontend (Stage 5 Handover)

> **Every family recipe has an andaaz. Let's preserve it.**

Andaaz Se is a family-recipe preservation platform developed for **AWS Winter Hacks 2026**. A family member uploads a recording of someone cooking; the backend transcribes the cook's words, observes the visible actions at key moments, and returns a structured recipe whose steps stay anchored to exact timestamps in the original recording. The frontend lets a family select that recording, follow processing, then read the recipe alongside the cook's original words, jump to any step in the video, and inspect visual evidence frames returned by the backend.

This package is the **Stage 5 handover** of the Next.js frontend, prepared for the backend developer who will implement the API contract and integrate the real backend (Stage 6).

---

## Handover status

| Stage | Scope | Status |
| :--- | :--- | :--- |
| Stage 1 — Landing and upload | Editorial landing page, file picker + drag-and-drop, local preview, object URL lifecycle, responsive layout | **COMPLETE** |
| Stage 2 — API abstraction and mocks | Typed API contract, runtime validators, API client, mock API, fixtures | **COMPLETE** |
| Stage 3 — Upload and processing state machine | Upload with progress, start processing, job polling, stages timeline, error/retry handling | **COMPLETE** |
| Stage 4 — Recipe experience | Recipe header, warnings, ingredients with quantity honesty, method steps, responsive recipe layout | **COMPLETE** |
| Stage 5 — Recording playback and visual evidence | Integrated original-recording player, exact-timestamp step seeking, active-step highlighting, visual evidence gallery, fallbacks | **COMPLETE** |
| Stage 6 — Real backend integration | Live backend, real signed video streaming, real evidence-frame retrieval | **PENDING** |

**Not yet verified:** live backend processing, real signed video streaming, and real evidence-frame retrieval have **not** been exercised against a running backend. Everything to date has been verified against the mock API, fixtures, unit/component tests and a headless-browser QA pass (see [Automated checks and QA evidence](#automated-checks-and-qa-evidence)).

---

## Technology stack

| Layer | Choice | Version |
| :--- | :--- | :--- |
| Framework | Next.js (App Router, Turbopack) | 16.5.3 |
| UI runtime | React / React DOM | 19.3.1 |
| Language | TypeScript (strict) | ^5 |
| Styling | Tailwind CSS v4 via `@tailwindcss/turbopack` loader (configured in `next.config.ts`; no PostCSS config file) | 4.3.3 |
| Fonts | `Fraunces` (display) + `Instrument_Sans` (UI) via `next/font/google` | — |
| Tests | Vitest + `@testing-library/react` + jsdom | Vitest ^5.1.2, Testing Library ^16.3.3, jsdom ^31.3.0 |
| Lint | ESLint + `eslint-config-next` (core-web-vitals + TypeScript) | ESLint ^10, config 16.5.3 |

`next.config.ts` enables `cacheComponents` and `partialPrefetching`. No Node.js `engines` field is declared in `package.json`; use a Node.js version supported by Next.js 16.

Runtime dependencies are only `next`, `react` and `react-dom`. There is no AWS SDK, no server-side secret, and no database in the frontend.

---

## Package structure

```text
Andaaz-Se-Frontend/
├── README.md                        # This handover README
├── package.json
├── package-lock.json
├── next.config.ts
├── tsconfig.json
├── eslint.config.mjs
├── vitest.config.mts
├── .gitignore
├── .env.example                    # Public env vars only — no secrets
├── docs/
│   ├── frontend-backend-contract.md   # Locked API contract (source of truth)
│   ├── stage-6-integration-guide.md   # Backend integration requirements & open questions
│   ├── frontend-architecture.md       # How the frontend is built and where to change what
│   └── stage-5-qa/                    # 26 browser QA screenshots (see QA evidence note)
└── src/
    ├── app/                        # Root layout, page entry, global styles, favicon
    ├── components/                 # UI components (upload, processing, recipe, player, evidence)
    ├── features/
    │   ├── upload/                 # Selection, drop, validation, processing controller
    │   └── recipe/                 # Playback controller, media utils, formatters, RecipeView
    ├── lib/                        # Types, config, API client, mock API, API façade, formatters
    └── mocks/                      # JSON fixtures for mock mode and tests
```

Notes on the package layout:
- `public/` is **not** included because it is empty in the original project and no static assets are shipped yet. Create `frontend/public/` if you add static files.
- `next-env.d.ts`, `AGENTS.md`, `tsconfig.tsbuildinfo`, `node_modules/`, `.next/` and local env files are intentionally not included.
- `node_modules` is not bundled — run `npm install` (or `npm ci`) after extracting.

---

## Installation

Requirements: Node.js (a version supported by Next.js 16) and npm.

From the extracted `Andaaz-Se-Frontend/` folder (the folder containing `package.json`):

```bash
npm install        # or: npm ci
```

`next/font/google` downloads the Fraunces and Instrument Sans font files at build/dev time, so the first build or dev start needs network access to Google Fonts.

---

## Development commands

| Command | What it does |
| :--- | :--- |
| `npm run dev` | Starts the Next.js dev server (Turbopack) at `http://localhost:3000` |
| `npm run build` | Creates the production build in `.next/` |
| `npm run start` | Serves the production build (run `npm run build` first) |
| `npm run lint` | ESLint (Next.js core-web-vitals + TypeScript) |
| `npm run typecheck` | `tsc --noEmit` |
| `npm run test` | Vitest run (9 test files) |

**Typecheck ordering note:** Next.js 16 generates route types (for example the `LayoutProps<"/">` global used by `src/app/layout.tsx`) into `.next/types`. On a fresh checkout with no `.next/`, run `npm run dev` or `npm run build` once before `npm run typecheck` (or run `npx next typegen`). This is standard Next.js 16 behaviour.

---

## Environment variable configuration

Copy `.env.example` to `.env.local` in the project root and adjust as needed. `.env.local` is ignored by `.gitignore` and must never be committed or shared.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | Backend origin (trailing slashes are stripped automatically; must be `http://` or `https://`; a base path such as `https://api.example.com/v1` is preserved) |
| `NEXT_PUBLIC_USE_MOCK_API` | `true` in development, `false` in production when unset | `true` routes all API calls to the in-browser mock API; `false` routes them to the live backend |
| `NEXT_PUBLIC_MOCK_SCENARIO` | `success` | Mock mode only: `success` or `failure` (anything else is treated as `success`) |

`NEXT_PUBLIC_*` values are inlined by Next.js at build/dev-start time, so restart `npm run dev` (or rebuild for production) after changing them.

**Security rule:** only public configuration belongs in `NEXT_PUBLIC_*` variables. Never put AWS access keys, presigning secrets, tokens or any private backend credential in this file, in any `NEXT_PUBLIC_*` variable, or anywhere in the frontend. The included `.env.example` contains no secrets.

---

## Running in mock mode

Mock mode is the default in development. With `.env.local` (or the defaults):

```env
NEXT_PUBLIC_USE_MOCK_API=true
NEXT_PUBLIC_MOCK_SCENARIO=success
```

```bash
npm run dev
```

Open `http://localhost:3000`. You will see an honest "Demo mode · Simulated processing" label wherever results are simulated.

What mock mode does:
- **Selection** is real: a local video file is validated (`video/*`, non-empty), previewed from a browser object URL, and kept in memory for the session.
- **Upload** is simulated with four progress ticks (about 150 ms apart). No bytes leave the browser.
- **Processing** is simulated in-memory: each status poll advances deterministically through every contract stage (`uploading` → `transcribing` → `extracting_frames` → `visual_analysis` → `aligning` → `generating_recipe` → `validating` → `completed`) roughly every 2.5 s.
- **Recipe** is always the static demonstration fixture `src/mocks/recipe-response.json` ("Dadi's Gajar Ka Halwa"), regardless of which file you selected. Its steps have timestamps 12–18 s, 24–42 s, 55–78 s and 92–110 s, `video_url` is `null`, and every step's `evidence_frames` is an empty array.
- **Playback in mock mode** plays your retained local preview as the original recording. Steps whose timestamps fall inside your file's duration seek and play; steps beyond the file's end show a clear "past the end of this recording" notice. Every step shows "No visual evidence frames were returned for this step."
- `NEXT_PUBLIC_MOCK_SCENARIO=failure` makes the simulated job fail with the fixture error (`VIDEO_PROCESSING_FAILED` / "Unable to process this video.").
- Mock state is in memory only: reloading the page starts over and nothing is persisted or uploaded.

---

## Connecting to the real backend

1. Implement the five endpoints in `docs/frontend-backend-contract.md` (integration details, validation rules and open questions are in `docs/stage-6-integration-guide.md`).
2. Enable CORS on the backend for the frontend origin (for local development, `http://localhost:3000`).
3. In `.env.local` set:

   ```env
   NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
   NEXT_PUBLIC_USE_MOCK_API=false
   ```

4. Restart `npm run dev` (or rebuild with `npm run build`). No component code changes are required to switch modes — `src/lib/api.ts` chooses between `src/lib/api-client.ts` and `src/lib/mock-api.ts`.

When live mode is active, the "Demo mode · Simulated processing" labels disappear automatically because they are driven by `isMockMode`.

---

## Current limitations and open items

- **Stage 6 is pending.** No request in this package has been executed against a real backend. Live processing, signed `video_url` streaming and real `evidence_frames` retrieval are unverified (see `docs/stage-6-integration-guide.md`).
- **Mock fixture has no media enrichment:** `video_url` is `null` and every `evidence_frames` array is empty, so real backend data is required to see the evidence gallery populated. The gallery and its fallbacks were verified in the browser only with a temporary synthetic QA harness that is **not** part of this package (see the QA evidence note below).
- **Client-side file checks are preliminary:** the frontend only rejects non-`video/*` MIME types, empty files, and multi-file selection. Maximum file size, maximum duration and accepted container/codec formats are **not** enforced and have not been confirmed with the backend owner.
- **No authentication or user accounts** exist in the contract or the frontend.
- **Signed URL refresh is not implemented:** URLs are used exactly as returned. If a signed URL expires before it is loaded, the player shows its playback-error state and evidence images show a per-image fallback. The frontend does not re-request fresh URLs.
- **Polling has no overall time limit:** polling stops on `completed`/`failed`, on reset, or on unmount. Jobs are expected to reach a terminal state.
- **Mock recipe is static** and unrelated to the uploaded file; the mock API is meant for UI development and tests only.
- **`public/` is empty** in the original project and was omitted from the archive.

---

## Documentation index

| Document | Audience | Contents |
| :--- | :--- | :--- |
| `docs/frontend-backend-contract.md` | Frontend + backend | Locked HTTP contract: endpoints, payloads, statuses, error format, known discrepancies |
| `docs/stage-6-integration-guide.md` | Backend developer | Per-endpoint requirements, strict validation rules, polling behaviour, timestamp/evidence rules, signed URL & CORS requirements, open questions to confirm |
| `docs/frontend-architecture.md` | Any developer | Upload flow and object URL lifecycle, API layer, mock vs real modes, processing state machine, recipe view, playback controller, active-step sync, evidence gallery, fallbacks, what not to rewrite |
| `docs/stage-5-qa/` | Frontend + backend | 26 browser QA screenshots from Stage 5 |

### Automated checks and QA evidence

Verified on the original project immediately before packaging this archive:
- `npm run test` — 9 test files, 98 tests passed.
- `npm run typecheck` — passed.
- `npm run lint` — passed with no findings.
- `npm run build` — production build succeeded (routes `/`, `/_not-found`, `/icon.svg`).

`docs/stage-5-qa/` contains 26 screenshots captured in headless Microsoft Edge against the dev server:
- `01`–`17`: the real upload → mock processing → recipe journey at 1440, 1024, 768 and 390 px using a genuine 30.44 s sample MP4 selected locally (the generic sample clip is not included). Steps 1 (12 s) and 2 (24 s) are in range for that clip; steps 3 (55 s) and 4 (92 s) demonstrate the out-of-range notices.
- `18`–`26`: the visual evidence gallery, broken-image fallback, empty/all-invalid states, exact frame seeking, responsive evidence layouts, no-video mode, local→backend video fallback and backend-failure state. These were captured with a **temporary QA-only route using synthetic SVG frames labelled inside the images as synthetic/test data**; that route, its harness and its test clip were deleted and are not in this package. No genuine backend evidence frames exist in the project yet.
- Some screenshots show the dev-only Next.js "N" indicator in the bottom-left corner; it is not part of the production build.

---

## For the backend teammate — start here

1. Read `docs/frontend-backend-contract.md` for the locked contract.
2. Read `docs/stage-6-integration-guide.md` for exact validation rules the frontend applies, polling behaviour, signed URL and CORS requirements, and the list of items marked **Needs confirmation**.
3. Skim `docs/frontend-architecture.md` if you need to understand how the frontend consumes your responses.
4. Implement the endpoints, set `NEXT_PUBLIC_USE_MOCK_API=false`, and run through the manual smoke checklist in the integration guide.
