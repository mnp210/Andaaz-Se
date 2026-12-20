"""Multimodal cooking visual-analysis services: offline mock and Amazon Bedrock Converse API."""

from datetime import UTC, datetime
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any, Protocol

import boto3
from boto3.exceptions import Boto3Error
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
)
from pydantic import ValidationError

from app.errors import StorageError
from app.schemas.media import ExtractedFrameArtifact, MediaArtifactManifest
from app.schemas.visual_analysis import (
    VisualAnalysisDocument,
    VisualEvidenceFrame,
    VisualObservation,
    validate_observations_against_manifest,
)
from app.services.storage import VideoStorage
from app.services.storage_keys import InvalidStorageKeyError, visual_analysis_key

logger = logging.getLogger(__name__)

ANALYSIS_VERSION = "1.0"

_AWS_ERRORS: tuple[type[BaseException], ...] = (
    ClientError,
    BotoCoreError,
    Boto3Error,
)

_RETRYABLE_BEDROCK_CODES = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "ModelTimeoutException",
        "ServiceUnavailableException",
        "ServiceUnavailable",
        "InternalServerException",
        "InternalFailure",
        "InternalError",
        "RequestTimeout",
        "ExpiredTokenException",
        "ExpiredToken",
    }
)

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

VISUAL_ANALYSIS_SYSTEM_PROMPT = (
    "You are an objective visual analyzer for Indian home-cooking videos. "
    "Examine ONLY the supplied timestamped video frames and return strictly valid JSON.\n"
    "Rules:\n"
    "1. Describe only directly visible cooking actions (e.g., chopping, heating, adding_ingredients, stirring, frying, cooking, garnishing).\n"
    "2. List only clearly visible ingredients and utensils; never guess ingredients that cannot be visually identified.\n"
    "3. NEVER invent or guess ingredient quantities or measurements.\n"
    "4. NEVER invent events between frames; preserve uncertainty in descriptions or warnings.\n"
    "5. Reference ONLY exact supplied frame_key values from the user message in evidence_frames. Never invent, abbreviate, or use placeholder paths.\n"
    "6. Set visual_confidence to null whenever confidence is unavailable or uncertain; never fabricate certainty.\n"
    "7. Never output literal placeholder strings like '...' in any field. If no cooking action is clearly visible in the batch, return an empty observations list and explain briefly in warnings.\n"
    "8. Respond ONLY with a JSON object having keys 'observations' (array) and 'warnings' (array of strings). "
    "Each observation must include: observation_id, start_time, end_time, action, description, "
    "visible_ingredients, visible_utensils, visual_confidence, and evidence_frames "
    "(non-empty array of objects with numeric timestamp and an exact supplied frame_key string)."
)

_MOCK_COOKING_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "action": "chopping",
        "description": "Mock visual observation: chopping boiled potatoes and fresh herbs on a cutting board.",
        "visible_ingredients": ["boiled potatoes", "fresh coriander"],
        "visible_utensils": ["knife", "cutting board"],
    },
    {
        "action": "adding_ingredients",
        "description": "Mock visual observation: adding cumin seeds and yellow spice powder into warm oil/ghee in a kadhai.",
        "visible_ingredients": ["cumin seeds", "yellow spice powder (likely turmeric)"],
        "visible_utensils": ["kadhai", "spoon"],
    },
    {
        "action": "stirring",
        "description": "Mock visual observation: stirring diced potatoes in a kadhai with a metal spatula.",
        "visible_ingredients": ["cubed potatoes", "spices"],
        "visible_utensils": ["kadhai", "metal spatula"],
    },
    {
        "action": "frying",
        "description": "Mock visual observation: shallow-frying spiced potatoes until edges appear lightly browned.",
        "visible_ingredients": ["spiced potatoes"],
        "visible_utensils": ["kadhai", "metal spatula"],
    },
    {
        "action": "cooking",
        "description": "Mock visual observation: finishing cooked jeera aloo on low flame and garnishing with green leaves.",
        "visible_ingredients": ["cooked potatoes", "chopped green leaves"],
        "visible_utensils": ["kadhai"],
    },
)


