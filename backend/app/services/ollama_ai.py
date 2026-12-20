"""Local offline Ollama providers for multimodal visual analysis and recipe generation."""

import base64
from collections.abc import Callable
from datetime import UTC, datetime
import json
import logging
import math
import re
import time
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import ValidationError

from app.schemas.alignment import AlignmentDocument
from app.schemas.media import ExtractedFrameArtifact, MediaArtifactManifest
from app.schemas.recipe import PersistedRecipe
from app.schemas.recipe_generation import (
    ALLOWED_QUANTITY_STATUSES,
    GeneratedRecipeDraft,
    _compute_expected_speech_confidence,
    _compute_expected_visual_confidence,
    validate_and_build_recipe_response,
)
from app.schemas.transcript import TranscriptDocument
from app.schemas.visual_analysis import (
    VisualAnalysisDocument,
    VisualObservation,
    validate_observations_against_manifest,
)
from app.services.recipe_generation import (
    RECIPE_GENERATION_SYSTEM_PROMPT,
    RecipeGenerationConfigurationError,
    RecipeGenerationTruncatedError,
    RecipeGenerationUnavailableError,
    RecipeInsufficientEvidenceError,
    RecipeValidationFailedError,
    build_evidence_prompt_payload,
)
from app.services.storage import VideoStorage
from app.services.visual_analysis import (
    ANALYSIS_VERSION,
    VISUAL_ANALYSIS_SYSTEM_PROMPT,
    VisualAnalysisConfigurationError,
    VisualAnalysisMalformedOutputError,
    VisualAnalysisTruncatedError,
    VisualAnalysisUnavailableError,
    VisualFrameMissingError,
    build_empty_visual_analysis,
)

logger = logging.getLogger(__name__)

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_CONTEXT_LIMIT_RE = re.compile(
    r"request\s*\((\d+)\s*tokens?\)\s*exceeds\s+the\s+available\s+context\s+size\s*\((\d+)\s*tokens?\)",
    re.IGNORECASE,
)
_MAX_DYNAMIC_NUM_CTX = 32768
_RECIPE_OUTPUT_HEADROOM_TOKENS = 2048
_PLACEHOLDER_TEXT_VALUES = frozenset({"...", "…", "tbd", "n/a", "placeholder"})


def _compute_dynamic_recipe_num_ctx(
    *,
    configured_num_ctx: int,
    system_prompt: str,
    user_prompt: str,
    schema_obj: dict[str, Any],
) -> int:
    """Keep configured num_ctx (e.g. 8192) for GPU speed unless prompt tokens truly exceed it."""
    del schema_obj  # Ollama compiles format JSON Schema as a grammar constraint, not prompt tokens
    prompt_chars = len(system_prompt) + len(user_prompt)
    # Realistic estimate (~3.3 chars/token for compact JSON + text) plus output headroom
    estimated_tokens = math.ceil(prompt_chars / 3.3) + _RECIPE_OUTPUT_HEADROOM_TOKENS
    if estimated_tokens <= configured_num_ctx:
        return configured_num_ctx
    rounded = int(math.ceil(estimated_tokens / 2048.0) * 2048)
    return min(_MAX_DYNAMIC_NUM_CTX, max(configured_num_ctx, rounded))


def _is_placeholder_text(value: str) -> bool:
    return value.strip().lower() in _PLACEHOLDER_TEXT_VALUES


def _build_ollama_visual_batch_schema(
    batch_frames: list[ExtractedFrameArtifact],
) -> dict[str, Any]:
    """Build a strict batch-scoped JSON schema constraining frame_key to supplied frames."""
    allowed_keys = [frame.storage_key for frame in batch_frames]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["observations", "warnings"],
        "properties": {
            "observations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "observation_id",
                        "start_time",
                        "end_time",
                        "action",
                        "description",
                        "visible_ingredients",
                        "visible_utensils",
                        "visual_confidence",
                        "evidence_frames",
                    ],
                    "properties": {
                        "observation_id": {"type": "string", "minLength": 1},
                        "start_time": {"type": "number", "minimum": 0},
                        "end_time": {"type": "number", "minimum": 0},
                        "action": {"type": "string", "minLength": 1},
                        "description": {"type": "string", "minLength": 1},
                        "visible_ingredients": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "visible_utensils": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "visual_confidence": {
                            "type": ["number", "null"],
                            "minimum": 0,
                            "maximum": 1,
                        },
                        "evidence_frames": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["timestamp", "frame_key"],
                                "properties": {
                                    "timestamp": {"type": "number", "minimum": 0},
                                    "frame_key": {
                                        "type": "string",
                                        "enum": allowed_keys,
                                    },
                                },
                            },
                        },
                    },
                },
            },
            "warnings": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
    }


def _normalize_ollama_base_url(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(
            "OLLAMA_BASE_URL must be a valid http(s) URL (e.g., http://localhost:11434)."
        )
    return cleaned


def _extract_ollama_error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict) and isinstance(payload.get("error"), str):
            return payload["error"].strip()
    except Exception:
        pass
    return (response.text or "").strip()[:200]


