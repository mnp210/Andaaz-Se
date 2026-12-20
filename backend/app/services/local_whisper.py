"""Local offline speech transcription using faster-whisper behind TranscriptionService."""

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
import logging
import math
import re
import threading
from typing import Any

from app.schemas.transcript import (
    TranscriptDocument,
    TranscriptItem,
    TranscriptSegment,
)
from app.services.storage import VideoStorage
from app.services.transcription import (
    TranscriptionAudioMissingError,
    TranscriptionConfigurationError,
    TranscriptionUnavailableError,
    build_transcribe_job_name,
)

logger = logging.getLogger(__name__)

_EDGE_PUNCT_RE = re.compile(r"^([^\w\u0900-\u097F]+)?(.*?)([^\w\u0900-\u097F]+)?$")

_LANGUAGE_TO_BCP47: dict[str, str] = {
    "hi": "hi-IN",
    "en": "en-IN",
    "ur": "ur-IN",
    "mr": "mr-IN",
    "gu": "gu-IN",
    "pa": "pa-IN",
    "bn": "bn-IN",
    "ta": "ta-IN",
    "te": "te-IN",
}


def _safe_confidence(raw: Any) -> float | None:
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0.0 or value > 1.0:
        return None
    return round(value, 4)


def _safe_timestamp(raw: Any) -> float | None:
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return round(max(0.0, value), 3)


def _split_word_and_punctuation(raw_word: str) -> tuple[str, str, str]:
    """Separate leading/trailing punctuation from a spoken word without altering script."""
    stripped = raw_word.strip()
    if not stripped:
        return "", "", ""
    match = _EDGE_PUNCT_RE.match(stripped)
    if not match:
        return "", stripped, ""
    leading = (match.group(1) or "").strip()
    core = (match.group(2) or "").strip()
    trailing = (match.group(3) or "").strip()
    return leading, core, trailing


