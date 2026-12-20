"""Domain service for validating, streaming, and recording video uploads."""

from pathlib import PurePath
import logging

from fastapi import UploadFile
from fastapi.concurrency import run_in_threadpool

from app.errors import InvalidVideoFormatError, StorageError
from app.repositories.video_repository import VideoRepository
from app.schemas.video import VideoUploadResponse
from app.ids import generate_video_id
from app.services.storage import VideoStorage

logger = logging.getLogger(__name__)

ALLOWED_VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
)

ALLOWED_VIDEO_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "video/mp4",
        "video/quicktime",
        "video/x-m4v",
        "video/webm",
        "video/x-matroska",
        "video/matroska",
        "video/x-msvideo",
        "video/avi",
        "video/msvideo",
    }
)


def _normalize_filename(raw_filename: str | None) -> tuple[str, str]:
    """Extract a safe basename and validated lowercase video extension."""
    if not raw_filename:
        raise InvalidVideoFormatError("Uploaded file must include a filename.")

    normalized = raw_filename.replace("\\", "/").strip()
    basename = PurePath(normalized).name.strip()
    if not basename or basename in {".", ".."}:
        raise InvalidVideoFormatError("Uploaded file has an invalid filename.")

    extension = PurePath(basename).suffix.lower()
    if extension not in ALLOWED_VIDEO_EXTENSIONS:
        raise InvalidVideoFormatError()

    return basename, extension


def _normalize_content_type(raw_content_type: str | None) -> str:
    """Validate and normalize the multipart MIME content type."""
    if not raw_content_type:
        raise InvalidVideoFormatError("Uploaded file is missing a video content type.")

    media_type = raw_content_type.split(";", 1)[0].strip().lower()
    if media_type not in ALLOWED_VIDEO_CONTENT_TYPES:
        raise InvalidVideoFormatError()

    return media_type


class VideoService:
    """Coordinates upload validation, streaming media storage, and SQLite metadata."""

    def __init__(
        self,
        *,
        video_repo: VideoRepository,
        storage: VideoStorage,
        max_video_mb: int,
    ) -> None:
        self._video_repo = video_repo
        self._storage = storage
        self._max_video_mb = max_video_mb
        self._max_video_bytes = max_video_mb * 1024 * 1024

    async def upload_video(self, upload_file: UploadFile) -> VideoUploadResponse:
        """Validate, stream to storage, and persist metadata for an uploaded video."""
        try:
            filename, extension = _normalize_filename(upload_file.filename)
            content_type = _normalize_content_type(upload_file.content_type)
            video_id = generate_video_id()

            stored = await self._storage.save_upload(
                video_id=video_id,
                extension=extension,
                upload_file=upload_file,
                max_bytes=self._max_video_bytes,
                max_video_mb=self._max_video_mb,
                filename=filename,
                content_type=content_type,
            )

            try:
                record = self._video_repo.create(
                    video_id=video_id,
                    filename=filename,
                    content_type=content_type,
                    size_bytes=stored.size_bytes,
                    storage_backend=stored.storage_backend,
                    storage_key=stored.storage_key,
                )
            except Exception:
                try:
                    await run_in_threadpool(self._storage.delete, stored.storage_key)
                except StorageError:
                    logger.warning("Failed to clean up stored video after DB failure.")
                raise

            return VideoUploadResponse(
                video_id=record.video_id,
                filename=record.filename,
                status="uploaded",
            )
        finally:
            await upload_file.close()