def _extract_ollama_message_text(payload: dict[str, Any]) -> tuple[str, str]:
    """Return (text_content, done_reason) from an Ollama /api/chat JSON payload."""
    done_reason = str(payload.get("done_reason") or "").strip().lower()
    message = payload.get("message")
    if not isinstance(message, dict):
        return "", done_reason
    content = message.get("content")
    if not isinstance(content, str):
        return "", done_reason
    return content.strip(), done_reason


def _parse_ollama_visual_json(
    raw_text: str,
    *,
    batch_frames: list[ExtractedFrameArtifact],
) -> tuple[list[VisualObservation], list[str]]:
    """Strictly parse and validate Ollama vision JSON output against supplied manifest frames."""
    cleaned = _JSON_FENCE_RE.sub("", raw_text.strip()).strip()
    if not cleaned:
        raise VisualAnalysisMalformedOutputError(
            "Ollama visual analysis returned an empty response."
        )
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise VisualAnalysisMalformedOutputError(
            "Ollama visual analysis returned invalid JSON."
        ) from exc

    if not isinstance(parsed, dict):
        raise VisualAnalysisMalformedOutputError(
            "Ollama visual analysis payload must be a JSON object."
        )

    raw_obs = parsed.get("observations")
    if not isinstance(raw_obs, list):
        raise VisualAnalysisMalformedOutputError(
            "Ollama visual analysis payload must include an 'observations' list."
        )

    observations: list[VisualObservation] = []
    for item in raw_obs:
        try:
            obs = VisualObservation.model_validate(item)
        except ValidationError as exc:
            raise VisualAnalysisMalformedOutputError(
                "Ollama visual observation failed schema validation."
            ) from exc
        if _is_placeholder_text(obs.action) or _is_placeholder_text(obs.description):
            raise VisualAnalysisMalformedOutputError(
                "Ollama visual observation contained placeholder text instead of a real visual description."
            )
        observations.append(obs)

    try:
        validated = validate_observations_against_manifest(observations, batch_frames)
    except ValueError as exc:
        logger.warning(
            "Ollama visual batch frame validation failed (detail=%s, supplied_keys=%s)",
            str(exc),
            [frame.storage_key for frame in batch_frames],
        )
        raise VisualAnalysisMalformedOutputError(
            "Ollama visual observation referenced an unknown or invalid frame."
        ) from exc

    raw_warnings = parsed.get("warnings", [])
    warnings = (
        [
            str(w).strip()
            for w in raw_warnings
            if str(w).strip() and not _is_placeholder_text(str(w))
        ]
        if isinstance(raw_warnings, list)
        else []
    )
    return validated, warnings


def _build_ollama_strict_recipe_schema() -> dict[str, Any]:
    """Return GeneratedRecipeDraft JSON schema with all fields required and valid enums constrained."""
    schema = GeneratedRecipeDraft.model_json_schema()
    allowed_statuses = sorted(ALLOWED_QUANTITY_STATUSES)
    if isinstance(schema.get("properties"), dict):
        schema["required"] = list(schema["properties"].keys())
    defs = schema.get("$defs")
    if isinstance(defs, dict):
        for sub_name, sub_schema in defs.items():
            if not isinstance(sub_schema, dict):
                continue
            props = sub_schema.get("properties")
            if isinstance(props, dict):
                sub_schema["required"] = list(props.keys())
                if "quantity_status" in props:
                    props["quantity_status"] = {
                        "anyOf": [
                            {"type": "string", "enum": allowed_statuses},
                            {"type": "null"},
                        ],
                        "default": None,
                        "title": "Quantity Status",
                    }
                if sub_name == "GeneratedStepDraft" and "alignment_confidence" in props:
                    props["alignment_confidence"] = {
                        "type": "null",
                        "default": None,
                        "title": "Alignment Confidence",
                    }
    return schema


def _extract_json_object_text(raw_text: str) -> str:
    """Strip markdown fences and extract a top-level JSON object if wrapped in explanatory prose."""
    cleaned = _JSON_FENCE_RE.sub("", raw_text.strip()).strip()
    if not cleaned:
        return ""
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return cleaned
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        return cleaned[start : end + 1].strip()
    return cleaned


def _format_pydantic_validation_errors(exc: ValidationError, max_items: int = 4) -> str:
    """Summarize exact failing fields from Pydantic ValidationError for logs and bounded repair."""
    parts: list[str] = []
    for err in exc.errors()[:max_items]:
        loc_tokens = [str(part) for part in err.get("loc", ())]
        loc_str = ".".join(loc_tokens) if loc_tokens else "root"
        msg = str(err.get("msg", "validation error")).replace("Value error, ", "").strip()
        parts.append(f"{loc_str}: {msg}")
    return "; ".join(parts) if parts else "schema validation failed"