class VisualAnalysisError(Exception):
    """Structured base error for visual-analysis failures with retry classification."""

    def __init__(
        self,
        public_message: str,
        *,
        error_code: str,
        retryable: bool = False,
    ) -> None:
        super().__init__(public_message)
        self.public_message = public_message
        self.error_code = error_code
        self.retryable = retryable


class VisualAnalysisConfigurationError(VisualAnalysisError):
    """Raised for missing model ID, access denied, invalid credentials, or bad settings."""

    def __init__(
        self,
        public_message: str = "Visual analysis service is not configured correctly.",
        *,
        error_code: str = "VISUAL_ANALYSIS_CONFIGURATION_ERROR",
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=False)


class VisualFrameMissingError(VisualAnalysisError):
    """Raised when an extracted frame referenced by the manifest is missing from storage."""

    def __init__(self) -> None:
        super().__init__(
            "An extracted video frame referenced by the manifest could not be found.",
            error_code="VISUAL_FRAME_MISSING",
            retryable=False,
        )


class VisualAnalysisUnavailableError(VisualAnalysisError):
    """Raised on Bedrock throttling, timeouts, network errors, or transient 5xx responses."""

    def __init__(
        self,
        public_message: str = "Visual analysis service is temporarily unavailable.",
        *,
        error_code: str = "VISUAL_ANALYSIS_UNAVAILABLE",
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=True)


class VisualAnalysisTruncatedError(VisualAnalysisError):
    """Raised when the Bedrock model stops due to max_tokens truncation."""

    def __init__(self) -> None:
        super().__init__(
            "Visual analysis model response was truncated before completion.",
            error_code="VISUAL_ANALYSIS_TRUNCATED",
            retryable=False,
        )


class VisualAnalysisMalformedOutputError(VisualAnalysisError):
    """Raised when provider output is invalid JSON, missing fields, or has invalid frame references."""

    def __init__(
        self,
        public_message: str = "Visual analysis provider returned malformed output.",
        *,
        error_code: str = "VISUAL_ANALYSIS_MALFORMED_OUTPUT",
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=False)


def build_empty_visual_analysis(
    *,
    video_id: str,
    provider: str = "none",
    model_id: str | None = None,
    warning: str = "NO_EXTRACTED_FRAMES: Media manifest contains no extracted frames for visual analysis.",
) -> VisualAnalysisDocument:
    """Build a schema-valid empty visual-analysis document when no frames exist."""
    effective_provider = (
        provider if provider in {"mock", "aws_bedrock", "ollama", "none"} else "none"
    )
    return VisualAnalysisDocument(
        video_id=video_id,
        provider=effective_provider,  # type: ignore[arg-type]
        model_id=model_id,
        analysis_version=ANALYSIS_VERSION,
        created_at=datetime.now(UTC).isoformat(),
        observations=[],
        warnings=[warning],
    )


def load_visual_analysis(
    storage: VideoStorage,
    video_id: str,
) -> VisualAnalysisDocument | None:
    """Read and validate videos/{video_id}/visual_analysis.json through VideoStorage, if present."""
    try:
        key = visual_analysis_key(video_id)
    except InvalidStorageKeyError:
        return None
    if not storage.exists(key):
        return None
    try:
        with storage.local_copy(key) as local_path:
            raw_text = local_path.read_text(encoding="utf-8")
        return VisualAnalysisDocument.model_validate_json(raw_text)
    except (ValidationError, UnicodeDecodeError) as exc:
        raise VisualAnalysisMalformedOutputError(
            "Stored visual analysis artifact failed schema validation."
        ) from exc


def store_and_verify_visual_analysis(
    storage: VideoStorage,
    document: VisualAnalysisDocument,
    *,
    temp_dir: str | Path | None = None,
) -> str:
    """Persist a validated VisualAnalysisDocument via VideoStorage and verify readback."""
    validated = VisualAnalysisDocument.model_validate(document.model_dump(mode="python"))
    target_key = visual_analysis_key(validated.video_id)

    fd, tmp_name = tempfile.mkstemp(
        prefix="andaaz_visual_",
        suffix=".json",
        dir=str(temp_dir) if temp_dir else None,
    )
    tmp_path = Path(tmp_name)
    uploaded = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(validated.model_dump_json(indent=2))

        storage.put_file(target_key, tmp_path, content_type="application/json")
        uploaded = True

        verified = load_visual_analysis(storage, validated.video_id)
        if verified is None or verified.video_id != validated.video_id:
            raise VisualAnalysisMalformedOutputError(
                "Persisted visual analysis artifact could not be verified after upload."
            )
        return target_key
    except Exception:
        if uploaded:
            try:
                storage.delete(target_key)
            except StorageError:
                logger.warning("Best-effort cleanup of unverified visual analysis failed.")
        raise
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Failed to remove temporary visual analysis staging file.")


