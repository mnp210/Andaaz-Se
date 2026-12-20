"""Local offline Ollama providers for multimodal visual analysis and recipe generation."""

import base64
from datetime import UTC, datetime
import json
import logging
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
    GeneratedRecipeDraft,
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
            observations.append(VisualObservation.model_validate(item))
        except ValidationError as exc:
            raise VisualAnalysisMalformedOutputError(
                "Ollama visual observation failed schema validation."
            ) from exc

    try:
        validated = validate_observations_against_manifest(observations, batch_frames)
    except ValueError as exc:
        raise VisualAnalysisMalformedOutputError(
            "Ollama visual observation referenced an unknown or invalid frame."
        ) from exc

    raw_warnings = parsed.get("warnings", [])
    warnings = (
        [str(w).strip() for w in raw_warnings if str(w).strip()]
        if isinstance(raw_warnings, list)
        else []
    )
    return validated, warnings


def _build_ollama_strict_recipe_schema() -> dict[str, Any]:
    """Return GeneratedRecipeDraft JSON schema with all fields required so small local models emit citations."""
    schema = GeneratedRecipeDraft.model_json_schema()
    if isinstance(schema.get("properties"), dict):
        schema["required"] = list(schema["properties"].keys())
    defs = schema.get("$defs")
    if isinstance(defs, dict):
        for sub_schema in defs.values():
            if isinstance(sub_schema, dict) and isinstance(sub_schema.get("properties"), dict):
                sub_schema["required"] = list(sub_schema["properties"].keys())
    return schema


def _parse_ollama_recipe_json(raw_text: str) -> GeneratedRecipeDraft:
    """Strictly parse Ollama JSON text into GeneratedRecipeDraft without silent repair."""
    cleaned = _JSON_FENCE_RE.sub("", raw_text.strip()).strip()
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

    try:
        return GeneratedRecipeDraft.model_validate(parsed)
    except ValidationError as exc:
        raise RecipeValidationFailedError(
            "Ollama recipe generation payload failed schema validation."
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
        all_observations: list[VisualObservation] = []
        all_warnings: list[str] = []

        for batch_start in range(0, len(ordered_frames), self._max_frames_per_request):
            batch = ordered_frames[batch_start : batch_start + self._max_frames_per_request]
            images_b64 = [
                self._load_frame_b64(frame=frame, storage=storage) for frame in batch
            ]
            frame_index_lines = [
                f"- frame_key={frame.storage_key} | timestamp={frame.timestamp_seconds:.3f}s"
                for frame in batch
            ]
            user_prompt = (
                "Analyze the attached ordered cooking video frames. "
                "Use ONLY the exact frame_key and timestamp values listed below:\n"
                + "\n".join(frame_index_lines)
            )
            payload: dict[str, Any] = {
                "model": self._model_id,
                "stream": False,
                "format": "json",
                "keep_alive": self._keep_alive,
                "options": {"temperature": 0.0, "num_ctx": self._num_ctx},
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
                raise VisualAnalysisTruncatedError()

            batch_obs, batch_warnings = _parse_ollama_visual_json(
                raw_text, batch_frames=batch
            )
            for obs in batch_obs:
                all_observations.append(
                    obs.model_copy(
                        update={"observation_id": f"obs_{len(all_observations) + 1:03d}"}
                    )
                )
            for warning in batch_warnings:
                if warning not in all_warnings:
                    all_warnings.append(warning)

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
        model_id: str = "qwen2.5:3b",
        max_input_chars: int = 48_000,
        timeout_seconds: int = 180,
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
        serialized_evidence = json.dumps(evidence_payload, ensure_ascii=False)
        if len(serialized_evidence) > self._max_input_chars:
            raise RecipeGenerationConfigurationError(
                "Aligned evidence payload exceeds configured max input size for recipe generation.",
                error_code="RECIPE_GENERATION_INPUT_TOO_LARGE",
            )

        payload: dict[str, Any] = {
            "model": self._model_id,
            "stream": False,
            "format": _build_ollama_strict_recipe_schema(),
            "keep_alive": self._keep_alive,
            "options": {"temperature": 0.0, "num_ctx": self._num_ctx},
            "messages": [
                {"role": "system", "content": RECIPE_GENERATION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "Generate a strictly evidence-grounded recipe JSON object from the "
                        "following aligned evidence.\n"
                        "CRITICAL CHECKLIST:\n"
                        "- Every ingredient MUST cite real source_segment_indices (e.g. [0]) and/or source_observation_ids (e.g. ['obs_001']).\n"
                        "- Every step MUST cite real source_segment_indices (e.g. [0]) and set original_speech to the EXACT verbatim text of those segment(s).\n"
                        "- Every step's start_time and end_time MUST equal the exact [min(start_time), max(end_time)] of its referenced source segments and observations.\n"
                        "- If a step cites no visual observation (source_observation_ids: []), set visual_cue: null, visual_confidence: null, and evidence_frame_keys: [].\n"
                        "- Always set alignment_confidence: null. Copy exact confidence or use null if not provided.\n"
                        "- For explicit speech quantities (e.g. '2 tablespoons of oil'), set quantity: 2.0, unit: 'tbsp', quantity_status: 'spoken_explicit'.\n"
                        "- For 'andaaz se' / 'thoda' / 'swaad anusaar' / approximate phrases, set quantity: null, unit: null, and quantity_status: 'andaaz_se_unquantified' or 'swaad_anusaar_unquantified' or 'approximate_unquantified'.\n"
                        "Evidence:\n" + serialized_evidence
                    ),
                },
            ],
        }

        response_payload = self._invoke_chat(payload)
        raw_text, done_reason = _extract_ollama_message_text(response_payload)
        if done_reason == "length":
            raise RecipeGenerationTruncatedError()

        draft = _parse_ollama_recipe_json(raw_text)

        try:
            recipe = validate_and_build_recipe_response(
                draft,
                recipe_id=recipe_id,
                transcript=transcript,
                visual_analysis=visual_analysis,
                alignment=alignment,
            )
        except (ValidationError, ValueError) as exc:
            logger.warning(
                "Ollama generated recipe failed strict evidence validation (recipe_id=%s, error=%s)",
                recipe_id,
                str(exc),
            )
            raise RecipeValidationFailedError(
                "Generated recipe failed strict source-evidence validation."
            ) from exc

        return recipe
