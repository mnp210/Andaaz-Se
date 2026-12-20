"""Speech transcription services: deterministic local mock and Amazon Transcribe batch API."""

from collections.abc import Callable
from datetime import UTC, datetime
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Protocol
from urllib.parse import urlparse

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
from app.schemas.transcript import (
    TranscriptDocument,
    TranscriptItem,
    TranscriptSegment,
    normalize_aws_transcribe_output,
)
from app.services.storage import VideoStorage
from app.services.storage_keys import (
    InvalidStorageKeyError,
    transcribe_raw_key,
    transcript_key,
    validate_s3_key,
)

logger = logging.getLogger(__name__)

_JOB_NAME_SANITIZE_RE = re.compile(r"[^0-9A-Za-z._-]+")
_MAX_TRANSCRIBE_JOB_NAME_LEN = 200

_AWS_ERRORS: tuple[type[BaseException], ...] = (
    ClientError,
    BotoCoreError,
    Boto3Error,
)

_RETRYABLE_AWS_CODES = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "LimitExceededException",
        "InternalFailureException",
        "InternalError",
        "ServiceUnavailableException",
        "ServiceUnavailable",
        "SlowDown",
        "RequestTimeout",
        "ExpiredToken",
        "ExpiredTokenException",
    }
)

_PERMANENT_FAILURE_MARKERS: tuple[str, ...] = (
    "access denied",
    "invalid",
    "unsupported",
    "corrupt",
    "no audio",
    "format",
    "language",
    "bucket",
    "not found",
    "could not be read",
)


class TranscriptionError(Exception):
    """Structured base error for transcription failures with retry classification."""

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


class TranscriptionConfigurationError(TranscriptionError):
    """Raised for invalid credentials, access denied, missing bucket, or bad settings."""

    def __init__(
        self,
        public_message: str = "Transcription service is not configured correctly.",
        *,
        error_code: str = "TRANSCRIPTION_CONFIGURATION_ERROR",
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=False)


class TranscriptionAudioMissingError(TranscriptionError):
    """Raised when the expected extracted audio artifact does not exist in storage."""

    def __init__(self) -> None:
        super().__init__(
            "Extracted audio artifact could not be found.",
            error_code="AUDIO_ARTIFACT_MISSING",
            retryable=False,
        )


class TranscriptionUnavailableError(TranscriptionError):
    """Raised on AWS throttling, network outages, or transient 5xx responses."""

    def __init__(
        self,
        public_message: str = "Transcription service is temporarily unavailable.",
        *,
        error_code: str = "TRANSCRIPTION_UNAVAILABLE",
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=True)


class TranscriptionTimeoutError(TranscriptionError):
    """Raised when polling an external transcription job exceeds TRANSCRIBE_MAX_WAIT_SECONDS."""

    def __init__(self) -> None:
        super().__init__(
            "Speech transcription timed out before completion.",
            error_code="TRANSCRIPTION_TIMEOUT",
            retryable=True,
        )


class TranscriptionJobFailedError(TranscriptionError):
    """Raised when an Amazon Transcribe job transitions to FAILED."""

    def __init__(
        self,
        public_message: str = "Speech transcription job failed.",
        *,
        error_code: str = "TRANSCRIPTION_JOB_FAILED",
        retryable: bool = False,
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=retryable)


class MalformedTranscriptError(TranscriptionError):
    """Raised when provider transcript output is missing, invalid JSON, or fails schema validation."""

    def __init__(
        self,
        public_message: str = "Transcription provider returned malformed output.",
        *,
        error_code: str = "MALFORMED_TRANSCRIPT_OUTPUT",
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=False)


def build_transcribe_job_name(
    prefix: str,
    video_id: str,
    job_id: str,
    *,
    attempt: int | None = None,
) -> str:
    """Build a deterministic AWS Transcribe job name matching ^[0-9a-zA-Z._-]+$ (<=200 chars)."""
    raw = f"{prefix}-{video_id}-{job_id}"
    if attempt is not None:
        raw = f"{raw}-a{attempt}"
    sanitized = _JOB_NAME_SANITIZE_RE.sub("-", raw).strip("-")
    if not sanitized:
        sanitized = f"andaaz-se-{video_id}"
    return sanitized[:_MAX_TRANSCRIBE_JOB_NAME_LEN]


