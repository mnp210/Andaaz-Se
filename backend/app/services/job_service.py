"""Domain service for enqueuing and querying video processing jobs."""

from app.errors import JobNotFoundError, ProcessingError
from app.ids import generate_job_id
from app.repositories.job_repository import JobRepository
from app.schemas.common import ErrorDetail
from app.schemas.job import JobStatusResponse, ProcessVideoResponse

SUPPORTED_PIPELINE_MODES: frozenset[str] = frozenset({"mock", "worker", "media", "standard"})


class JobService:
    """Coordinates idempotent job queueing in SQLite and job status lookups."""

    def __init__(
        self,
        *,
        job_repo: JobRepository,
        pipeline_mode: str,
    ) -> None:
        self._job_repo = job_repo
        self._pipeline_mode = pipeline_mode.strip().lower()

    def start_processing(
        self,
        *,
        video_id: str,
    ) -> ProcessVideoResponse:
        """Enqueue a processing job in SQLite or return an existing active/completed job idempotently."""
        if self._pipeline_mode not in SUPPORTED_PIPELINE_MODES:
            raise ProcessingError("Configured processing pipeline mode is unavailable.")

        job, _created = self._job_repo.create_or_get_for_video(
            job_id=generate_job_id(),
            video_id=video_id,
        )

        return ProcessVideoResponse(
            job_id=job.job_id,
            video_id=job.video_id,
            status=job.status,
        )

    def get_job(self, job_id: str) -> JobStatusResponse:
        """Return validated job status payload or raise JobNotFoundError."""
        record = self._job_repo.get_by_id(job_id)
        if record is None:
            raise JobNotFoundError()

        error_detail = (
            ErrorDetail(
                code=(record.error_code or "").strip() or "VIDEO_PROCESSING_FAILED",
                message=record.error,
            )
            if record.error is not None
            else None
        )

        return JobStatusResponse(
            job_id=record.job_id,
            status=record.status,
            stage=record.stage,
            progress=record.progress,
            recipe_id=record.recipe_id,
            error=error_detail,
        )
