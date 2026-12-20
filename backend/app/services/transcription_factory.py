"""Select the TranscriptionService implementation from application settings."""

from app.config import Settings
from app.services.local_whisper import LocalWhisperTranscriptionService
from app.services.storage import VideoStorage
from app.services.transcription import (
    AWSTranscribeService,
    MockTranscriptionService,
    TranscriptionService,
)


def build_transcription_service(
    settings: Settings,
    *,
    storage: VideoStorage | None = None,
) -> TranscriptionService:
    """Return MockTranscriptionService, LocalWhisperTranscriptionService, or AWSTranscribeService.

    'mock' never touches AWS or local ML weights and requires no credentials.
    'local_whisper' runs offline faster-whisper with zero cloud/API calls.
    'aws_transcribe' creates boto3 clients lazily using the default AWS credential chain.
    """
    if settings.TRANSCRIPTION_PROVIDER == "local_whisper":
        return LocalWhisperTranscriptionService(
            model_size_or_path=settings.LOCAL_WHISPER_MODEL,
            device=settings.LOCAL_WHISPER_DEVICE,
            compute_type=settings.LOCAL_WHISPER_COMPUTE_TYPE,
            language_code=settings.TRANSCRIBE_LANGUAGE_CODE,
            download_root=settings.LOCAL_WHISPER_DOWNLOAD_ROOT or None,
            local_files_only=settings.LOCAL_WHISPER_LOCAL_FILES_ONLY,
            storage=storage,
        )

    if settings.TRANSCRIPTION_PROVIDER == "aws_transcribe":
        if settings.STORAGE_BACKEND != "s3":
            raise ValueError(
                "STORAGE_BACKEND=s3 is required when TRANSCRIPTION_PROVIDER=aws_transcribe."
            )
        if not settings.S3_BUCKET.strip():
            raise ValueError(
                "S3_BUCKET must be set when TRANSCRIPTION_PROVIDER=aws_transcribe."
            )
        return AWSTranscribeService(
            bucket=settings.S3_BUCKET.strip(),
            region=settings.AWS_REGION,
            language_code=settings.TRANSCRIBE_LANGUAGE_CODE,
            poll_interval_seconds=settings.TRANSCRIBE_POLL_INTERVAL_SECONDS,
            max_wait_seconds=settings.TRANSCRIBE_MAX_WAIT_SECONDS,
            job_name_prefix=settings.TRANSCRIBE_JOB_NAME_PREFIX,
            max_retries=settings.TRANSCRIBE_MAX_RETRIES,
        )

    return MockTranscriptionService(
        language_code=settings.TRANSCRIBE_LANGUAGE_CODE,
        storage=storage,
    )
