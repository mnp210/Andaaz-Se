"""Amazon S3 implementation of the VideoStorage interface.

Security notes:
- Credentials come exclusively from boto3's default credential chain (env vars, shared
  profile, IAM role). Nothing is hardcoded and nothing credential-related is logged.
- The adapter never creates, configures or opens up a bucket; it assumes a private bucket.
- Presigned URLs are short-lived, never logged and never persisted.
- AWS error details are mapped to safe application errors; only the AWS error *code*
  (e.g. 'AccessDenied') is logged, never messages, URLs or object keys.
"""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
from typing import Any

import boto3
from boto3.exceptions import Boto3Error
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
)
from fastapi import UploadFile
from s3transfer.exceptions import RetriesExceededError, S3UploadFailedError, TransferNotDoneError

from app.errors import (
    InvalidVideoFormatError,
    StorageConfigurationError,
    StorageError,
    StorageObjectNotFoundError,
    StorageUnavailableError,
    VideoTooLargeError,
)
from app.services.storage import STREAM_CHUNK_BYTES, StoredVideoObject
from app.services.storage_keys import (
    InvalidStorageKeyError,
    original_video_key,
    sanitize_filename,
    validate_s3_key,
)

logger = logging.getLogger(__name__)

BUCKET_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
ALLOWED_SSE = frozenset({"AES256", "aws:kms"})
MAX_PRESIGNED_EXPIRES_SECONDS = 3600
DEFAULT_PRESIGNED_EXPIRES_SECONDS = 900

_NOT_FOUND_CODES = frozenset({"404", "NoSuchKey", "NotFound"})
_UNAVAILABLE_CODES = frozenset(
    {
        "SlowDown",
        "ServiceUnavailable",
        "InternalError",
        "RequestTimeout",
        "Throttling",
        "ThrottlingException",
        "RequestLimitExceeded",
        "ExpiredToken",  # credentials may be refreshed (IAM roles) so a retry can succeed
        "RequestExpired",
        "RequestTimeTooSkewed",
    }
)
_AWS_CODE_IN_MESSAGE = re.compile(r"\(([A-Za-z0-9._]+)\)")

AWS_ERRORS: tuple[type[BaseException], ...] = (
    ClientError,
    BotoCoreError,
    Boto3Error,
    RetriesExceededError,
    S3UploadFailedError,
    TransferNotDoneError,
)


def translate_aws_error(exc: BaseException, operation: str) -> StorageError:
    """Map an AWS/boto exception to a safe StorageError (never leaks AWS details)."""
    code = "unknown"
    http_status: int | None = None

    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", "unknown"))
        http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    elif isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
        code = type(exc).__name__
        logger.warning("S3 %s failed (aws_error_code=%s)", operation, code)
        return StorageConfigurationError()
    elif isinstance(exc, (Boto3Error, S3UploadFailedError)):
        match = _AWS_CODE_IN_MESSAGE.search(str(exc))
        if match:
            code = match.group(1)

    logger.warning(
        "S3 %s failed (aws_error_code=%s, http_status=%s, error_type=%s)",
        operation,
        code,
        http_status,
        type(exc).__name__,
    )

    if code in _NOT_FOUND_CODES or (http_status == 404 and code != "NoSuchBucket"):
        return StorageObjectNotFoundError()
    if code in _UNAVAILABLE_CODES or (http_status is not None and http_status >= 500):
        return StorageUnavailableError()
    if isinstance(exc, ClientError) or code != "unknown":
        # NoSuchBucket, AccessDenied, InvalidAccessKeyId, SignatureDoesNotMatch, ...
        return StorageConfigurationError()
    # Connection errors, timeouts, retry exhaustion and other transport-level failures.
    return StorageUnavailableError()


def _is_not_found(exc: ClientError) -> bool:
    code = str(exc.response.get("Error", {}).get("Code", ""))
    status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in _NOT_FOUND_CODES or (status == 404 and code != "NoSuchBucket")


