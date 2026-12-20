"""Storage interface and streaming local media implementation."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import shutil
from typing import Protocol

from fastapi import UploadFile

from app.errors import (
    InvalidVideoFormatError,
    ProcessingError,
    StorageObjectNotFoundError,
    VideoTooLargeError,
)

logger = logging.getLogger(__name__)

STREAM_CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class StoredVideoObject:
    """Logical storage reference returned after persisting an uploaded video."""

    storage_backend: str
    storage_key: str
    size_bytes: int


class VideoStorage(Protocol):
    """Pluggable storage contract implemented by local disk and Amazon S3.

    Storage keys are internal references: they must never be returned in public API
    responses. Clients only ever receive short-lived presigned URLs (when supported).
    """

    @property
    def backend_name(self) -> str:
        """Identifier of the storage backend ('local' or 's3')."""

    @property
    def supports_presigned_urls(self) -> bool:
        """True when generate_presigned_url can return real temporary URLs."""

    async def save_upload(
        self,
        *,
        video_id: str,
        extension: str,
        upload_file: UploadFile,
        max_bytes: int,
        max_video_mb: int,
        filename: str | None = None,
        content_type: str | None = None,
    ) -> StoredVideoObject:
        """Stream an uploaded video to storage while enforcing size limits."""

    def exists(self, storage_key: str) -> bool:
        """Return True if the object exists."""

    def download_to_path(self, storage_key: str, destination: Path) -> Path:
        """Copy the object to a local destination file."""

    def local_copy(self, storage_key: str) -> AbstractContextManager[Path]:
        """Yield a readable local file path for the object; clean up temporary copies on exit."""

    def put_file(self, storage_key: str, source: Path, *, content_type: str | None = None) -> None:
        """Upload an existing local file (frames, audio, transcript) under storage_key."""

    def generate_presigned_url(
        self, storage_key: str, *, expires_in: int | None = None
    ) -> str | None:
        """Return a short-lived GET URL, or None if the backend cannot provide one."""

    def delete(self, storage_key: str) -> None:
        """Delete a stored object by logical key."""


class LocalVideoStorage:
    """Streaming local filesystem video storage isolated behind VideoStorage."""

    def __init__(self, media_dir: str | Path) -> None:
        self._root = Path(media_dir).resolve()

    @property
    def backend_name(self) -> str:
        return "local"

    @property
    def supports_presigned_urls(self) -> bool:
        return False

    @property
    def root_dir(self) -> Path:
        return self._root

    def _resolve_key(self, storage_key: str) -> Path:
        candidate = (self._root / storage_key).resolve()
        if self._root not in candidate.parents:
            raise ValueError("Invalid storage key outside media root.")
        return candidate

    def _cleanup_paths(self, file_path: Path, video_dir: Path) -> None:
        try:
            if file_path.exists():
                file_path.unlink()
        except OSError:
            logger.warning("Failed to remove partial file during cleanup.")
        try:
            if video_dir.exists() and not any(video_dir.iterdir()):
                video_dir.rmdir()
        except OSError:
            logger.warning("Failed to remove empty media directory during cleanup.")

    async def save_upload(
        self,
        *,
        video_id: str,
        extension: str,
        upload_file: UploadFile,
        max_bytes: int,
        max_video_mb: int,
        filename: str | None = None,
        content_type: str | None = None,
    ) -> StoredVideoObject:
        """Stream upload in fixed-size chunks and remove partial files on any failure."""
        normalized_ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
        storage_key = f"videos/{video_id}/original{normalized_ext}"
        final_path = self._resolve_key(storage_key)
        video_dir = final_path.parent
        part_path = final_path.with_suffix(f"{final_path.suffix}.part")

        video_dir.mkdir(parents=True, exist_ok=True)
        bytes_written = 0

        try:
            with part_path.open("wb") as handle:
                while True:
                    chunk = await upload_file.read(STREAM_CHUNK_BYTES)
                    if not chunk:
                        break
                    bytes_written += len(chunk)
                    if bytes_written > max_bytes:
                        raise VideoTooLargeError(max_video_mb)
                    handle.write(chunk)

            if bytes_written == 0:
                raise InvalidVideoFormatError("Uploaded video file is empty.")

            os.replace(part_path, final_path)
            return StoredVideoObject(
                storage_backend=self.backend_name,
                storage_key=storage_key,
                size_bytes=bytes_written,
            )
        except (VideoTooLargeError, InvalidVideoFormatError):
            self._cleanup_paths(part_path, video_dir)
            raise
        except OSError as exc:
            logger.exception("Filesystem error while saving uploaded video.")
            self._cleanup_paths(part_path, video_dir)
            raise ProcessingError("Failed to store uploaded video.") from exc
        except Exception:
            self._cleanup_paths(part_path, video_dir)
            raise

    def exists(self, storage_key: str) -> bool:
        try:
            return self._resolve_key(storage_key).is_file()
        except ValueError:
            return False

    def download_to_path(self, storage_key: str, destination: Path) -> Path:
        """Copy a stored file to destination."""
        try:
            source = self._resolve_key(storage_key)
        except ValueError as exc:
            raise StorageObjectNotFoundError() from exc
        if not source.is_file():
            raise StorageObjectNotFoundError()
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        return destination

    @contextmanager
    def local_copy(self, storage_key: str) -> Iterator[Path]:
        """Yield the on-disk path directly (no copy is needed for local storage)."""
        try:
            path = self._resolve_key(storage_key)
        except ValueError as exc:
            raise StorageObjectNotFoundError() from exc
        if not path.is_file():
            raise StorageObjectNotFoundError()
        yield path

    def put_file(self, storage_key: str, source: Path, *, content_type: str | None = None) -> None:
        target = self._resolve_key(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    def delete(self, storage_key: str) -> None:
        """Remove a stored local video file and its parent directory if empty."""
        try:
            target = self._resolve_key(storage_key)
        except ValueError:
            return
        self._cleanup_paths(target, target.parent)

    def generate_presigned_url(
        self, storage_key: str, *, expires_in: int | None = None
    ) -> str | None:
        """Local filesystem paths must never be exposed in API responses."""
        return None