def translate_bedrock_error(exc: BaseException, operation: str) -> VisualAnalysisError:
    """Map boto3/botocore Bedrock exceptions to safe VisualAnalysisError without leaking secrets."""
    code = "unknown"
    http_status: int | None = None

    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", "unknown"))
        http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    elif isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
        code = type(exc).__name__
        logger.warning("Bedrock %s failed (aws_error_code=%s)", operation, code)
        return VisualAnalysisConfigurationError()

    logger.warning(
        "Bedrock %s failed (aws_error_code=%s, http_status=%s, error_type=%s)",
        operation,
        code,
        http_status,
        type(exc).__name__,
    )

    if code in _RETRYABLE_BEDROCK_CODES or (http_status is not None and http_status >= 500):
        return VisualAnalysisUnavailableError()
    if isinstance(exc, ClientError):
        return VisualAnalysisConfigurationError()
    return VisualAnalysisUnavailableError()


def _parse_converse_json_response(
    response: dict[str, Any],
    *,
    batch_frames: list[ExtractedFrameArtifact],
) -> tuple[list[VisualObservation], list[str]]:
    """Validate and normalize a single Bedrock Converse response against its supplied batch frames."""
    if not isinstance(response, dict):
        raise VisualAnalysisMalformedOutputError()

    stop_reason = str(response.get("stopReason") or "").strip().lower()
    if stop_reason == "max_tokens":
        raise VisualAnalysisTruncatedError()

    output = response.get("output")
    message = output.get("message") if isinstance(output, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list) or not content:
        raise VisualAnalysisMalformedOutputError(
            "Visual analysis response did not include content blocks."
        )

    text_parts = [
        str(block["text"]).strip()
        for block in content
        if isinstance(block, dict) and isinstance(block.get("text"), str) and block["text"].strip()
    ]
    if not text_parts:
        raise VisualAnalysisMalformedOutputError(
            "Visual analysis response did not include a text JSON payload."
        )

    raw_text = "\n".join(text_parts).strip()
    cleaned_text = _JSON_FENCE_RE.sub("", raw_text).strip()

    try:
        parsed = json.loads(cleaned_text)
    except json.JSONDecodeError as exc:
        raise VisualAnalysisMalformedOutputError(
            "Visual analysis model returned invalid JSON."
        ) from exc

    if not isinstance(parsed, dict) or "observations" not in parsed:
        raise VisualAnalysisMalformedOutputError(
            "Visual analysis JSON is missing required 'observations' field."
        )

    raw_obs = parsed.get("observations")
    if not isinstance(raw_obs, list):
        raise VisualAnalysisMalformedOutputError(
            "Visual analysis 'observations' must be a list."
        )

    raw_warnings = parsed.get("warnings", [])
    if not isinstance(raw_warnings, list):
        raise VisualAnalysisMalformedOutputError(
            "Visual analysis 'warnings' must be a list of strings."
        )
    warnings = [str(w).strip() for w in raw_warnings if str(w).strip()]

    try:
        parsed_observations = [VisualObservation.model_validate(item) for item in raw_obs]
        validated_observations = validate_observations_against_manifest(
            parsed_observations,
            batch_frames,
        )
    except (ValidationError, ValueError) as exc:
        raise VisualAnalysisMalformedOutputError(
            "Visual analysis observations failed schema or manifest validation."
        ) from exc

    return validated_observations, warnings