def _normalize_ollama_recipe_payload_against_sources(
    parsed: dict[str, Any],
    *,
    transcript: TranscriptDocument | None,
    visual_analysis: VisualAnalysisDocument | None,
) -> dict[str, Any]:
    """Safely ground deterministic derived fields (timestamps, source confidence means, frame keys)
    ONLY for ingredients and steps whose cited source IDs are already verified real.

    Never invents ingredients, quantities, steps, or confidences when sources are missing or null.
    """
    if transcript is None or visual_analysis is None:
        return parsed

    seg_by_idx = {seg.segment_index: seg for seg in transcript.segments}
    obs_by_id = {obs.observation_id: obs for obs in visual_analysis.observations}
    all_valid_frame_keys = {
        ev.frame_key for obs in visual_analysis.observations for ev in obs.evidence_frames
    }

    normalized = dict(parsed)

    # 1. Normalize ingredient confidence mean ONLY when both model & cited sources have non-null confidence
    raw_ings = normalized.get("ingredients")
    if isinstance(raw_ings, list):
        new_ings: list[Any] = []
        for item in raw_ings:
            if not isinstance(item, dict):
                new_ings.append(item)
                continue
            ing_copy = dict(item)
            seg_idxs = ing_copy.get("source_segment_indices")
            obs_ids = ing_copy.get("source_observation_ids")
            if (
                isinstance(seg_idxs, list)
                and isinstance(obs_ids, list)
                and (seg_idxs or obs_ids)
                and all(isinstance(i, int) and not isinstance(i, bool) and i in seg_by_idx for i in seg_idxs)
                and all(isinstance(o, str) and o in obs_by_id for o in obs_ids)
                and isinstance(ing_copy.get("confidence"), (int, float))
                and not isinstance(ing_copy.get("confidence"), bool)
            ):
                ref_segs = [seg_by_idx[i] for i in seg_idxs]
                ref_obs = [obs_by_id[o] for o in obs_ids]
                exp_speech = _compute_expected_speech_confidence(ref_segs, transcript) if ref_segs else None
                exp_vis = _compute_expected_visual_confidence(ref_obs) if ref_obs else None
                valid_sources = [c for c in (exp_speech, exp_vis) if c is not None]
                if valid_sources:
                    # Snap to closest real source mean (only when source itself has real confidence)
                    model_conf = float(ing_copy["confidence"])
                    ing_copy["confidence"] = min(valid_sources, key=lambda c: abs(c - model_conf))
            new_ings.append(ing_copy)
        normalized["ingredients"] = new_ings

    # 2. Normalize step bounds, source confidence means, and manifest frame keys ONLY for verified citations
    raw_steps = normalized.get("steps")
    if isinstance(raw_steps, list):
        new_steps: list[Any] = []
        for item in raw_steps:
            if not isinstance(item, dict):
                new_steps.append(item)
                continue
            step_copy = dict(item)
            seg_idxs = step_copy.get("source_segment_indices")
            obs_ids = step_copy.get("source_observation_ids")
            if (
                isinstance(seg_idxs, list)
                and isinstance(obs_ids, list)
                and (seg_idxs or obs_ids)
                and all(isinstance(i, int) and not isinstance(i, bool) and i in seg_by_idx for i in seg_idxs)
                and all(isinstance(o, str) and o in obs_by_id for o in obs_ids)
            ):
                ref_segs = [seg_by_idx[i] for i in seg_idxs]
                ref_obs = [obs_by_id[o] for o in obs_ids]

                # Anchor start_time / end_time strictly to verified cited source bounds (fixes digit-drop typos)
                if (
                    isinstance(step_copy.get("start_time"), (int, float))
                    and not isinstance(step_copy.get("start_time"), bool)
                    and isinstance(step_copy.get("end_time"), (int, float))
                    and not isinstance(step_copy.get("end_time"), bool)
                ):
                    source_starts = [s.start_time for s in ref_segs] + [o.start_time for o in ref_obs]
                    source_ends = [s.end_time for s in ref_segs] + [o.end_time for o in ref_obs]
                    step_copy["start_time"] = min(source_starts)
                    step_copy["end_time"] = max(source_ends)

                # Snap non-null speech/visual confidence to verified source mean ONLY if source has real confidence
                exp_speech = _compute_expected_speech_confidence(ref_segs, transcript) if ref_segs else None
                if (
                    exp_speech is not None
                    and isinstance(step_copy.get("speech_confidence"), (int, float))
                    and not isinstance(step_copy.get("speech_confidence"), bool)
                ):
                    step_copy["speech_confidence"] = exp_speech

                exp_vis = _compute_expected_visual_confidence(ref_obs) if ref_obs else None
                if (
                    exp_vis is not None
                    and isinstance(step_copy.get("visual_confidence"), (int, float))
                    and not isinstance(step_copy.get("visual_confidence"), bool)
                ):
                    step_copy["visual_confidence"] = exp_vis

                # Align evidence_frame_keys to cited observations ONLY if no unknown/fabricated keys were emitted
                raw_fkeys = step_copy.get("evidence_frame_keys")
                if ref_obs and isinstance(raw_fkeys, list):
                    cleaned_fkeys = [k.strip() for k in raw_fkeys if isinstance(k, str) and k.strip()]
                    if all(k in all_valid_frame_keys for k in cleaned_fkeys):
                        cited_obs_frames: list[str] = []
                        seen_fk: set[str] = set()
                        for obs in ref_obs:
                            for ev in obs.evidence_frames:
                                if ev.frame_key not in seen_fk:
                                    seen_fk.add(ev.frame_key)
                                    cited_obs_frames.append(ev.frame_key)
                        # Keep valid keys belonging to cited obs, or derive from cited obs if mismatched/empty
                        matching = [k for k in cleaned_fkeys if k in seen_fk]
                        step_copy["evidence_frame_keys"] = matching if matching else cited_obs_frames

            new_steps.append(step_copy)
        normalized["steps"] = new_steps

    return normalized


