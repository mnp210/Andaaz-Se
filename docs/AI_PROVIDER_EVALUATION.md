# Andaaz Se — Stage 2 AI Provider Evaluation (Non-AWS)

> **Project context:** Part of Andaaz Se, developed for **AWS Winter Hacks 2026**. This document
> records the local-first provider choice. AWS adapters (Amazon S3, Amazon Transcribe, Amazon
> Bedrock, Strands Agents SDK) are prepared but not verified live.

**Date:** 2026-12-18  
**Scope:** Evaluation of non-AWS and local AI providers for Stage 2 real-AI integration without modifying the frozen `/api/v1` contract (`D-027`) or weakening anti-fabrication guarantees (`D-023`, `D-025`, `D-026`).  
**Implementation Status (Updated 2026-12-18):**
- **Implemented & Live-Verified (Local-First, Zero-Cost):** `local_whisper` (`LocalWhisperTranscriptionService` via `faster-whisper`, `small`, `cpu`, `int8`), `ollama` visual analysis (`OllamaVisualAnalysisService` via Ollama `0.40.23` `/api/chat`, `qwen2.5vl:3b`, 4-frame batches, `OLLAMA_NUM_CTX=8192`), and `ollama` recipe generation (`OllamaRecipeGenerationService`, `qwen2.5:3b`, strict required-field JSON Schema + unchanged `validate_and_build_recipe_response()`), plus `CLOUD_AI_ENABLED=false` / `PAID_AI_ENABLED=false` / `ALLOW_CLOUD_FALLBACK=false` guardrails. Full spoken-video API-to-Worker E2E verified (`STAGE2_FULL_E2E_PASSED`, `99.859s`).
- **Planned / Not Implemented (Cloud Non-AWS):** Groq Whisper, Google Gemini, OpenAI, Anthropic, Deepgram, and Sarvam AI remain evaluation candidates only — **no paid API keys configured and zero paid API calls made**.

---

## 1. Existing Provider Abstractions in `backend/`

Andaaz Se already isolates all external AI providers behind strict Python `Protocol` interfaces and configuration factories in `backend/app/services/`:

| Pipeline Stage | Protocol & Factory | Current `mock` Default | Existing AWS Adapter | Core Contract Preserved |
|---|---|---|---|---|
| **Speech Transcription** | `TranscriptionService` (`transcription_factory.py`) | `MockTranscriptionService` | `AWSTranscribeService` (`hi-IN`, FLAC) | `TranscriptDocument` (`videos/{video_id}/transcript.json`), word/segment timestamps, `confidence: float \| null`, `is_silent` |
| **Multimodal Visual Analysis** | `VisualAnalysisService` (`visual_analysis_factory.py`) | `MockVisualAnalysisService` | `AWSBedrockVisualAnalysisService` (Converse JPEG batches) | `VisualAnalysisDocument` (`videos/{video_id}/visual_analysis.json`), manifest-anchored timestamps, `visual_confidence: float \| null` |
| **Speech–Visual Alignment** | `DeterministicAlignmentService` (`alignment.py`) | Deterministic (no AI call) | Deterministic (no AI call) | `AlignmentDocument` (`videos/{video_id}/alignment.json`), `alignment_score` heuristic, `alignment_confidence = null` |
| **Evidence-Grounded Recipe Generation** | `RecipeGenerationService` (`recipe_generation_factory.py`) | `MockRecipeGenerationService` | `BedrockRecipeGenerationService` (Converse JSON) | `validate_and_build_recipe_response()` strict source-evidence validator, `D-027` public schema |

Because every stage already communicates via `VideoStorage` JSON artifacts and Pydantic v2 validation, adding Stage 2 providers requires **zero changes to `frontend/`, `contracts/`, SQLite schema, or the worker state machine** — only new provider classes selected by `TRANSCRIPTION_PROVIDER`, `VISUAL_ANALYSIS_PROVIDER`, and `RECIPE_GENERATION_PROVIDER`.

---

## 2. Evaluation Criteria & Baseline Workload

All cost and latency figures below assume a representative **3-minute (180s) Indian home-cooking video**:
- **Audio:** 3 minutes of 16 kHz mono FLAC (`videos/{video_id}/audio/audio.flac`), Hindi/Hinglish code-switched speech (*"do chammach tel, thoda jeera, namak swaad anusaar, andaaz se bhun lijiye"*).
- **Frames:** Up to `60` JPEG frames (`1280px` max width, ~120 KB avg, sampled every 2–3s per `D-020`), sent in batches of 8 frames (`≤ 8` multimodal requests).
- **Recipe Generation:** 1 structured JSON synthesis call (~4,000–8,000 input tokens of aligned transcript + visual observations; ~1,500–2,500 output tokens).

---

## 3. Speech Transcription (Hindi / Hinglish) Comparison

