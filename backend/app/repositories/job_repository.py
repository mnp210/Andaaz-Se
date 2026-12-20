"""SQLite repository for processing job lifecycle, atomic claiming, heartbeats, and recovery."""

from collections.abc import Collection
from dataclasses import dataclass
import sqlite3

from app.errors import JobNotFoundError, VideoNotFoundError
from app.repositories.database import Database, utc_now_iso
from app.schemas.job import JobStage, JobStatus


@dataclass(frozen=True, slots=True)
class JobRecord:
    """Persisted metadata, worker ownership, and lifecycle state for a processing job."""

    job_id: str
    video_id: str
    status: JobStatus
    stage: JobStage
    progress: int
    recipe_id: str | None
    error: str | None
    error_code: str | None
    attempt_count: int
    worker_id: str | None
    started_at: str | None
    heartbeat_at: str | None
    completed_at: str | None
    created_at: str
    updated_at: str
    transcription_job_name: str | None = None
    transcription_provider: str | None = None
    transcription_status: str | None = None
    transcript_key: str | None = None


_UNSET = object()


@dataclass(frozen=True, slots=True)
class RecoveredJobInfo:
    """Summary of an abandoned processing job handled during recovery."""

    job: JobRecord
    action: str  # 'requeued' | 'failed' | 'completed_existing_recipe'


def _optional_str(row: sqlite3.Row, key: str) -> str | None:
    val = row[key]
    return str(val) if val is not None else None


def _row_to_job(row: sqlite3.Row) -> JobRecord:
    return JobRecord(
        job_id=str(row["job_id"]),
        video_id=str(row["video_id"]),
        status=JobStatus(str(row["status"])),
        stage=JobStage(str(row["stage"])),
        progress=int(row["progress"]),
        recipe_id=_optional_str(row, "recipe_id"),
        error=_optional_str(row, "error"),
        error_code=_optional_str(row, "error_code"),
        attempt_count=int(row["attempt_count"]) if row["attempt_count"] is not None else 0,
        worker_id=_optional_str(row, "worker_id"),
        started_at=_optional_str(row, "started_at"),
        heartbeat_at=_optional_str(row, "heartbeat_at"),
        completed_at=_optional_str(row, "completed_at"),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        transcription_job_name=_optional_str(row, "transcription_job_name"),
        transcription_provider=_optional_str(row, "transcription_provider"),
        transcription_status=_optional_str(row, "transcription_status"),
        transcript_key=_optional_str(row, "transcript_key"),
    )


