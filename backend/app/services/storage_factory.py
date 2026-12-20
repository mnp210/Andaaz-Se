"""Select the VideoStorage implementation from application settings."""

from app.config import Settings
from app.services.s3_storage import S3VideoStorage
from app.services.storage import LocalVideoStorage, VideoStorage


def build_storage(settings: Settings) -> VideoStorage:
    """Return the storage adapter for STORAGE_BACKEND.

    'local' never touches AWS and needs no credentials. 's3' builds the adapter lazily:
    no AWS call (and no bucket creation) happens at construction time.
    """
    if settings.STORAGE_BACKEND == "s3":
        if not settings.S3_BUCKET.strip():
            raise ValueError("S3_BUCKET must be set when STORAGE_BACKEND=s3.")
        return S3VideoStorage(
            bucket=settings.S3_BUCKET.strip(),
            region=settings.AWS_REGION,
            sse=settings.S3_SSE.strip() or None,
            kms_key_id=settings.S3_KMS_KEY_ID.strip() or None,
            presigned_expires_seconds=settings.PRESIGNED_URL_EXPIRES_SECONDS,
            temp_dir=settings.WORKER_TEMP_DIR.strip() or None,
        )
    return LocalVideoStorage(settings.MEDIA_DIR)