| Provider | Hindi / Hinglish Quality | Word / Segment Timestamps | Est. Cost / 3-min Video | Latency (3-min Audio) | Free Tier & Auth | Data Privacy & Retention | Rate Limits & Reliability |
|---|---|---|---|---|---|---|---|
| **Google Gemini 2.5 Flash (Audio Input)** | Very strong on Hinglish code-switching (Devanagari + Romanized Hindi) | Segment-level timestamps via structured JSON (less exact word-level timing than dedicated ASR) | ~\$0.003–\$0.006 (paid) / \$0 (free tier) | 4–10s | Free tier available via Google AI Studio (`GEMINI_API_KEY`) | Free tier prompts/media may be used for product improvement; Paid tier does **not** train on customer data | Free tier: strict RPM/RPD limits; Paid tier: high throughput |
| **Groq Whisper (`whisper-large-v3-turbo` / `whisper-large-v3`)** | Strong on Hindi/Hinglish (`whisper-large-v3` > `turbo` for Hinglish accuracy) | Native `verbose_json` with segment + word-level timestamps & logprobs | ~\$0.002–\$0.006 (`\$0.04–\$0.111/hr`) | **1–3s** (ultra-fast) | Generous free developer tier (`GROQ_API_KEY`) | Zero data retention by default on API (configurable in console) | Free tier: ~20 RPM / 7,200 audio sec/day; 25 MB file cap (16kHz mono FLAC for 3 min is ~2–4 MB, well within cap) |
| **OpenAI Whisper / `gpt-4o-mini-transcribe` / `whisper-1`** | Very good Hindi/Hinglish (`gpt-4o-transcribe` best on Hinglish) | `whisper-1`: native word + segment timestamps (`verbose_json`); `gpt-4o-*-transcribe`: text/segment | ~\$0.009–\$0.018 (`\$0.003–\$0.006/min`) | 4–10s | No ongoing free tier (paid API key `OPENAI_API_KEY`) | API data not used for training by default; 30-day abuse-monitoring retention (ZDR on enterprise) | High reliability, standard tier RPM limits |
| **Deepgram Nova-2 / Nova-3 (`hi` / `multi`)** | Strong Hindi & code-switched `hi-Latn` support | Native word-level timestamps, confidence scores, punctuation, diarization | ~\$0.013–\$0.018 (`\$0.0043–\$0.0059/min`) | 2–5s | \$200 free starter credit (`DEEPGRAM_API_KEY`) | Opt-out of model training available; EU/US endpoints | Very reliable streaming & batch ASR |
| **Sarvam AI (`saarika:v2.5` / `saaras`)** | Purpose-built for Indian languages & Hinglish code-switching | Segment timestamps | ~\$0.015–\$0.025 (INR-priced) | 3–8s | Free starter credits (`SARVAM_API_KEY`) | India-focused API; review terms before private family videos | Good for Indic; smaller global infra than hyperscalers |
| **Local `faster-whisper` (`large-v3-turbo` / `medium`)** | Good Hindi/Hinglish (`large-v3` best; `medium` moderate) | Native word + segment timestamps + token probabilities | **\$0.00** (local CPU/GPU) | 15–90s on CPU; 3–8s on NVIDIA GPU | 100% free, **no API key**, offline | **100% private** — audio never leaves the user's machine | Zero rate limits; requires 2–4 GB RAM/VRAM & model download |

### Transcription Recommendation for Stage 2
- **Primary Cloud Option (Fastest & Lowest Cost):** **Groq `whisper-large-v3`** (or **Deepgram Nova-2/3** if explicit word-level confidence scores are prioritized). Returns real timestamps in 1–3s, handles 3-minute FLAC easily under the 25 MB limit, and has zero-retention defaults.
- **Primary Offline / Zero-Cost Option:** **Local `faster-whisper`** (`TRANSCRIPTION_PROVIDER=local_whisper`) for 100% private home-cooking videos with zero API key or cloud egress.

---

## 4. Multimodal Visual Analysis & Evidence-Grounded Recipe Generation Comparison

| Provider / Model | Multimodal Frame Understanding (60 frames / 8-frame batches) | Structured JSON Output Reliability | Est. Cost / 3-min Video (Visual + Recipe) | Total Latency (Visual + Recipe) | Free Tier & Auth | Data Privacy & Retention | Rate Limits & Reliability |
|---|---|---|---|---|---|---|---|
| **Google Gemini (`gemini-2.5-flash`)** | Native multi-image & video support; strong Indian kitchen/ingredient recognition | Native `response_schema` (JSON Schema) enforcement | **~\$0.015–\$0.035** (paid) / **\$0** (free tier) | 10–25s | Free tier via AI Studio (`GEMINI_API_KEY`); pay-as-you-go billing optional | **Caution:** Free tier may log/train on inputs; Paid API tier does **not** train on customer data | Free tier: low RPM (5–15 RPM, requires batch pacing); Paid tier: high RPM |
| **OpenAI (`gpt-4o-mini` / `gpt-4.1-mini`)** | Strong vision understanding across batched JPEG frames | Industry-leading `json_schema` strict Structured Outputs | ~\$0.025–\$0.070 (`mini` models) | 12–25s | Paid API key (`OPENAI_API_KEY`) | API inputs not used for training by default (30-day abuse log) | Very high reliability and predictable rate limits |
| **Anthropic (`claude-sonnet-4` / `claude-3-5-haiku` / `3-7-sonnet`)** | Best-in-class instruction following & anti-hallucination adherence | Very strong via tool-use / JSON schema prompting (mirrors Bedrock Converse directly!) | ~\$0.04–\$0.18 (Haiku vs Sonnet) | 15–30s | Paid API key (`ANTHROPIC_API_KEY`) | API inputs not used for training by default | High reliability; prompt design transfers **1:1** to Stage 3 Amazon Bedrock Claude |
| **Local Ollama (`qwen2.5vl:7b` / `llama3.2-vision:11b`)** | Moderate cooking-frame recognition; struggles on subtle Indian spices | JSON mode available, higher schema-retry rate | **\$0.00** (local GPU) | 45–180s (requires 8–16 GB VRAM) | 100% free, offline, no API key | **100% private** — frames never leave localhost | Zero rate limits; hardware-dependent (too slow on CPU-only laptops) |