def _parse_ollama_recipe_json(
    raw_text: str,
    *,
    transcript: TranscriptDocument | None = None,
    visual_analysis: VisualAnalysisDocument | None = None,
) -> GeneratedRecipeDraft:
    """Strictly parse Ollama JSON text into GeneratedRecipeDraft with safe source-grounded normalization."""
    cleaned = _extract_json_object_text(raw_text)
    if not cleaned:
        raise RecipeValidationFailedError(
            "Ollama recipe generation returned an empty response."
        )
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise RecipeValidationFailedError(
            "Ollama recipe generation returned invalid JSON."
        ) from exc

    if not isinstance(parsed, dict):
        raise RecipeValidationFailedError(
            "Ollama recipe generation payload must be a JSON object."
        )

    grounded = _normalize_ollama_recipe_payload_against_sources(
        parsed,
        transcript=transcript,
        visual_analysis=visual_analysis,
    )

    try:
        return GeneratedRecipeDraft.model_validate(grounded)
    except ValidationError as exc:
        detail = _format_pydantic_validation_errors(exc)
        raise RecipeValidationFailedError(
            f"Ollama recipe generation payload failed schema validation: {detail}"
        ) from exc


class OllamaVisualAnalysisService:
    """Local offline multimodal cooking visual analysis via Ollama /api/chat."""

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:11434",
        model_id: str = "qwen2.5vl:3b",
        max_frames_per_request: int = 4,
        max_image_bytes: int = 3_500_000,
        timeout_seconds: int = 180,
        max_retries: int = 2,
        keep_alive: str = "0s",
        num_ctx: int = 8192,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not model_id.strip():
            raise ValueError("OLLAMA_VISION_MODEL must be configured for ollama visual analysis.")
        self._base_url = _normalize_ollama_base_url(base_url)
        self._model_id = model_id.strip()
        self._max_frames_per_request = max(1, int(max_frames_per_request))
        self._max_image_bytes = max(1024, int(max_image_bytes))
        self._timeout_seconds = max(5, int(timeout_seconds))
        self._max_retries = max(1, int(max_retries))
        self._keep_alive = keep_alive.strip() or "0s"
        self._num_ctx = max(2048, int(num_ctx))
        self._injected_client = http_client

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_id(self) -> str | None:
        return self._model_id

    def _load_frame_b64(
        self,
        *,
        frame: ExtractedFrameArtifact,
        storage: VideoStorage,
    ) -> str:
        if not storage.exists(frame.storage_key):
            raise VisualFrameMissingError()
        with storage.local_copy(frame.storage_key) as local_path:
            image_bytes = local_path.read_bytes()
        if not image_bytes:
            raise VisualAnalysisMalformedOutputError(
                "Extracted frame image file is empty."
            )
        if len(image_bytes) > self._max_image_bytes:
            raise VisualAnalysisConfigurationError(
                "Extracted frame exceeds configured OLLAMA_MAX_IMAGE_BYTES limit.",
                error_code="VISUAL_FRAME_TOO_LARGE",
            )
        return base64.b64encode(image_bytes).decode("ascii")

    def _invoke_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base_url}/api/chat"
        last_error: Exception | None = None

        for attempt in range(1, self._max_retries + 1):
            try:
                if self._injected_client is not None:
                    response = self._injected_client.post(
                        url, json=payload, timeout=self._timeout_seconds
                    )
                else:
                    with httpx.Client(timeout=self._timeout_seconds) as client:
                        response = client.post(url, json=payload)
            except httpx.TimeoutException as exc:
                last_error = exc
                logger.warning(
                    "Ollama visual request timed out (model=%s, attempt=%s/%s)",
                    self._model_id,
                    attempt,
                    self._max_retries,
                )
                if attempt < self._max_retries:
                    time.sleep(min(2.0, 0.5 * attempt))
                    continue
                raise VisualAnalysisUnavailableError(
                    f"Local Ollama visual analysis timed out for model '{self._model_id}'.",
                    error_code="OLLAMA_TIMEOUT",
                ) from exc
            except httpx.RequestError as exc:
                last_error = exc
                logger.warning(
                    "Ollama visual server unreachable (base_url=%s, error_type=%s, attempt=%s/%s)",
                    self._base_url,
                    type(exc).__name__,
                    attempt,
                    self._max_retries,
                )
                if attempt < self._max_retries:
                    time.sleep(min(2.0, 0.5 * attempt))
                    continue
                raise VisualAnalysisUnavailableError(
                    f"Local Ollama server is unreachable at {self._base_url}. "
                    "Ensure Ollama is installed and running (ollama serve).",
                    error_code="OLLAMA_UNAVAILABLE",
                ) from exc

            if response.status_code == 404:
                detail = _extract_ollama_error_detail(response)
                logger.warning(
                    "Ollama vision model not found (model=%s, status=404)",
                    self._model_id,
                )
                raise VisualAnalysisConfigurationError(
                    f"Local Ollama model '{self._model_id}' is not installed. "
                    f"Run: ollama pull {self._model_id}"
                    + (f" ({detail})" if detail else ""),
                    error_code="OLLAMA_MODEL_NOT_FOUND",
                )
            if 400 <= response.status_code < 500:
                detail = _extract_ollama_error_detail(response)
                logger.warning(
                    "Ollama visual request rejected (model=%s, status=%s, detail=%s)",
                    self._model_id,
                    response.status_code,
                    detail[:120],
                )
                raise VisualAnalysisConfigurationError(
                    f"Local Ollama rejected the visual analysis request (HTTP {response.status_code}).",
                    error_code="OLLAMA_BAD_REQUEST",
                )
            if response.status_code >= 500:
                logger.warning(
                    "Ollama visual server error (model=%s, status=%s, attempt=%s/%s)",
                    self._model_id,
                    response.status_code,
                    attempt,
                    self._max_retries,
                )
                if attempt < self._max_retries:
                    time.sleep(min(2.0, 0.5 * attempt))
                    continue
                raise VisualAnalysisUnavailableError(
                    f"Local Ollama server returned HTTP {response.status_code}.",
                    error_code="OLLAMA_SERVER_ERROR",
                )

            try:
                parsed = response.json()
            except ValueError as exc:
                raise VisualAnalysisMalformedOutputError(
                    "Local Ollama returned non-JSON HTTP response."
                ) from exc
            if not isinstance(parsed, dict):
                raise VisualAnalysisMalformedOutputError(
                    "Local Ollama HTTP response must be a JSON object."
                )
            return parsed

        raise VisualAnalysisUnavailableError(
            f"Local Ollama visual analysis failed after {self._max_retries} attempts.",
            error_code="OLLAMA_UNAVAILABLE",
        ) from last_error

    def analyze(
        self,
        *,
        manifest: MediaArtifactManifest,
        storage: VideoStorage,
        on_batch_progress: Callable[[int, int], None] | None = None,
    ) -> VisualAnalysisDocument:
        if not manifest.frames:
            return build_empty_visual_analysis(
                video_id=manifest.video_id,
                provider="ollama",
                model_id=self._model_id,
            )

        ordered_frames = sorted(
            manifest.frames, key=lambda f: (f.timestamp_seconds, f.frame_id)
        )
        total_batches = math.ceil(len(ordered_frames) / self._max_frames_per_request)
        all_observations: list[VisualObservation] = []
        all_warnings: list[str] = []

        for batch_idx, batch_start in enumerate(
            range(0, len(ordered_frames), self._max_frames_per_request), start=1
        ):
            batch = ordered_frames[batch_start : batch_start + self._max_frames_per_request]
            batch_keys = [frame.storage_key for frame in batch]
            batch_ids = [frame.frame_id for frame in batch]
            if len(set(batch_keys)) != len(batch_keys) or len(set(batch_ids)) != len(batch_ids):
                raise VisualAnalysisConfigurationError(
                    "Extracted frame manifest contains duplicate frame identifiers in batch.",
                    error_code="VISUAL_MANIFEST_DUPLICATE_FRAME",
                )

            images_b64 = [
                self._load_frame_b64(frame=frame, storage=storage) for frame in batch
            ]
            frame_index_lines = [
                f"- frame_key={frame.storage_key} | frame_id={frame.frame_id} | timestamp={frame.timestamp_seconds:.3f}s"
                for frame in batch
            ]
            batch_schema = _build_ollama_visual_batch_schema(batch)
            base_user_prompt = (
                "Analyze the attached ordered cooking video frames. "
                "For every observation, cite ONLY exact frame_key values from the list below "
                "(or return an empty observations array if no cooking action is clearly visible):\n"
                + "\n".join(frame_index_lines)
            )

            max_correction_attempts = 1
            batch_obs: list[VisualObservation] | None = None
            batch_warnings: list[str] = []
            last_malformed_exc: VisualAnalysisMalformedOutputError | None = None
            correction_feedback: str | None = None

            for attempt in range(max_correction_attempts + 1):
                if correction_feedback is None:
                    user_prompt = base_user_prompt
                else:
                    user_prompt = (
                        "Your previous JSON response failed strict manifest validation: "
                        f"{correction_feedback}\n"
                        "Return corrected, strictly valid JSON describing ONLY what is visible in the "
                        "attached frames. Every evidence_frames entry MUST use one of these exact "
                        "supplied frame_key values (never invent or abbreviate paths, and never use '...'):\n"
                        + "\n".join(frame_index_lines)
                        + "\nIf no cooking action is visible, return {\"observations\": [], \"warnings\": []}."
                    )

                payload: dict[str, Any] = {
                    "model": self._model_id,
                    "stream": False,
                    "format": batch_schema,
                    "keep_alive": self._keep_alive,
                    "options": {
                        "temperature": 0.0,
                        "num_ctx": self._num_ctx,
                        "num_predict": 2048,
                    },
                    "messages": [
                        {"role": "system", "content": VISUAL_ANALYSIS_SYSTEM_PROMPT},
                        {
                            "role": "user",
                            "content": user_prompt,
                            "images": images_b64,
                        },
                    ],
                }

                response_payload = self._invoke_chat(payload)
                raw_text, done_reason = _extract_ollama_message_text(response_payload)
                if done_reason == "length":
                    correction_feedback = (
                        "Previous response was truncated. Keep descriptions concise (1 short sentence each) "
                        "and do not repeat observations."
                    )
                    logger.warning(
                        "Ollama visual output truncated (batch=%s, attempt=%s/%s)",
                        batch_idx,
                        attempt + 1,
                        max_correction_attempts + 1,
                    )
                    if attempt >= max_correction_attempts:
                        raise VisualAnalysisTruncatedError()
                    continue

                try:
                    batch_obs, batch_warnings = _parse_ollama_visual_json(
                        raw_text, batch_frames=batch
                    )
                    break
                except VisualAnalysisMalformedOutputError as exc:
                    last_malformed_exc = exc
                    correction_feedback = exc.public_message
                    logger.warning(
                        "Ollama visual output rejected (batch=%s, attempt=%s/%s, reason=%s)",
                        batch_idx,
                        attempt + 1,
                        max_correction_attempts + 1,
                        exc.public_message,
                    )
                    if attempt >= max_correction_attempts:
                        raise

            assert batch_obs is not None
            for obs in batch_obs:
                all_observations.append(
                    obs.model_copy(
                        update={"observation_id": f"obs_{len(all_observations) + 1:03d}"}
                    )
                )
            for warning in batch_warnings:
                if warning not in all_warnings:
                    all_warnings.append(warning)
            if on_batch_progress is not None:
                on_batch_progress(batch_idx, total_batches)

        return VisualAnalysisDocument(
            video_id=manifest.video_id,
            provider="ollama",
            model_id=self._model_id,
            analysis_version=ANALYSIS_VERSION,
            created_at=datetime.now(UTC).isoformat(),
            observations=all_observations,
            warnings=all_warnings,
        )