class VisualAnalysisService(Protocol):
    """Pluggable visual-analysis interface implemented by mock and Amazon Bedrock."""

    @property
    def provider_name(self) -> str:
        """Identifier of the visual-analysis provider ('mock' or 'aws_bedrock')."""

    def analyze(
        self,
        *,
        manifest: MediaArtifactManifest,
        storage: VideoStorage,
    ) -> VisualAnalysisDocument:
        """Analyze extracted manifest frames via VideoStorage and return normalized observations."""


class MockVisualAnalysisService:
    """Deterministic offline visual-analysis provider for local development and testing."""

    def __init__(
        self,
        *,
        simulate_failure: Exception | None = None,
    ) -> None:
        self._simulate_failure = simulate_failure

    @property
    def provider_name(self) -> str:
        return "mock"

    def analyze(
        self,
        *,
        manifest: MediaArtifactManifest,
        storage: VideoStorage,
    ) -> VisualAnalysisDocument:
        if self._simulate_failure is not None:
            raise self._simulate_failure

        ordered_frames = sorted(
            manifest.frames,
            key=lambda frame: (frame.timestamp_seconds, frame.frame_id),
        )
        if not ordered_frames:
            return build_empty_visual_analysis(
                video_id=manifest.video_id,
                provider="mock",
                model_id=None,
            )

        # Verify every referenced frame exists through VideoStorage (never silently ignore missing frames)
        for frame in ordered_frames:
            if not storage.exists(frame.storage_key):
                raise VisualFrameMissingError()

        observations: list[VisualObservation] = []
        for idx, frame in enumerate(ordered_frames):
            template = _MOCK_COOKING_TEMPLATES[idx % len(_MOCK_COOKING_TEMPLATES)]
            observations.append(
                VisualObservation(
                    observation_id=f"obs_{idx + 1:03d}",
                    start_time=frame.timestamp_seconds,
                    end_time=frame.timestamp_seconds,
                    action=str(template["action"]),
                    description=str(template["description"]),
                    visible_ingredients=list(template["visible_ingredients"]),
                    visible_utensils=list(template["visible_utensils"]),
                    visual_confidence=None,  # Never fabricate confidence scores in mock mode
                    evidence_frames=[
                        VisualEvidenceFrame(
                            timestamp=frame.timestamp_seconds,
                            frame_key=frame.storage_key,
                        )
                    ],
                )
            )

        validated = validate_observations_against_manifest(observations, ordered_frames)
        return VisualAnalysisDocument(
            video_id=manifest.video_id,
            provider="mock",
            model_id=None,
            analysis_version=ANALYSIS_VERSION,
            created_at=datetime.now(UTC).isoformat(),
            observations=validated,
            warnings=[
                (
                    "MOCK_VISUAL_ANALYSIS_NOTICE: Deterministic offline mock observations "
                    "generated without contacting Amazon Bedrock; confidence scores are null."
                )
            ],
        )