---

## 5. Recommended Stage 2 Provider Architecture

### Recommended Default Stack (Best Cost / Quality / Migration Symmetry)

| Stage | Recommended Stage 2 Provider | Config Value | Estimated Cost / 3-min Video | Why |
|---|---|---|---|---|
| **Media Extraction** | Local FFmpeg / ffprobe *(already implemented)* | `PIPELINE_MODE=standard` | \$0.00 | Deterministic, exact `pts_time` timestamps |
| **Transcription** | **Groq Whisper `whisper-large-v3`** *(or local `faster-whisper` for offline privacy)* | `TRANSCRIPTION_PROVIDER=groq_whisper` *(or `local_whisper`)* | \$0.00–\$0.006 | Real word/segment timestamps, 1–3s latency, Hinglish-capable, zero-retention |
| **Visual Analysis** | **Google Gemini `gemini-2.5-flash` (Paid tier)** *or* **OpenAI `gpt-4.1-mini`** | `VISUAL_ANALYSIS_PROVIDER=gemini` *(or `openai`)* | \$0.015–\$0.045 | High-accuracy multi-frame JPEG batching + strict JSON Schema |
| **Alignment** | Deterministic engine *(already implemented)* | Built-in | \$0.00 | Zero AI cost, repeatable, `alignment_confidence = null` |
| **Recipe Generation** | **Google Gemini `gemini-2.5-flash`** *or* **Anthropic Claude** | `RECIPE_GENERATION_PROVIDER=gemini` *(or `anthropic`)* | \$0.003–\$0.020 | Strict JSON Schema output, passes `validate_and_build_recipe_response()` |
| **Total per 3-min Video** | — | — | **~\$0.02–\$0.07** (paid) / **\$0.00** (local/free tier) | ~90% cheaper than unbatched full-video calls |

### Mandatory Architectural Guardrails for Stage 2 Implementation

1. **Preserve Existing Factories & Mock Providers:**
   - Extend `TRANSCRIPTION_PROVIDER`, `VISUAL_ANALYSIS_PROVIDER`, and `RECIPE_GENERATION_PROVIDER` enums in `backend/app/config.py` without removing `mock` or `aws_*`.
   - Default remains `mock` so Stage 1 local development and CI tests never require API keys.
2. **Zero Silent Fallback to Mock:**
   - If a configured real AI provider fails (401 invalid key, 429 rate limit, 503 outage, malformed JSON), the worker **must** classify it as retryable or permanent failure and surface the error via `GET /api/v1/jobs/{job_id}`. It must **never** silently substitute mock output when a real provider was requested.
3. **Explicit Provenance & Honest Uncertainty:**
   - Every artifact (`transcript.json`, `visual_analysis.json`) records `provider` and `model_id`.
   - Mock output always carries explicit `MOCK_MODE_NOTICE` warnings; real AI output must pass the exact same `validate_and_build_recipe_response()` anti-fabrication checks (no invented quantities for *"andaaz se"* / *"swaad anusaar"*, no invented confidence scores, `alignment_confidence = null`, manifest-anchored timestamps).
4. **Secret Safety:**
   - API keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`) loaded exclusively from environment / git-ignored `backend/.env`, never hardcoded or logged.
5. **Privacy Note for Family Videos:**
   - Do **not** use free-tier endpoints whose Terms of Service permit model training on user uploads for real private family videos. Use paid zero-training API tiers or local `faster-whisper` + Ollama for private footage.

---

## 6. Owner Approval Required Before Stage 2 Implementation

Before writing any Stage 2 provider code or running live API calls, please confirm:
1. Preferred Stage 2 transcription provider (`groq_whisper`, `local_whisper`, `deepgram`, or `openai_whisper`).
2. Preferred Stage 2 multimodal & recipe generation provider (`gemini` paid/free tier, `openai`, `anthropic`, or `ollama`).
3. Whether privacy requires paid zero-training tiers or local-only execution.