def build_silent_transcript(
    *,
    video_id: str,
    language_code: str,
) -> TranscriptDocument:
    """Build a schema-valid empty transcript document for videos with no audio stream."""
    return TranscriptDocument(
        video_id=video_id,
        language_code=language_code,
        transcript_text="",
        is_silent=True,
        items=[],
        segments=[],
        provider="none",
        transcription_job_name=None,
        completed_at=datetime.now(UTC).isoformat(),
        metadata={"reason": "no_audio_stream"},
    )


def load_transcript(
    storage: VideoStorage,
    video_id: str,
) -> TranscriptDocument | None:
    """Read and validate videos/{video_id}/transcript.json through VideoStorage, if present."""
    try:
        key = transcript_key(video_id)
    except InvalidStorageKeyError:
        return None
    if not storage.exists(key):
        return None
    with storage.local_copy(key) as local_path:
        raw_text = local_path.read_text(encoding="utf-8")
    try:
        return TranscriptDocument.model_validate_json(raw_text)
    except ValidationError as exc:
        raise MalformedTranscriptError(
            "Stored transcript artifact failed schema validation."
        ) from exc


def store_and_verify_transcript(
    storage: VideoStorage,
    transcript: TranscriptDocument,
    *,
    temp_dir: str | Path | None = None,
) -> str:
    """Persist a validated TranscriptDocument via VideoStorage and verify it can be read back."""
    validated = TranscriptDocument.model_validate(transcript.model_dump(mode="python"))
    target_key = transcript_key(validated.video_id)

    fd, tmp_name = tempfile.mkstemp(
        prefix="andaaz_transcript_",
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

        verified = load_transcript(storage, validated.video_id)
        if verified is None or verified.video_id != validated.video_id:
            raise MalformedTranscriptError(
                "Persisted transcript could not be verified after upload."
            )
        return target_key
    except Exception:
        if uploaded:
            try:
                storage.delete(target_key)
            except StorageError:
                logger.warning("Best-effort cleanup of unverified transcript failed.")
        raise
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Failed to remove temporary transcript staging file.")


def translate_transcribe_error(exc: BaseException, operation: str) -> TranscriptionError:
    """Map boto3/botocore exceptions to safe TranscriptionError without leaking AWS secrets."""
    code = "unknown"
    http_status: int | None = None

    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", "unknown"))
        http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    elif isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
        code = type(exc).__name__
        logger.warning("Transcribe %s failed (aws_error_code=%s)", operation, code)
        return TranscriptionConfigurationError()

    logger.warning(
        "Transcribe %s failed (aws_error_code=%s, http_status=%s, error_type=%s)",
        operation,
        code,
        http_status,
        type(exc).__name__,
    )

    if code in _RETRYABLE_AWS_CODES or (http_status is not None and http_status >= 500):
        return TranscriptionUnavailableError()
    if isinstance(exc, ClientError):
        return TranscriptionConfigurationError()
    return TranscriptionUnavailableError()


def _is_transcribe_not_found(exc: ClientError) -> bool:
    code = str(exc.response.get("Error", {}).get("Code", ""))
    message = str(exc.response.get("Error", {}).get("Message", "")).lower()
    if code in {"NotFoundException", "404", "NoSuchKey"}:
        return True
    return code == "BadRequestException" and (
        "couldn't be found" in message or "not found" in message
    )


def _is_transcribe_conflict(exc: ClientError) -> bool:
    code = str(exc.response.get("Error", {}).get("Code", ""))
    return code == "ConflictException"


def _parse_s3_uri_to_bucket_key(uri: str, *, fallback_bucket: str) -> tuple[str, str] | None:
    """Extract (bucket, key) from s3:// or virtual-host/path-style S3 HTTPS URIs."""
    parsed = urlparse(uri)
    if parsed.scheme == "s3":
        bucket = parsed.netloc
        key = parsed.path.lstrip("/")
        return (bucket, key) if bucket and key else None

    if parsed.scheme in {"https", "http"} and parsed.path:
        host = parsed.netloc.lower()
        path = parsed.path.lstrip("/")
        if host.startswith(f"{fallback_bucket.lower()}.s3"):
            return (fallback_bucket, path) if path else None
        if host.startswith("s3.") or host == "s3.amazonaws.com":
            parts = path.split("/", 1)
            if len(parts) == 2 and parts[0] and parts[1]:
                return (parts[0], parts[1])
    return None


class TranscriptionService(Protocol):
    """Pluggable speech-transcription interface implemented by mock and Amazon Transcribe."""

    @property
    def provider_name(self) -> str:
        """Identifier of the transcription provider ('mock' or 'aws_transcribe')."""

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
        """Transcribe an extracted audio artifact into a normalized TranscriptDocument."""


class MockTranscriptionService:
    """Deterministic offline Hindi/Hinglish transcription provider for local dev and tests."""

    def __init__(
        self,
        *,
        language_code: str = "hi-IN",
        storage: VideoStorage | None = None,
        simulate_failure: Exception | None = None,
    ) -> None:
        self._language_code = language_code
        self._storage = storage
        self._simulate_failure = simulate_failure

    @property
    def provider_name(self) -> str:
        return "mock"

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
        if self._storage is not None and not self._storage.exists(audio_storage_key):
            raise TranscriptionAudioMissingError()

        mock_job_name = existing_job_name or build_transcribe_job_name(
            "mock", video_id, job_id
        )
        if on_job_registered is not None:
            on_job_registered(mock_job_name)
        if on_status_update is not None:
            on_status_update("in_progress")

        if self._simulate_failure is not None:
            raise self._simulate_failure

        # Realistic Hinglish cooking speech with explicit sample confidences (and an explicit null)
        sample_items = [
            TranscriptItem(
                item_type="pronunciation",
                content="Kadhai",
                start_time=0.2,
                end_time=0.65,
                confidence=0.96,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="mein",
                start_time=0.65,
                end_time=0.9,
                confidence=0.98,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="do",
                start_time=0.9,
                end_time=1.15,
                confidence=0.95,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="chammach",
                start_time=1.15,
                end_time=1.7,
                confidence=0.92,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="ghee",
                start_time=1.7,
                end_time=2.1,
                confidence=0.94,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="garam",
                start_time=2.1,
                end_time=2.55,
                confidence=0.97,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="karo",
                start_time=2.55,
                end_time=2.95,
                confidence=0.96,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="punctuation",
                content=".",
                start_time=None,
                end_time=None,
                confidence=None,
                speaker_label=None,
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="Ab",
                start_time=3.4,
                end_time=3.65,
                confidence=0.95,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="thodi",
                start_time=3.65,
                end_time=4.05,
                confidence=0.91,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="haldi",
                start_time=4.05,
                end_time=4.55,
                confidence=None,  # Explicitly preserves nullable confidence semantics
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="aur",
                start_time=4.55,
                end_time=4.8,
                confidence=0.97,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="namak",
                start_time=4.8,
                end_time=5.25,
                confidence=0.93,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="swaad",
                start_time=5.25,
                end_time=5.7,
                confidence=0.89,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="anusaar",
                start_time=5.7,
                end_time=6.3,
                confidence=0.9,
                speaker_label="spk_0",
            ),
            TranscriptItem(
                item_type="punctuation",
                content=".",
                start_time=None,
                end_time=None,
                confidence=None,
                speaker_label=None,
            ),
        ]

        segments = [
            TranscriptSegment(
                segment_index=0,
                text="Kadhai mein do chammach ghee garam karo.",
                start_time=0.2,
                end_time=2.95,
                speaker_label="spk_0",
                item_start_index=0,
                item_end_index=7,
            ),
            TranscriptSegment(
                segment_index=1,
                text="Ab thodi haldi aur namak swaad anusaar.",
                start_time=3.4,
                end_time=6.3,
                speaker_label="spk_0",
                item_start_index=8,
                item_end_index=15,
            ),
        ]

        if on_status_update is not None:
            on_status_update("completed")

        return TranscriptDocument(
            video_id=video_id,
            language_code=self._language_code,
            transcript_text=(
                "Kadhai mein do chammach ghee garam karo. "
                "Ab thodi haldi aur namak swaad anusaar."
            ),
            is_silent=False,
            items=sample_items,
            segments=segments,
            provider="mock",
            transcription_job_name=mock_job_name,
            completed_at=datetime.now(UTC).isoformat(),
            metadata={
                "audio_key": audio_storage_key,
                "mock_notice": (
                    "Deterministic local mock transcript generated without contacting Amazon Transcribe."
                ),
            },
        )


class AWSTranscribeService:
    """Amazon Transcribe batch transcription client reading/writing private S3 objects."""

    def __init__(
        self,
        *,
        bucket: str,
        region: str,
        language_code: str = "hi-IN",
        poll_interval_seconds: float = 5.0,
        max_wait_seconds: int = 300,
        job_name_prefix: str = "andaaz-se",
        max_retries: int = 3,
        transcribe_client: Any | None = None,
        s3_client: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not bucket.strip():
            raise ValueError(
                "S3_BUCKET must be configured when using TRANSCRIPTION_PROVIDER=aws_transcribe."
            )
        self._bucket = bucket.strip()
        self._region = region
        self._language_code = language_code
        self._poll_interval = max(poll_interval_seconds, 0.01)
        self._max_wait_seconds = max(max_wait_seconds, 1)
        self._job_name_prefix = job_name_prefix.strip() or "andaaz-se"
        self._max_retries = max(max_retries, 1)
        self._transcribe_client = transcribe_client
        self._s3_client = s3_client
        self._sleep = sleep_fn
        self._client_lock = threading.Lock()

    @property
    def provider_name(self) -> str:
        return "aws_transcribe"

    def _transcribe(self) -> Any:
        if self._transcribe_client is None:
            with self._client_lock:
                if self._transcribe_client is None:
                    session = boto3.session.Session()
                    self._transcribe_client = session.client(
                        "transcribe",
                        region_name=self._region,
                        config=Config(
                            retries={"max_attempts": self._max_retries, "mode": "standard"},
                            connect_timeout=5,
                            read_timeout=30,
                        ),
                    )
        return self._transcribe_client

    def _s3(self) -> Any:
        if self._s3_client is None:
            with self._client_lock:
                if self._s3_client is None:
                    session = boto3.session.Session()
                    self._s3_client = session.client(
                        "s3",
                        region_name=self._region,
                        config=Config(
                            signature_version="s3v4",
                            retries={"max_attempts": self._max_retries, "mode": "standard"},
                            connect_timeout=5,
                            read_timeout=30,
                        ),
                    )
        return self._s3_client

    def _get_job_or_none(self, job_name: str) -> dict[str, Any] | None:
        try:
            resp = self._transcribe().get_transcription_job(
                TranscriptionJobName=job_name
            )
        except ClientError as exc:
            if _is_transcribe_not_found(exc):
                return None
            raise translate_transcribe_error(exc, "get_transcription_job") from None
        except _AWS_ERRORS as exc:
            raise translate_transcribe_error(exc, "get_transcription_job") from None

        job_obj = resp.get("TranscriptionJob") if isinstance(resp, dict) else None
        if not isinstance(job_obj, dict):
            raise MalformedTranscriptError(
                "Amazon Transcribe returned an unexpected job response."
            )
        return job_obj

    def _submit_or_recover_job(
        self,
        *,
        job_name: str,
        audio_storage_key: str,
        output_key: str,
    ) -> dict[str, Any]:
        """Recover an existing Transcribe job if already submitted, otherwise submit a new one."""
        existing = self._get_job_or_none(job_name)
        if existing is not None:
            logger.info(
                "Recovered existing Amazon Transcribe job (job_name=%s, status=%s)",
                job_name,
                existing.get("TranscriptionJobStatus"),
            )
            return existing

        media_uri = f"s3://{self._bucket}/{audio_storage_key}"
        try:
            resp = self._transcribe().start_transcription_job(
                TranscriptionJobName=job_name,
                LanguageCode=self._language_code,
                MediaFormat="flac",
                Media={"MediaFileUri": media_uri},
                OutputBucketName=self._bucket,
                OutputKey=output_key,
            )
        except ClientError as exc:
            if _is_transcribe_conflict(exc):
                recovered = self._get_job_or_none(job_name)
                if recovered is not None:
                    return recovered
            raise translate_transcribe_error(exc, "start_transcription_job") from None
        except _AWS_ERRORS as exc:
            raise translate_transcribe_error(exc, "start_transcription_job") from None

        job_obj = resp.get("TranscriptionJob") if isinstance(resp, dict) else None
        if not isinstance(job_obj, dict):
            return {"TranscriptionJobName": job_name, "TranscriptionJobStatus": "IN_PROGRESS"}
        return job_obj

    def _fetch_raw_output(
        self,
        job_obj: dict[str, Any],
        *,
        expected_output_key: str,
    ) -> dict[str, Any]:
        transcript_info = job_obj.get("Transcript")
        uri = (
            str(transcript_info.get("TranscriptFileUri") or "").strip()
            if isinstance(transcript_info, dict)
            else ""
        )

        target_bucket = self._bucket
        target_key = expected_output_key
        if uri:
            parsed = _parse_s3_uri_to_bucket_key(uri, fallback_bucket=self._bucket)
            if parsed is not None:
                target_bucket, target_key = parsed

        try:
            s3_resp = self._s3().get_object(Bucket=target_bucket, Key=target_key)
            body = s3_resp.get("Body")
            if body is None:
                raise MalformedTranscriptError("Amazon Transcribe output body is empty.")
            raw_bytes = body.read()
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"NoSuchKey", "404", "NotFound"}:
                raise MalformedTranscriptError(
                    "Amazon Transcribe completed but output artifact is missing."
                ) from None
            raise translate_transcribe_error(exc, "get_transcript_output") from None
        except _AWS_ERRORS as exc:
            raise translate_transcribe_error(exc, "get_transcript_output") from None

        try:
            decoded = (
                raw_bytes.decode("utf-8")
                if isinstance(raw_bytes, (bytes, bytearray))
                else str(raw_bytes)
            )
            payload = json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MalformedTranscriptError(
                "Amazon Transcribe output is not valid JSON."
            ) from exc

        if not isinstance(payload, dict):
            raise MalformedTranscriptError(
                "Amazon Transcribe output must be a JSON object."
            )
        return payload

    def _cleanup_raw_output(self, output_key: str) -> None:
        try:
            self._s3().delete_object(Bucket=self._bucket, Key=output_key)
        except _AWS_ERRORS:
            logger.warning("Best-effort cleanup of raw Transcribe output object failed.")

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
        try:
            validated_audio_key = validate_s3_key(audio_storage_key)
        except InvalidStorageKeyError as exc:
            raise TranscriptionConfigurationError(
                "Audio storage key is invalid for Amazon Transcribe."
            ) from exc

        # Confirm the private S3 audio object exists before submitting a paid job
        try:
            self._s3().head_object(Bucket=self._bucket, Key=validated_audio_key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code in {"404", "NoSuchKey", "NotFound"} or (
                status == 404 and code != "NoSuchBucket"
            ):
                raise TranscriptionAudioMissingError() from None
            raise translate_transcribe_error(exc, "head_audio_object") from None
        except _AWS_ERRORS as exc:
            raise translate_transcribe_error(exc, "head_audio_object") from None

        job_name = existing_job_name or build_transcribe_job_name(
            self._job_name_prefix, video_id, job_id
        )
        output_key = transcribe_raw_key(video_id, job_name)

        if on_job_registered is not None:
            on_job_registered(job_name)

        job_obj = self._submit_or_recover_job(
            job_name=job_name,
            audio_storage_key=validated_audio_key,
            output_key=output_key,
        )

        deadline = time.monotonic() + float(self._max_wait_seconds)
        while True:
            status = str(job_obj.get("TranscriptionJobStatus") or "").upper()
            if status == "COMPLETED":
                if on_status_update is not None:
                    on_status_update("completed")
                raw_payload = self._fetch_raw_output(
                    job_obj, expected_output_key=output_key
                )
                try:
                    normalized = normalize_aws_transcribe_output(
                        raw_payload,
                        video_id=video_id,
                        language_code=self._language_code,
                        transcription_job_name=job_name,
                        extra_metadata={"audio_key": validated_audio_key},
                    )
                except (ValueError, ValidationError) as exc:
                    raise MalformedTranscriptError() from exc
                self._cleanup_raw_output(output_key)
                return normalized

            if status == "FAILED":
                if on_status_update is not None:
                    on_status_update("failed")
                failure_reason = str(job_obj.get("FailureReason") or "").lower()
                is_permanent = any(
                    marker in failure_reason for marker in _PERMANENT_FAILURE_MARKERS
                )
                logger.warning(
                    "Amazon Transcribe job failed (job_name=%s, retryable=%s)",
                    job_name,
                    not is_permanent,
                )
                raise TranscriptionJobFailedError(
                    "Speech transcription failed for the uploaded audio.",
                    error_code="TRANSCRIPTION_JOB_FAILED",
                    retryable=not is_permanent,
                )

            if status not in {"QUEUED", "IN_PROGRESS"}:
                raise MalformedTranscriptError(
                    "Amazon Transcribe returned an unexpected job status."
                )

            if on_status_update is not None:
                on_status_update("in_progress")

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TranscriptionTimeoutError()

            self._sleep(min(self._poll_interval, remaining))
            polled = self._get_job_or_none(job_name)
            if polled is None:
                raise MalformedTranscriptError(
                    "Amazon Transcribe job disappeared while polling."
                )
            job_obj = polled