def normalize_faster_whisper_output(
    *,
    video_id: str,
    segments_iter: Iterable[Any],
    info: Any,
    model_id: str,
    device: str,
    compute_type: str,
    configured_language_code: str,
    job_name: str,
) -> TranscriptDocument:
    """Convert faster-whisper segments/words into a schema-validated TranscriptDocument.

    Preserves verbatim spoken text (never translates), keeps punctuation separate from
    spoken words, keeps missing confidence as null, and handles silent audio cleanly.
    """
    items: list[TranscriptItem] = []
    segments: list[TranscriptSegment] = []
    text_parts: list[str] = []

    for seg in segments_iter:
        raw_text = str(getattr(seg, "text", "") or "").strip()
        if not raw_text:
            continue

        seg_start = _safe_timestamp(getattr(seg, "start", None))
        seg_end = _safe_timestamp(getattr(seg, "end", None))
        if seg_start is None or seg_end is None:
            continue
        if seg_end < seg_start:
            seg_end = seg_start

        item_start_index: int | None = None
        item_end_index: int | None = None

        raw_words = getattr(seg, "words", None) or []
        for word_obj in raw_words:
            raw_word_text = str(getattr(word_obj, "word", "") or "")
            leading, core, trailing = _split_word_and_punctuation(raw_word_text)
            if not leading and not core and not trailing:
                continue

            if leading:
                if item_start_index is None:
                    item_start_index = len(items)
                items.append(
                    TranscriptItem(
                        item_type="punctuation",
                        content=leading,
                        start_time=None,
                        end_time=None,
                        confidence=None,
                        speaker_label=None,
                    )
                )
                item_end_index = len(items) - 1

            if core:
                w_start = _safe_timestamp(getattr(word_obj, "start", None))
                w_end = _safe_timestamp(getattr(word_obj, "end", None))
                if w_start is not None and w_end is not None and w_end < w_start:
                    w_end = w_start
                if w_start is None or w_end is None:
                    w_start, w_end = None, None
                w_conf = _safe_confidence(getattr(word_obj, "probability", None))

                if item_start_index is None:
                    item_start_index = len(items)
                items.append(
                    TranscriptItem(
                        item_type="pronunciation",
                        content=core,
                        start_time=w_start,
                        end_time=w_end,
                        confidence=w_conf,
                        speaker_label=None,
                    )
                )
                item_end_index = len(items) - 1

            if trailing:
                if item_start_index is None:
                    item_start_index = len(items)
                items.append(
                    TranscriptItem(
                        item_type="punctuation",
                        content=trailing,
                        start_time=None,
                        end_time=None,
                        confidence=None,
                        speaker_label=None,
                    )
                )
                item_end_index = len(items) - 1

        segments.append(
            TranscriptSegment(
                segment_index=len(segments),
                text=raw_text,
                start_time=seg_start,
                end_time=seg_end,
                speaker_label=None,
                item_start_index=item_start_index,
                item_end_index=item_end_index,
            )
        )
        text_parts.append(raw_text)

    detected_lang = str(getattr(info, "language", "") or "").strip().lower() or None
    detected_prob = _safe_confidence(getattr(info, "language_probability", None))
    duration_sec = _safe_timestamp(getattr(info, "duration", None))
    duration_after_vad_sec = _safe_timestamp(getattr(info, "duration_after_vad", None))

    resolved_language_code = configured_language_code.strip() or "und"
    if detected_lang:
        resolved_language_code = _LANGUAGE_TO_BCP47.get(detected_lang, detected_lang)

    is_silent = len(segments) == 0
    full_text = " ".join(text_parts).strip()

    metadata: dict[str, Any] = {
        "model_id": model_id,
        "device": device,
        "compute_type": compute_type,
        "detected_language": detected_lang,
        "detected_language_probability": detected_prob,
        "audio_duration_seconds": duration_sec,
        "audio_duration_after_vad_seconds": duration_after_vad_sec,
        "task": "transcribe",
        "local_only": True,
    }
    if is_silent:
        metadata["silence_detected"] = True

    return TranscriptDocument(
        video_id=video_id,
        language_code=resolved_language_code,
        transcript_text=full_text,
        is_silent=is_silent,
        items=items,
        segments=segments,
        provider="local_whisper",
        transcription_job_name=job_name,
        completed_at=datetime.now(UTC).isoformat(),
        metadata=metadata,
    )