class OllamaRecipeGenerationService:
    """Local offline evidence-grounded recipe synthesis via Ollama /api/chat."""

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:11434",
        model_id: str = "qwen3:4b-instruct",
        max_input_chars: int = 48_000,
        timeout_seconds: int = 480,
        max_retries: int = 2,
        keep_alive: str = "0s",
        num_ctx: int = 8192,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not model_id.strip():
            raise ValueError("OLLAMA_TEXT_MODEL must be configured for ollama recipe generation.")
        self._base_url = _normalize_ollama_base_url(base_url)
        self._model_id = model_id.strip()
        self._max_input_chars = max(2000, int(max_input_chars))
        self._timeout_seconds = max(5, int(timeout_seconds))
        self._max_retries = max(1, int(max_retries))
        self._keep_alive = keep_alive.strip() or "0s"
        self._num_ctx = max(2048, int(num_ctx))
        self._injected_client = http_client

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_id(self) -> str | None:
        return self._model_id

    def _invoke_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base_url}/api/chat"
        last_error: Exception | None = None

        for attempt in range(1, self._max_retries + 1):
            try:
                if self._injected_client is not None:
                    response = self._injected_client.post(
                        url, json=payload, timeout=self._timeout_seconds
                    )
                else:
                    with httpx.Client(timeout=self._timeout_seconds) as client:
                        response = client.post(url, json=payload)
            except httpx.TimeoutException as exc:
                last_error = exc
                logger.warning(
                    "Ollama recipe generation timed out (model=%s, attempt=%s/%s)",
                    self._model_id,
                    attempt,
                    self._max_retries,
                )
                if attempt < self._max_retries:
                    time.sleep(min(2.0, 0.5 * attempt))
                    continue
                raise RecipeGenerationUnavailableError(
                    f"Local Ollama recipe generation timed out for model '{self._model_id}'.",
                    error_code="OLLAMA_TIMEOUT",
                ) from exc
            except httpx.RequestError as exc:
                last_error = exc
                logger.warning(
                    "Ollama recipe server unreachable (base_url=%s, error_type=%s, attempt=%s/%s)",
                    self._base_url,
                    type(exc).__name__,
                    attempt,
                    self._max_retries,
                )
                if attempt < self._max_retries:
                    time.sleep(min(2.0, 0.5 * attempt))
                    continue
                raise RecipeGenerationUnavailableError(
                    f"Local Ollama server is unreachable at {self._base_url}. "
                    "Ensure Ollama is installed and running (ollama serve).",
                    error_code="OLLAMA_UNAVAILABLE",
                ) from exc

            if response.status_code == 404:
                detail = _extract_ollama_error_detail(response)
                logger.warning(
                    "Ollama text model not found (model=%s, status=404)",
                    self._model_id,
                )
                raise RecipeGenerationConfigurationError(
                    f"Local Ollama model '{self._model_id}' is not installed. "
                    f"Run: ollama pull {self._model_id}"
                    + (f" ({detail})" if detail else ""),
                    error_code="OLLAMA_MODEL_NOT_FOUND",
                )
            if 400 <= response.status_code < 500:
                detail = _extract_ollama_error_detail(response)
                ctx_match = _CONTEXT_LIMIT_RE.search(detail)
                if response.status_code == 400 and ctx_match is not None:
                    required_tokens = int(ctx_match.group(1))
                    current_ctx = int(
                        (payload.get("options") or {}).get("num_ctx", self._num_ctx)
                    )
                    target_ctx = min(
                        _MAX_DYNAMIC_NUM_CTX,
                        int(
                            math.ceil(
                                (required_tokens + _RECIPE_OUTPUT_HEADROOM_TOKENS) / 2048.0
                            )
                            * 2048
                        ),
                    )
                    if target_ctx > current_ctx and attempt < self._max_retries:
                        logger.warning(
                            "Ollama recipe request exceeded num_ctx=%s (needed=%s); retrying with num_ctx=%s",
                            current_ctx,
                            required_tokens,
                            target_ctx,
                        )
                        payload = {
                            **payload,
                            "options": {
                                **(payload.get("options") or {}),
                                "num_ctx": target_ctx,
                            },
                        }
                        continue
                logger.warning(
                    "Ollama recipe request rejected (model=%s, status=%s, detail=%s)",
                    self._model_id,
                    response.status_code,
                    detail[:120],
                )
                raise RecipeGenerationConfigurationError(
                    f"Local Ollama rejected the recipe generation request (HTTP {response.status_code}).",
                    error_code="OLLAMA_BAD_REQUEST",
                )
            if response.status_code >= 500:
                logger.warning(
                    "Ollama recipe server error (model=%s, status=%s, attempt=%s/%s)",
                    self._model_id,
                    response.status_code,
                    attempt,
                    self._max_retries,
                )
                if attempt < self._max_retries:
                    time.sleep(min(2.0, 0.5 * attempt))
                    continue
                raise RecipeGenerationUnavailableError(
                    f"Local Ollama server returned HTTP {response.status_code}.",
                    error_code="OLLAMA_SERVER_ERROR",
                )

            try:
                parsed = response.json()
            except ValueError as exc:
                raise RecipeValidationFailedError(
                    "Local Ollama returned non-JSON HTTP response."
                ) from exc
            if not isinstance(parsed, dict):
                raise RecipeValidationFailedError(
                    "Local Ollama HTTP response must be a JSON object."
                )
            return parsed

        raise RecipeGenerationUnavailableError(
            f"Local Ollama recipe generation failed after {self._max_retries} attempts.",
            error_code="OLLAMA_UNAVAILABLE",
        ) from last_error

    def generate(
        self,
        *,
        recipe_id: str,
        transcript: TranscriptDocument,
        visual_analysis: VisualAnalysisDocument,
        alignment: AlignmentDocument,
    ) -> PersistedRecipe:
        if not transcript.segments and not visual_analysis.observations:
            raise RecipeInsufficientEvidenceError()

        evidence_payload = build_evidence_prompt_payload(
            transcript=transcript,
            visual_analysis=visual_analysis,
            alignment=alignment,
        )
        # Omit verbose evidence_frames paths from the LLM prompt (already duplicated from manifest);
        # verified frame keys are hydrated deterministically from cited source_observation_ids.
        compact_obs = [
            {k: v for k, v in obs.items() if k != "evidence_frames"}
            for obs in evidence_payload.get("visual_observations", [])
        ]
        # Omit duplicated empty/verbose keys inside payload to stay well under local token budgets
        # without dropping any transcript segments, observation IDs, timestamps, or warnings.
        compact_payload: dict[str, Any] = {
            **evidence_payload,
            "visual_observations": compact_obs,
        }
        if not compact_payload.get("unmatched_transcript_segments"):
            compact_payload.pop("unmatched_transcript_segments", None)
        if not compact_payload.get("unmatched_visual_observations"):
            compact_payload.pop("unmatched_visual_observations", None)
        if not compact_payload.get("detected_contradictions"):
            compact_payload.pop("detected_contradictions", None)

        serialized_evidence = json.dumps(
            compact_payload, ensure_ascii=False, separators=(",", ":")
        )
        if len(serialized_evidence) > self._max_input_chars:
            # Second-tier lossless compaction: drop repetitive null fields and keep compact match links
            tight_segs = [
                {k: v for k, v in seg.items() if v is not None}
                for seg in compact_payload.get("transcript_segments", [])
            ]
            tight_obs = [
                {
                    k: v
                    for k, v in obs.items()
                    if v is not None and v != []
                }
                for obs in compact_obs
            ]
            tight_payload = {
                **compact_payload,
                "transcript_segments": tight_segs,
                "visual_observations": tight_obs,
            }
            serialized_evidence = json.dumps(
                tight_payload, ensure_ascii=False, separators=(",", ":")
            )
        if len(serialized_evidence) > self._max_input_chars:
            logger.warning(
                "Compact recipe evidence still exceeds max_input_chars (%s > %s, segments=%s, observations=%s)",
                len(serialized_evidence),
                self._max_input_chars,
                len(transcript.segments),
                len(visual_analysis.observations),
            )
            raise RecipeGenerationConfigurationError(
                "Aligned evidence payload exceeds configured max input size for recipe generation.",
                error_code="RECIPE_GENERATION_INPUT_TOO_LARGE",
            )

        strict_schema = _build_ollama_strict_recipe_schema()
        base_user_prompt = (
            "Generate a strictly evidence-grounded recipe JSON object from the "
            "following aligned evidence.\n"
            "CRITICAL CHECKLIST:\n"
            "- Every ingredient MUST cite real source_segment_indices (e.g. [0]) and/or source_observation_ids (e.g. ['obs_001']).\n"
            "- Every step MUST cite real source_segment_indices (e.g. [0]) and set original_speech to the EXACT verbatim text of those segment(s).\n"
            "- If transcript_segments is empty (visual-only video), set source_segment_indices: [], original_speech: null, speech_confidence: null, and cite real source_observation_ids.\n"
            "- Set evidence_frame_keys: [] (the backend attaches verified manifest frame keys automatically from your cited source_observation_ids).\n"
            "- Group consecutive observations of the same continuous action into concise logical cooking steps (typically 5 to 12 steps) while citing all merged source_observation_ids and their exact combined [min(start_time), max(end_time)] range.\n"
            "- Every step's start_time and end_time MUST equal the exact [min(start_time), max(end_time)] of its referenced source segments and observations.\n"
            "- If a step cites no visual observation (source_observation_ids: []), set visual_cue: null, visual_confidence: null, and evidence_frame_keys: [].\n"
            "- Always set alignment_confidence: null. Copy exact confidence or use null if not provided.\n"
            "- For explicit speech quantities (e.g. '2 tablespoons of oil'), set quantity: 2.0, unit: 'tbsp', quantity_status: 'spoken_explicit'.\n"
            "- For 'andaaz se' / 'thoda' / 'swaad anusaar' / approximate phrases, set quantity: null, unit: null, and quantity_status: 'andaaz_se_unquantified' or 'swaad_anusaar_unquantified' or 'approximate_unquantified'.\n"
            "- Always include warnings when speech is missing, quantities are unobservable/approximate, or observations are uncertain.\n"
            "Evidence:\n" + serialized_evidence
        )

        max_correction_attempts = 1
        correction_feedback: str | None = None

        for attempt in range(max_correction_attempts + 1):
            user_prompt = (
                base_user_prompt
                if correction_feedback is None
                else (
                    "Your previous recipe JSON failed strict evidence validation: "
                    f"{correction_feedback}\n"
                    "Fix ONLY that violation while preserving every rule below.\n"
                    + base_user_prompt
                )
            )
            effective_num_ctx = _compute_dynamic_recipe_num_ctx(
                configured_num_ctx=self._num_ctx,
                system_prompt=RECIPE_GENERATION_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                schema_obj=strict_schema,
            )
            payload: dict[str, Any] = {
                "model": self._model_id,
                "stream": False,
                "think": False,
                "format": strict_schema,
                "keep_alive": self._keep_alive,
                "options": {"temperature": 0.0, "num_ctx": effective_num_ctx},
                "messages": [
                    {"role": "system", "content": RECIPE_GENERATION_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
            }

            response_payload = self._invoke_chat(payload)
            raw_text, done_reason = _extract_ollama_message_text(response_payload)
            if done_reason == "length":
                raise RecipeGenerationTruncatedError()

            try:
                draft = _parse_ollama_recipe_json(
                    raw_text,
                    transcript=transcript,
                    visual_analysis=visual_analysis,
                )
                return validate_and_build_recipe_response(
                    draft,
                    recipe_id=recipe_id,
                    transcript=transcript,
                    visual_analysis=visual_analysis,
                    alignment=alignment,
                )
            except (RecipeValidationFailedError, ValidationError, ValueError) as exc:
                detail_msg = (
                    exc.public_message
                    if isinstance(exc, RecipeValidationFailedError)
                    else str(exc)
                )
                logger.warning(
                    "Ollama generated recipe failed strict evidence validation "
                    "(recipe_id=%s, attempt=%s/%s, error=%s)",
                    recipe_id,
                    attempt + 1,
                    max_correction_attempts + 1,
                    detail_msg,
                )
                correction_feedback = detail_msg
                if attempt >= max_correction_attempts:
                    if isinstance(exc, RecipeValidationFailedError):
                        raise
                    raise RecipeValidationFailedError(
                        "Generated recipe failed strict source-evidence validation."
                    ) from exc

        raise RecipeValidationFailedError(
            "Generated recipe failed strict source-evidence validation."
        )