class JobRepository:
    """Persistence operations for the jobs table."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def create_or_get_for_video(
        self,
        *,
        job_id: str,
        video_id: str,
    ) -> tuple[JobRecord, bool]:
        """Atomically return an existing non-failed job for video_id or create a new queued job."""

        def _op() -> tuple[JobRecord, bool]:
            now = utc_now_iso()
            with self._db.connection(immediate=True) as conn:
                video_exists = conn.execute(
                    "SELECT 1 FROM videos WHERE video_id = ?",
                    (video_id,),
                ).fetchone()
                if video_exists is None:
                    raise VideoNotFoundError()

                existing = conn.execute(
                    """
                    SELECT * FROM jobs
                    WHERE video_id = ?
                      AND status IN ('queued', 'processing', 'completed')
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (video_id,),
                ).fetchone()
                if existing is not None:
                    return _row_to_job(existing), False

                try:
                    created = conn.execute(
                        """
                        INSERT INTO jobs (
                            job_id,
                            video_id,
                            status,
                            stage,
                            progress,
                            recipe_id,
                            error,
                            error_code,
                            attempt_count,
                            worker_id,
                            started_at,
                            heartbeat_at,
                            completed_at,
                            created_at,
                            updated_at
                        )
                        VALUES (?, ?, ?, ?, 0, NULL, NULL, NULL, 0, NULL, NULL, NULL, NULL, ?, ?)
                        RETURNING *
                        """,
                        (
                            job_id,
                            video_id,
                            JobStatus.QUEUED.value,
                            JobStage.UPLOADING.value,
                            now,
                            now,
                        ),
                    ).fetchone()
                except sqlite3.IntegrityError:
                    concurrent = conn.execute(
                        """
                        SELECT * FROM jobs
                        WHERE video_id = ?
                          AND status IN ('queued', 'processing', 'completed')
                        ORDER BY created_at DESC
                        LIMIT 1
                        """,
                        (video_id,),
                    ).fetchone()
                    if concurrent is not None:
                        return _row_to_job(concurrent), False
                    raise

                assert created is not None
                return _row_to_job(created), True

        return self._db.run_write_with_retry(_op)

    def claim_next_queued_job(
        self,
        *,
        worker_id: str,
        max_attempts: int,
        now_iso: str | None = None,
        resumable_stages: Collection[JobStage] = (),
    ) -> JobRecord | None:
        """Atomically claim the next eligible queued job, prioritizing fresh user jobs over old retries."""
        stage_values = tuple(dict.fromkeys(stage.value for stage in resumable_stages))

        def _op() -> JobRecord | None:
            timestamp = now_iso or utc_now_iso()
            with self._db.connection(immediate=True) as conn:
                if stage_values:
                    stage_placeholders = ", ".join("?" for _ in stage_values)
                    sql = f"""
                        UPDATE jobs
                        SET status = ?,
                            stage = CASE
                                WHEN stage = 'completed' THEN ?
                                ELSE stage
                            END,
                            worker_id = ?,
                            attempt_count = CASE
                                WHEN status = ? THEN attempt_count + 1
                                WHEN attempt_count < 1 THEN 1
                                ELSE attempt_count
                            END,
                            started_at = CASE
                                WHEN status = ? THEN ?
                                ELSE COALESCE(started_at, ?)
                            END,
                            heartbeat_at = ?,
                            completed_at = NULL,
                            error = NULL,
                            error_code = NULL,
                            updated_at = ?
                        WHERE job_id = (
                            SELECT job_id
                            FROM jobs
                            WHERE (status = ? AND attempt_count < ?)
                               OR (
                                    status = ?
                                    AND worker_id IS NULL
                                    AND attempt_count <= ?
                                    AND stage IN ({stage_placeholders})
                                  )
                            ORDER BY CASE WHEN attempt_count = 0 THEN 0 ELSE 1 END ASC, created_at DESC, job_id DESC
                            LIMIT 1
                        )
                          AND (
                                status = ?
                                OR (
                                     status = ?
                                     AND worker_id IS NULL
                                     AND stage IN ({stage_placeholders})
                                   )
                              )
                        RETURNING *
                    """
                    params: tuple[object, ...] = (
                        JobStatus.PROCESSING.value,
                        JobStage.UPLOADING.value,
                        worker_id,
                        JobStatus.QUEUED.value,
                        JobStatus.QUEUED.value,
                        timestamp,
                        timestamp,
                        timestamp,
                        timestamp,
                        JobStatus.QUEUED.value,
                        max_attempts,
                        JobStatus.PROCESSING.value,
                        max_attempts,
                        *stage_values,
                        JobStatus.QUEUED.value,
                        JobStatus.PROCESSING.value,
                        *stage_values,
                    )
                    row = conn.execute(sql, params).fetchone()
                else:
                    row = conn.execute(
                        """
                        UPDATE jobs
                        SET status = ?,
                            stage = CASE
                                WHEN stage = 'completed' THEN ?
                                ELSE stage
                            END,
                            worker_id = ?,
                            attempt_count = attempt_count + 1,
                            started_at = ?,
                            heartbeat_at = ?,
                            completed_at = NULL,
                            error = NULL,
                            error_code = NULL,
                            updated_at = ?
                        WHERE job_id = (
                            SELECT job_id
                            FROM jobs
                            WHERE status = ?
                              AND attempt_count < ?
                            ORDER BY CASE WHEN attempt_count = 0 THEN 0 ELSE 1 END ASC, created_at DESC, job_id DESC
                            LIMIT 1
                        )
                          AND status = ?
                        RETURNING *
                        """,
                        (
                            JobStatus.PROCESSING.value,
                            JobStage.UPLOADING.value,
                            worker_id,
                            timestamp,
                            timestamp,
                            timestamp,
                            JobStatus.QUEUED.value,
                            max_attempts,
                            JobStatus.QUEUED.value,
                        ),
                    ).fetchone()
                return _row_to_job(row) if row is not None else None

        return self._db.run_write_with_retry(_op)

    def touch_heartbeat(
        self,
        job_id: str,
        *,
        worker_id: str,
        now_iso: str | None = None,
    ) -> bool:
        """Refresh heartbeat_at for an actively processing job owned by worker_id."""

        def _op() -> bool:
            timestamp = now_iso or utc_now_iso()
            with self._db.connection() as conn:
                cursor = conn.execute(
                    """
                    UPDATE jobs
                    SET heartbeat_at = ?,
                        updated_at = ?
                    WHERE job_id = ?
                      AND status = ?
                      AND worker_id = ?
                    """,
                    (
                        timestamp,
                        timestamp,
                        job_id,
                        JobStatus.PROCESSING.value,
                        worker_id,
                    ),
                )
                return cursor.rowcount > 0

        return self._db.run_write_with_retry(_op)

    def update_processing_stage(
        self,
        job_id: str,
        *,
        worker_id: str | None,
        stage: JobStage,
        progress: int,
        now_iso: str | None = None,
    ) -> JobRecord | None:
        """Advance processing stage, progress, and heartbeat if the job is still owned by worker_id."""

        def _op() -> JobRecord | None:
            timestamp = now_iso or utc_now_iso()
            with self._db.connection() as conn:
                if worker_id is not None:
                    row = conn.execute(
                        """
                        UPDATE jobs
                        SET status = ?,
                            stage = ?,
                            progress = ?,
                            heartbeat_at = ?,
                            updated_at = ?
                        WHERE job_id = ?
                          AND status = ?
                          AND (worker_id = ? OR worker_id IS NULL)
                        RETURNING *
                        """,
                        (
                            JobStatus.PROCESSING.value,
                            stage.value,
                            progress,
                            timestamp,
                            timestamp,
                            job_id,
                            JobStatus.PROCESSING.value,
                            worker_id,
                        ),
                    ).fetchone()
                else:
                    row = conn.execute(
                        """
                        UPDATE jobs
                        SET status = ?,
                            stage = ?,
                            progress = ?,
                            heartbeat_at = ?,
                            updated_at = ?
                        WHERE job_id = ?
                        RETURNING *
                        """,
                        (
                            JobStatus.PROCESSING.value,
                            stage.value,
                            progress,
                            timestamp,
                            timestamp,
                            job_id,
                        ),
                    ).fetchone()
                return _row_to_job(row) if row is not None else None

        return self._db.run_write_with_retry(_op)

    def requeue_for_retry(
        self,
        job_id: str,
        *,
        worker_id: str | None,
        error_code: str = "RETRY_SCHEDULED",
    ) -> JobRecord:
        """Return a failed-attempt job back to queued status while preserving attempt_count."""

        def _op() -> JobRecord:
            now = utc_now_iso()
            with self._db.connection(immediate=True) as conn:
                row = conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?,
                        stage = ?,
                        progress = 0,
                        worker_id = NULL,
                        heartbeat_at = NULL,
                        error = NULL,
                        error_code = ?,
                        updated_at = ?
                    WHERE job_id = ?
                      AND (? IS NULL OR worker_id = ? OR worker_id IS NULL)
                    RETURNING *
                    """,
                    (
                        JobStatus.QUEUED.value,
                        JobStage.UPLOADING.value,
                        error_code,
                        now,
                        job_id,
                        worker_id,
                        worker_id,
                    ),
                ).fetchone()
                if row is None:
                    existing = conn.execute(
                        "SELECT * FROM jobs WHERE job_id = ?",
                        (job_id,),
                    ).fetchone()
                    if existing is None:
                        raise JobNotFoundError()
                    return _row_to_job(existing)
                return _row_to_job(row)

        return self._db.run_write_with_retry(_op)

    def recover_abandoned_jobs(
        self,
        *,
        stale_before_iso: str,
        max_attempts: int,
        now_iso: str | None = None,
    ) -> list[RecoveredJobInfo]:
        """Recover processing jobs whose heartbeats are older than stale_before_iso.

        - If a recipe already exists for the job, marks the job completed.
        - If attempt_count < max_attempts, re-queues the job for another attempt.
        - Otherwise marks the job permanently failed.
        """

        def _op() -> list[RecoveredJobInfo]:
            timestamp = now_iso or utc_now_iso()
            recovered: list[RecoveredJobInfo] = []

            with self._db.connection(immediate=True) as conn:
                stale_rows = conn.execute(
                    """
                    SELECT *
                    FROM jobs
                    WHERE status = ?
                      AND worker_id IS NOT NULL
                      AND COALESCE(heartbeat_at, started_at, updated_at) < ?
                    ORDER BY created_at ASC
                    """,
                    (JobStatus.PROCESSING.value, stale_before_iso),
                ).fetchall()

                for stale in stale_rows:
                    job_id = str(stale["job_id"])
                    attempts = int(stale["attempt_count"]) if stale["attempt_count"] is not None else 1

                    existing_recipe = conn.execute(
                        "SELECT recipe_id FROM recipes WHERE job_id = ?",
                        (job_id,),
                    ).fetchone()

                    if existing_recipe is not None:
                        updated = conn.execute(
                            """
                            UPDATE jobs
                            SET status = ?,
                                stage = ?,
                                progress = 100,
                                recipe_id = ?,
                                worker_id = NULL,
                                heartbeat_at = NULL,
                                completed_at = COALESCE(completed_at, ?),
                                error = NULL,
                                error_code = NULL,
                                updated_at = ?
                            WHERE job_id = ?
                            RETURNING *
                            """,
                            (
                                JobStatus.COMPLETED.value,
                                JobStage.COMPLETED.value,
                                str(existing_recipe["recipe_id"]),
                                timestamp,
                                timestamp,
                                job_id,
                            ),
                        ).fetchone()
                        if updated is not None:
                            recovered.append(
                                RecoveredJobInfo(
                                    job=_row_to_job(updated),
                                    action="completed_existing_recipe",
                                )
                            )
                    elif attempts < max_attempts:
                        updated = conn.execute(
                            """
                            UPDATE jobs
                            SET status = ?,
                                stage = ?,
                                progress = 0,
                                worker_id = NULL,
                                heartbeat_at = NULL,
                                error = NULL,
                                error_code = 'ABANDONED_REQUEUED',
                                updated_at = ?
                            WHERE job_id = ?
                            RETURNING *
                            """,
                            (
                                JobStatus.QUEUED.value,
                                JobStage.UPLOADING.value,
                                timestamp,
                                job_id,
                            ),
                        ).fetchone()
                        if updated is not None:
                            recovered.append(
                                RecoveredJobInfo(
                                    job=_row_to_job(updated),
                                    action="requeued",
                                )
                            )
                    else:
                        updated = conn.execute(
                            """
                            UPDATE jobs
                            SET status = ?,
                                worker_id = NULL,
                                heartbeat_at = NULL,
                                completed_at = ?,
                                error = ?,
                                error_code = 'ABANDONED_MAX_ATTEMPTS',
                                updated_at = ?
                            WHERE job_id = ?
                            RETURNING *
                            """,
                            (
                                JobStatus.FAILED.value,
                                timestamp,
                                "Video processing failed after maximum attempts.",
                                timestamp,
                                job_id,
                            ),
                        ).fetchone()
                        if updated is not None:
                            recovered.append(
                                RecoveredJobInfo(
                                    job=_row_to_job(updated),
                                    action="failed",
                                )
                            )

            return recovered

        return self._db.run_write_with_retry(_op)

    def get_by_id(self, job_id: str) -> JobRecord | None:
        """Fetch a job record by primary key."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            return _row_to_job(row) if row is not None else None

    def list_by_video_id(self, video_id: str) -> list[JobRecord]:
        """List all jobs associated with a video ordered by creation timestamp."""
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE video_id = ? ORDER BY created_at ASC",
                (video_id,),
            ).fetchall()
            return [_row_to_job(row) for row in rows]

    def update_state(
        self,
        job_id: str,
        *,
        status: JobStatus,
        stage: JobStage,
        progress: int,
        recipe_id: str | None = None,
        error: str | None = None,
    ) -> JobRecord:
        """Update job status, stage, progress, recipe reference, and error info."""

        def _op() -> JobRecord:
            now = utc_now_iso()
            with self._db.connection() as conn:
                row = conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?,
                        stage = ?,
                        progress = ?,
                        recipe_id = ?,
                        error = ?,
                        heartbeat_at = CASE WHEN ? = 'processing' THEN ? ELSE heartbeat_at END,
                        updated_at = ?
                    WHERE job_id = ?
                    RETURNING *
                    """,
                    (
                        status.value,
                        stage.value,
                        progress,
                        recipe_id,
                        error,
                        status.value,
                        now,
                        now,
                        job_id,
                    ),
                ).fetchone()
                if row is None:
                    raise JobNotFoundError()
                return _row_to_job(row)

        return self._db.run_write_with_retry(_op)

    def mark_failed(
        self,
        job_id: str,
        *,
        error_message: str,
        error_code: str = "PROCESSING_FAILED",
        stage: JobStage | None = None,
        worker_id: str | None = None,
    ) -> JobRecord:
        """Transition a job to failed state while preserving stage and progress if unspecified."""

        def _op() -> JobRecord:
            now = utc_now_iso()
            with self._db.connection(immediate=True) as conn:
                existing = conn.execute(
                    "SELECT * FROM jobs WHERE job_id = ?",
                    (job_id,),
                ).fetchone()
                if existing is None:
                    raise JobNotFoundError()
                if (
                    worker_id is not None
                    and existing["worker_id"] is not None
                    and str(existing["worker_id"]) != worker_id
                ):
                    return _row_to_job(existing)

                effective_stage = (
                    stage.value if stage is not None else str(existing["stage"])
                )
                row = conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?,
                        stage = ?,
                        error = ?,
                        error_code = ?,
                        worker_id = NULL,
                        heartbeat_at = NULL,
                        completed_at = ?,
                        updated_at = ?
                    WHERE job_id = ?
                    RETURNING *
                    """,
                    (
                        JobStatus.FAILED.value,
                        effective_stage,
                        error_message,
                        error_code,
                        now,
                        now,
                        job_id,
                    ),
                ).fetchone()
                assert row is not None
                return _row_to_job(row)

        return self._db.run_write_with_retry(_op)

    def mark_completed_without_recipe(
        self,
        job_id: str,
        *,
        worker_id: str | None = None,
    ) -> JobRecord:
        """Mark a media-extraction job completed when downstream recipe stages are disabled."""

        def _op() -> JobRecord:
            now = utc_now_iso()
            with self._db.connection(immediate=True) as conn:
                existing = conn.execute(
                    "SELECT * FROM jobs WHERE job_id = ?",
                    (job_id,),
                ).fetchone()
                if existing is None:
                    raise JobNotFoundError()
                if (
                    worker_id is not None
                    and existing["worker_id"] is not None
                    and str(existing["worker_id"]) != worker_id
                ):
                    return _row_to_job(existing)

                row = conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?,
                        stage = ?,
                        progress = 100,
                        worker_id = NULL,
                        heartbeat_at = NULL,
                        completed_at = ?,
                        error = NULL,
                        error_code = NULL,
                        updated_at = ?
                    WHERE job_id = ?
                    RETURNING *
                    """,
                    (
                        JobStatus.COMPLETED.value,
                        JobStage.COMPLETED.value,
                        now,
                        now,
                        job_id,
                    ),
                ).fetchone()
                assert row is not None
                return _row_to_job(row)

        return self._db.run_write_with_retry(_op)

    def update_transcription_metadata(
        self,
        job_id: str,
        *,
        worker_id: str | None = None,
        transcription_job_name: str | None | object = _UNSET,
        transcription_provider: str | None | object = _UNSET,
        transcription_status: str | None | object = _UNSET,
        transcript_key: str | None | object = _UNSET,
    ) -> JobRecord | None:
        """Persist external transcription job identifiers and status for crash/restart recovery."""

        def _op() -> JobRecord | None:
            now = utc_now_iso()
            assignments: list[str] = ["updated_at = ?", "heartbeat_at = ?"]
            params: list[object] = [now, now]

            if transcription_job_name is not _UNSET:
                assignments.append("transcription_job_name = ?")
                params.append(transcription_job_name)
            if transcription_provider is not _UNSET:
                assignments.append("transcription_provider = ?")
                params.append(transcription_provider)
            if transcription_status is not _UNSET:
                assignments.append("transcription_status = ?")
                params.append(transcription_status)
            if transcript_key is not _UNSET:
                assignments.append("transcript_key = ?")
                params.append(transcript_key)

            params.append(job_id)
            where_clause = "job_id = ?"
            if worker_id is not None:
                where_clause += " AND (worker_id = ? OR worker_id IS NULL)"
                params.append(worker_id)

            sql = f"UPDATE jobs SET {', '.join(assignments)} WHERE {where_clause} RETURNING *"
            with self._db.connection() as conn:
                row = conn.execute(sql, tuple(params)).fetchone()
                return _row_to_job(row) if row is not None else None

        return self._db.run_write_with_retry(_op)

    def advance_stage_and_release_lease(
        self,
        job_id: str,
        *,
        worker_id: str | None,
        next_stage: JobStage,
        progress: int,
    ) -> JobRecord | None:
        """Advance processing stage/progress and release worker lease without marking completed (D-023)."""

        def _op() -> JobRecord | None:
            now = utc_now_iso()
            with self._db.connection(immediate=True) as conn:
                row = conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?,
                        stage = ?,
                        progress = ?,
                        worker_id = NULL,
                        heartbeat_at = NULL,
                        updated_at = ?
                    WHERE job_id = ?
                      AND status = ?
                      AND (? IS NULL OR worker_id = ? OR worker_id IS NULL)
                    RETURNING *
                    """,
                    (
                        JobStatus.PROCESSING.value,
                        next_stage.value,
                        progress,
                        now,
                        job_id,
                        JobStatus.PROCESSING.value,
                        worker_id,
                        worker_id,
                    ),
                ).fetchone()
                return _row_to_job(row) if row is not None else None

        return self._db.run_write_with_retry(_op)