class LocalWhisperTranscriptionService:
    """Offline local speech transcription powered by faster-whisper (CTranslate2)."""

    def __init__(
        self,
        *,
        model_size_or_path: str = "small",
        device: str = "auto",
        compute_type: str = "int8",
        language_code: str = "hi-IN",
        download_root: str | None = None,
        local_files_only: bool = False,
        storage: VideoStorage | None = None,
        model_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._model_size_or_path = model_size_or_path.strip() or "small"
        self._device = device.strip().lower() or "auto"
        self._compute_type = compute_type.strip() or "int8"
        self._language_code = language_code.strip() or "hi-IN"
        self._download_root = (download_root or "").strip() or None
        self._local_files_only = bool(local_files_only)
        self._storage = storage
        self._model_factory = model_factory
        self._model: Any = None
        self._model_lock = threading.Lock()

    @property
    def provider_name(self) -> str:
        return "local_whisper"

    @property
    def model_id(self) -> str:
        return self._model_size_or_path

    def _get_model(self) -> Any:
        with self._model_lock:
            if self._model is not None:
                return self._model

            factory = self._model_factory
            if factory is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:
                    raise TranscriptionConfigurationError(
                        "Local transcription runtime 'faster-whisper' is not installed. "
                        "Install backend dependencies (pip install -r requirements.txt).",
                        error_code="LOCAL_WHISPER_RUNTIME_MISSING",
                    ) from exc
                factory = WhisperModel

            kwargs: dict[str, Any] = {
                "device": self._device,
                "compute_type": self._compute_type,
                "local_files_only": self._local_files_only,
            }
            if self._download_root:
                kwargs["download_root"] = self._download_root

            try:
                self._model = factory(self._model_size_or_path, **kwargs)
            except (FileNotFoundError, ValueError) as exc:
                logger.warning(
                    "Local Whisper model configuration/load failed (model=%s, device=%s, error_type=%s)",
                    self._model_size_or_path,
                    self._device,
                    type(exc).__name__,
                )
                raise TranscriptionConfigurationError(
                    f"Local Whisper model '{self._model_size_or_path}' could not be loaded. "
                    "Verify LOCAL_WHISPER_MODEL, LOCAL_WHISPER_DEVICE, and local model availability.",
                    error_code="LOCAL_WHISPER_MODEL_UNAVAILABLE",
                ) from exc
            except Exception as exc:
                err_name = type(exc).__name__
                err_lower = str(exc).lower()
                logger.warning(
                    "Local Whisper model initialization failed (model=%s, error_type=%s)",
                    self._model_size_or_path,
                    err_name,
                )
                if (
                    self._local_files_only
                    or "localentrynotfound" in err_name.lower()
                    or "cannot find" in err_lower
                    or "not found" in err_lower
                    or "unsupported" in err_lower
                    or "cuda" in err_lower
                ):
                    raise TranscriptionConfigurationError(
                        f"Local Whisper model '{self._model_size_or_path}' is unavailable for the "
                        f"configured device '{self._device}'. Check local cache or set LOCAL_WHISPER_DEVICE=cpu.",
                        error_code="LOCAL_WHISPER_MODEL_UNAVAILABLE",
                    ) from exc
                raise TranscriptionUnavailableError(
                    f"Failed to download or initialize local Whisper model '{self._model_size_or_path}'.",
                    error_code="LOCAL_WHISPER_DOWNLOAD_FAILED",
                ) from exc

            return self._model

    def transcribe(
        self,
        *,
        video_id: str,
        job_id: str,
        audio_storage_key: str,
        existing_job_name: str | None = None,
        on_job_registered: Callable[[str], None] | None = None,
        on_status_update: Callable[[str], None] | None = None,
    ) -> TranscriptDocument:
        if self._storage is None:
            raise TranscriptionConfigurationError(
                "VideoStorage is required for local_whisper transcription.",
                error_code="LOCAL_WHISPER_STORAGE_MISSING",
            )
        if not self._storage.exists(audio_storage_key):
            raise TranscriptionAudioMissingError()

        job_name = existing_job_name or build_transcribe_job_name(
            "local-whisper", video_id, job_id
        )
        if on_job_registered is not None:
            on_job_registered(job_name)
        if on_status_update is not None:
            on_status_update("in_progress")

        model = self._get_model()

        with self._storage.local_copy(audio_storage_key) as local_audio_path:
            try:
                # task="transcribe" preserves verbatim Hindi/Hinglish without translating to English;
                # condition_on_previous_text=False avoids cross-language hallucination loops on noisy audio.
                segments_iter, info = model.transcribe(
                    str(local_audio_path),
                    task="transcribe",
                    word_timestamps=True,
                    vad_filter=True,
                    condition_on_previous_text=False,
                )
                document = normalize_faster_whisper_output(
                    video_id=video_id,
                    segments_iter=segments_iter,
                    info=info,
                    model_id=self._model_size_or_path,
                    device=self._device,
                    compute_type=self._compute_type,
                    configured_language_code=self._language_code,
                    job_name=job_name,
                )
            except (TranscriptionConfigurationError, TranscriptionUnavailableError):
                raise
            except Exception as exc:
                logger.warning(
                    "Local Whisper transcription execution failed (video_id=%s, error_type=%s)",
                    video_id,
                    type(exc).__name__,
                )
                raise TranscriptionUnavailableError(
                    "Local Whisper transcription failed while processing audio.",
                    error_code="LOCAL_WHISPER_EXECUTION_FAILED",
                ) from exc

        if on_status_update is not None:
            on_status_update("completed")
        return document