class AWSBedrockVisualAnalysisService:
    """Amazon Bedrock Runtime Converse API adapter for multimodal cooking frame analysis."""

    def __init__(
        self,
        *,
        model_id: str,
        region: str,
        max_frames_per_request: int = 8,
        max_image_bytes: int = 3_500_000,
        max_retries: int = 3,
        timeout_seconds: int = 60,
        bedrock_client: Any | None = None,
    ) -> None:
        if not model_id or not model_id.strip():
            raise ValueError(
                "BEDROCK_MODEL_ID must be configured when VISUAL_ANALYSIS_PROVIDER=aws_bedrock."
            )
        self._model_id = model_id.strip()
        self._region = region
        self._max_frames_per_request = max(1, min(max_frames_per_request, 20))
        self._max_image_bytes = max(1024, max_image_bytes)
        self._max_retries = max(1, max_retries)
        self._timeout_seconds = max(5, timeout_seconds)
        self._bedrock_client = bedrock_client
        self._client_lock = threading.Lock()

    @property
    def provider_name(self) -> str:
        return "aws_bedrock"

    @property
    def model_id(self) -> str:
        return self._model_id

    def _client(self) -> Any:
        if self._bedrock_client is None:
            with self._client_lock:
                if self._bedrock_client is None:
                    session = boto3.session.Session()
                    self._bedrock_client = session.client(
                        "bedrock-runtime",
                        region_name=self._region,
                        config=Config(
                            retries={"max_attempts": self._max_retries, "mode": "standard"},
                            connect_timeout=min(10, self._timeout_seconds),
                            read_timeout=self._timeout_seconds,
                        ),
                    )
        return self._bedrock_client

    def _read_frame_bytes(
        self,
        frame: ExtractedFrameArtifact,
        storage: VideoStorage,
    ) -> bytes:
        if not storage.exists(frame.storage_key):
            raise VisualFrameMissingError()
        with storage.local_copy(frame.storage_key) as local_path:
            payload = local_path.read_bytes()
        if not payload:
            raise VisualFrameMissingError()
        if len(payload) > self._max_image_bytes:
            raise VisualAnalysisConfigurationError(
                "Extracted frame image exceeds configured Bedrock payload limit.",
                error_code="VISUAL_FRAME_TOO_LARGE",
            )
        return payload

    def _build_converse_content(
        self,
        batch_frames: list[ExtractedFrameArtifact],
        storage: VideoStorage,
    ) -> list[dict[str, Any]]:
        content_blocks: list[dict[str, Any]] = [
            {
                "text": (
                    "Analyze the following ordered cooking video frames. "
                    "Use ONLY the exact frame_key and timestamp values provided below."
                )
            }
        ]
        for idx, frame in enumerate(batch_frames, start=1):
            frame_bytes = self._read_frame_bytes(frame, storage)
            content_blocks.append(
                {
                    "text": (
                        f"Frame {idx}: frame_key={frame.storage_key}, "
                        f"timestamp={frame.timestamp_seconds}s"
                    )
                }
            )
            content_blocks.append(
                {
                    "image": {
                        "format": "jpeg",
                        "source": {"bytes": frame_bytes},
                    }
                }
            )
        content_blocks.append(
            {
                "text": (
                    "Return strictly valid JSON with keys 'observations' and 'warnings'. "
                    "Do not invent quantities, timestamps, or confidence scores."
                )
            }
        )
        return content_blocks

    def analyze(
        self,
        *,
        manifest: MediaArtifactManifest,
        storage: VideoStorage,
    ) -> VisualAnalysisDocument:
        ordered_frames = sorted(
            manifest.frames,
            key=lambda frame: (frame.timestamp_seconds, frame.frame_id),
        )
        if not ordered_frames:
            return build_empty_visual_analysis(
                video_id=manifest.video_id,
                provider="aws_bedrock",
                model_id=self._model_id,
            )

        all_observations: list[VisualObservation] = []
        all_warnings: list[str] = []

        # Process frames in bounded sequential batches preserving original timestamp order
        for batch_start in range(0, len(ordered_frames), self._max_frames_per_request):
            batch = ordered_frames[batch_start : batch_start + self._max_frames_per_request]
            content_blocks = self._build_converse_content(batch, storage)

            try:
                response = self._client().converse(
                    modelId=self._model_id,
                    system=[{"text": VISUAL_ANALYSIS_SYSTEM_PROMPT}],
                    messages=[{"role": "user", "content": content_blocks}],
                    inferenceConfig={
                        "temperature": 0.0,
                        "maxTokens": 2048,
                    },
                )
            except _AWS_ERRORS as exc:
                raise translate_bedrock_error(exc, "converse") from None

            batch_obs, batch_warnings = _parse_converse_json_response(
                response,
                batch_frames=batch,
            )
            all_observations.extend(batch_obs)
            for warning in batch_warnings:
                if warning not in all_warnings:
                    all_warnings.append(warning)

        # Re-number deterministically across batches in ascending original timeline order
        all_observations.sort(
            key=lambda obs: (obs.start_time, obs.end_time, obs.observation_id)
        )
        renumbered = [
            obs.model_copy(update={"observation_id": f"obs_{idx:03d}"})
            for idx, obs in enumerate(all_observations, start=1)
        ]

        return VisualAnalysisDocument(
            video_id=manifest.video_id,
            provider="aws_bedrock",
            model_id=self._model_id,
            analysis_version=ANALYSIS_VERSION,
            created_at=datetime.now(UTC).isoformat(),
            observations=renumbered,
            warnings=all_warnings,
        )