class S3VideoStorage:
    """Private-bucket S3 storage with streaming uploads and presigned reads."""

    def __init__(
        self,
        *,
        bucket: str,
        region: str,
        sse: str | None = "AES256",
        kms_key_id: str | None = None,
        presigned_expires_seconds: int = DEFAULT_PRESIGNED_EXPIRES_SECONDS,
        temp_dir: str | Path | None = None,
        client: Any | None = None,
    ) -> None:
        if not BUCKET_NAME_PATTERN.fullmatch(bucket or "") or ".." in bucket:
            raise ValueError("S3_BUCKET is not a valid S3 bucket name.")
        if sse is not None and sse not in ALLOWED_SSE:
            raise ValueError("S3_SSE must be 'AES256', 'aws:kms' or empty.")
        if not 1 <= presigned_expires_seconds <= MAX_PRESIGNED_EXPIRES_SECONDS:
            raise ValueError(
                f"Presigned URL expiry must be between 1 and {MAX_PRESIGNED_EXPIRES_SECONDS} seconds."
            )
        self._bucket = bucket
        self._region = region
        self._sse = sse
        self._kms_key_id = kms_key_id or None
        self._expires = presigned_expires_seconds
        self._temp_dir = str(temp_dir) if temp_dir else None
        self._client = client
        self._client_lock = threading.Lock()

    def __repr__(self) -> str:
        return f"S3VideoStorage(bucket={self._bucket!r}, region={self._region!r})"

    @property
    def backend_name(self) -> str:
        return "s3"

    @property
    def supports_presigned_urls(self) -> bool:
        return True

    @property
    def bucket(self) -> str:
        return self._bucket

    def _s3(self) -> Any:
        """Lazily create the client using boto3's default credential chain."""
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    session = boto3.session.Session()
                    self._client = session.client(
                        "s3",
                        region_name=self._region,
                        config=Config(
                            signature_version="s3v4",
                            retries={"max_attempts": 3, "mode": "standard"},
                            connect_timeout=5,
                            read_timeout=30,
                        ),
                    )
        return self._client

    def _extra_args(self, content_type: str | None) -> dict[str, str]:
        extra: dict[str, str] = {}
        if content_type:
            extra["ContentType"] = content_type
        if self._sse:
            extra["ServerSideEncryption"] = self._sse
            if self._sse == "aws:kms" and self._kms_key_id:
                extra["SSEKMSKeyId"] = self._kms_key_id
        return extra

    @staticmethod
    def _checked_key(storage_key: str) -> str:
        try:
            return validate_s3_key(storage_key)
        except InvalidStorageKeyError as exc:
            raise StorageObjectNotFoundError() from exc

    def _transfer_config(self) -> TransferConfig:
        return TransferConfig(
            multipart_threshold=8 * 1024 * 1024,
            multipart_chunksize=8 * 1024 * 1024,
        )

    # -- uploads ---------------------------------------------------------------------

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
        """Stream the upload to a temp file on disk (never fully in memory), then to S3."""
        ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
        try:
            key = original_video_key(video_id, filename or f"original{ext}")
            validate_s3_key(key)
        except InvalidStorageKeyError as exc:
            raise InvalidVideoFormatError("Uploaded file has an invalid filename.") from exc

        fd, tmp_name = tempfile.mkstemp(
            prefix="andaaz_upload_", suffix=".part", dir=self._temp_dir
        )
        tmp_path = Path(tmp_name)
        bytes_written = 0
        uploaded = False
        try:
            with os.fdopen(fd, "wb") as handle:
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

            await asyncio.to_thread(self._upload_path, tmp_path, key, content_type)
            uploaded = True
            return StoredVideoObject(
                storage_backend=self.backend_name,
                storage_key=key,
                size_bytes=bytes_written,
            )
        except StorageError:
            # A failed multipart upload is aborted by boto3; remove any object defensively.
            if not uploaded:
                await asyncio.to_thread(self._best_effort_delete, key)
            raise
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Failed to remove temporary upload file.")

    def _upload_path(self, source: Path, key: str, content_type: str | None) -> None:
        try:
            with source.open("rb") as handle:
                self._s3().upload_fileobj(
                    handle,
                    self._bucket,
                    key,
                    ExtraArgs=self._extra_args(content_type),
                    Config=self._transfer_config(),
                )
        except AWS_ERRORS as exc:
            raise translate_aws_error(exc, "upload") from None

    def put_file(self, storage_key: str, source: Path, *, content_type: str | None = None) -> None:
        key = self._checked_key(storage_key)
        self._upload_path(source, key, content_type)

    # -- reads -----------------------------------------------------------------------

    def exists(self, storage_key: str) -> bool:
        try:
            key = validate_s3_key(storage_key)
        except InvalidStorageKeyError:
            return False
        try:
            self._s3().head_object(Bucket=self._bucket, Key=key)
            return True
        except ClientError as exc:
            if _is_not_found(exc):
                return False
            raise translate_aws_error(exc, "head_object") from None
        except AWS_ERRORS as exc:
            raise translate_aws_error(exc, "head_object") from None

    def download_to_path(self, storage_key: str, destination: Path) -> Path:
        key = self._checked_key(storage_key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        part = destination.with_name(destination.name + ".part")
        try:
            with part.open("wb") as handle:
                self._s3().download_fileobj(self._bucket, key, handle)
            os.replace(part, destination)
            return destination
        except AWS_ERRORS as exc:
            raise translate_aws_error(exc, "download") from None
        finally:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                logger.warning("Failed to remove partial download file.")

    @contextmanager
    def local_copy(self, storage_key: str) -> Iterator[Path]:
        """Download the object into a private temp directory that is removed on exit."""
        key = self._checked_key(storage_key)
        workdir = Path(tempfile.mkdtemp(prefix="andaaz_video_", dir=self._temp_dir))
        try:
            name = sanitize_filename(key.rsplit("/", 1)[-1])
            yield self.download_to_path(key, workdir / name)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def generate_presigned_url(
        self, storage_key: str, *, expires_in: int | None = None
    ) -> str | None:
        """Return a short-lived presigned GET URL. The URL is never logged or stored."""
        try:
            key = validate_s3_key(storage_key)
        except InvalidStorageKeyError:
            return None
        ttl = min(max(expires_in or self._expires, 1), MAX_PRESIGNED_EXPIRES_SECONDS)
        try:
            return self._s3().generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket, "Key": key},
                ExpiresIn=ttl,
                HttpMethod="GET",
            )
        except AWS_ERRORS as exc:
            raise translate_aws_error(exc, "presign") from None

    # -- deletes ---------------------------------------------------------------------

    def delete(self, storage_key: str) -> None:
        key = self._checked_key(storage_key)
        try:
            self._s3().delete_object(Bucket=self._bucket, Key=key)
        except AWS_ERRORS as exc:
            raise translate_aws_error(exc, "delete") from None

    def _best_effort_delete(self, key: str) -> None:
        try:
            self.delete(key)
        except StorageError:
            logger.warning("Best-effort cleanup of partial S3 upload failed.")
