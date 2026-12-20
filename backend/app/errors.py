"""Domain exception hierarchy mapped to standardized API error responses."""


class AppError(Exception):
    """Base application exception carrying an HTTP status and stable error code."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class InvalidVideoFormatError(AppError):
    """Raised when an uploaded file has an invalid extension, MIME type, or empty payload."""

    def __init__(
        self,
        message: str = "Unsupported or invalid video file. Upload a valid MP4, MOV, M4V, WEBM, MKV, or AVI video.",
    ) -> None:
        super().__init__(
            status_code=415,
            code="INVALID_VIDEO_FORMAT",
            message=message,
        )


class VideoTooLargeError(AppError):
    """Raised when an uploaded video exceeds MAX_VIDEO_MB."""

    def __init__(self, max_video_mb: int) -> None:
        super().__init__(
            status_code=413,
            code="VIDEO_TOO_LARGE",
            message=f"Uploaded video exceeds the maximum allowed size of {max_video_mb} MB.",
        )


class VideoNotFoundError(AppError):
    """Raised when a requested video does not exist."""

    def __init__(self) -> None:
        super().__init__(
            status_code=404,
            code="VIDEO_NOT_FOUND",
            message="Video not found.",
        )


class JobNotFoundError(AppError):
    """Raised when a requested job does not exist."""

    def __init__(self) -> None:
        super().__init__(
            status_code=404,
            code="JOB_NOT_FOUND",
            message="Job not found.",
        )


class RecipeNotFoundError(AppError):
    """Raised when a requested recipe does not exist."""

    def __init__(self) -> None:
        super().__init__(
            status_code=404,
            code="RECIPE_NOT_FOUND",
            message="Recipe not found.",
        )


class DatabaseError(AppError):
    """Raised when a persistence operation fails."""

    def __init__(self, message: str = "A database error occurred.") -> None:
        super().__init__(
            status_code=500,
            code="DATABASE_ERROR",
            message=message,
        )


class StorageError(AppError):
    """Base class for storage failures. `retryable` tells the worker whether to retry."""

    retryable: bool = False


class StorageObjectNotFoundError(StorageError):
    """Raised when a stored object does not exist."""

    retryable = False

    def __init__(self) -> None:
        super().__init__(
            status_code=404,
            code="STORAGE_OBJECT_NOT_FOUND",
            message="Stored file not found.",
        )


class StorageConfigurationError(StorageError):
    """Raised for missing bucket, denied access or invalid/missing credentials."""

    retryable = False

    def __init__(self) -> None:
        super().__init__(
            status_code=500,
            code="STORAGE_CONFIGURATION_ERROR",
            message="Storage is not configured correctly.",
        )


class StorageUnavailableError(StorageError):
    """Raised for network failures, throttling and other transient storage errors."""

    retryable = True

    def __init__(self) -> None:
        super().__init__(
            status_code=503,
            code="STORAGE_UNAVAILABLE",
            message="Storage service is temporarily unavailable.",
        )


class ProcessingError(AppError):
    """Raised when video processing cannot be started or completed."""

    def __init__(
        self,
        message: str = "Video processing failed.",
        status_code: int = 500,
    ) -> None:
        super().__init__(
            status_code=status_code,
            code="PROCESSING_FAILED",
            message=message,
        )
