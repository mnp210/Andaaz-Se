"""SQLite repository for persisted structured recipes with duplicate prevention."""

from dataclasses import dataclass
import logging
import sqlite3

from pydantic import ValidationError

from app.errors import DatabaseError, JobNotFoundError
from app.repositories.database import Database, utc_now_iso
from app.schemas.job import JobStage, JobStatus
from app.schemas.recipe import PersistedRecipe, RecipeResponse

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RecipeRecord:
    """Persisted recipe wrapper with relational metadata."""

    recipe_id: str
    video_id: str
    job_id: str
    recipe: PersistedRecipe
    created_at: str
    updated_at: str


def _normalize_for_persistence(recipe: PersistedRecipe | RecipeResponse) -> PersistedRecipe:
    """Validate and strip any transient URLs so SQLite never persists presigned URLs (D-018)."""
    data = recipe.model_dump(mode="python")
    data["video_url"] = None
    for step in data.get("steps", []):
        for frame in step.get("evidence_frames", []):
            frame["image_url"] = None
    return PersistedRecipe.model_validate(data)


def _row_to_recipe_record(row: sqlite3.Row) -> RecipeRecord:
    try:
        recipe = PersistedRecipe.model_validate_json(str(row["recipe_json"]))
    except ValidationError as exc:
        logger.exception("Persisted recipe JSON failed schema validation.")
        raise DatabaseError("Stored recipe data is invalid.") from exc

    return RecipeRecord(
        recipe_id=str(row["recipe_id"]),
        video_id=str(row["video_id"]),
        job_id=str(row["job_id"]),
        recipe=recipe,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


class RecipeRepository:
    """Persistence operations for the recipes table."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def save_and_complete_job(
        self,
        *,
        video_id: str,
        job_id: str,
        recipe: PersistedRecipe | RecipeResponse,
        worker_id: str | None = None,
    ) -> RecipeRecord:
        """Persist a validated recipe idempotently and atomically mark its job completed.

        If a recipe has already been persisted for job_id or video_id, returns the existing
        recipe and ensures the job references it without creating a duplicate recipe row.
        """
        validated = _normalize_for_persistence(recipe)
        serialized = validated.model_dump_json()

        def _op() -> RecipeRecord:
            now = utc_now_iso()
            with self._db.connection(immediate=True) as conn:
                job_row = conn.execute(
                    "SELECT * FROM jobs WHERE job_id = ?",
                    (job_id,),
                ).fetchone()
                if job_row is None:
                    raise JobNotFoundError()

                if (
                    worker_id is not None
                    and job_row["worker_id"] is not None
                    and str(job_row["worker_id"]) != worker_id
                ):
                    existing_for_job = conn.execute(
                        "SELECT * FROM recipes WHERE job_id = ? OR video_id = ? LIMIT 1",
                        (job_id, video_id),
                    ).fetchone()
                    if existing_for_job is not None:
                        return _row_to_recipe_record(existing_for_job)
                    raise DatabaseError("Job lease was reassigned before completion.")

                existing = conn.execute(
                    """
                    SELECT * FROM recipes
                    WHERE job_id = ? OR video_id = ?
                    ORDER BY created_at ASC
                    LIMIT 1
                    """,
                    (job_id, video_id),
                ).fetchone()

                if existing is not None:
                    persisted_record = _row_to_recipe_record(existing)
                    conn.execute(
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
                        """,
                        (
                            JobStatus.COMPLETED.value,
                            JobStage.COMPLETED.value,
                            persisted_record.recipe_id,
                            now,
                            now,
                            job_id,
                        ),
                    )
                    return persisted_record

                conn.execute(
                    """
                    INSERT INTO recipes (
                        recipe_id,
                        video_id,
                        job_id,
                        title,
                        language,
                        recipe_json,
                        created_at,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        validated.recipe_id,
                        video_id,
                        job_id,
                        validated.title,
                        validated.language,
                        serialized,
                        now,
                        now,
                    ),
                )
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?,
                        stage = ?,
                        progress = 100,
                        recipe_id = ?,
                        worker_id = NULL,
                        heartbeat_at = NULL,
                        completed_at = ?,
                        error = NULL,
                        error_code = NULL,
                        updated_at = ?
                    WHERE job_id = ?
                    """,
                    (
                        JobStatus.COMPLETED.value,
                        JobStage.COMPLETED.value,
                        validated.recipe_id,
                        now,
                        now,
                        job_id,
                    ),
                )

                row = conn.execute(
                    "SELECT * FROM recipes WHERE recipe_id = ?",
                    (validated.recipe_id,),
                ).fetchone()
                assert row is not None
                return _row_to_recipe_record(row)

        return self._db.run_write_with_retry(_op)

    def get_by_id(self, recipe_id: str) -> PersistedRecipe | None:
        """Retrieve and validate a persisted recipe by primary key."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM recipes WHERE recipe_id = ?",
                (recipe_id,),
            ).fetchone()
            if row is None:
                return None
            return _row_to_recipe_record(row).recipe

    def get_record_by_id(self, recipe_id: str) -> RecipeRecord | None:
        """Retrieve a persisted recipe record (including video_id) by primary key."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM recipes WHERE recipe_id = ?",
                (recipe_id,),
            ).fetchone()
            return _row_to_recipe_record(row) if row is not None else None

    def get_record_by_job_id(self, job_id: str) -> RecipeRecord | None:
        """Retrieve a persisted recipe record associated with job_id, if any."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM recipes WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            return _row_to_recipe_record(row) if row is not None else None

    def get_record_by_video_id(self, video_id: str) -> RecipeRecord | None:
        """Retrieve the earliest persisted recipe record associated with video_id, if any."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM recipes WHERE video_id = ? ORDER BY created_at ASC LIMIT 1",
                (video_id,),
            ).fetchone()
            return _row_to_recipe_record(row) if row is not None else None

    def save_recipe(
        self,
        *,
        video_id: str,
        job_id: str,
        recipe: PersistedRecipe | RecipeResponse,
        worker_id: str | None = None,
    ) -> RecipeRecord:
        """Idempotently persist a validated recipe without marking the job completed yet."""
        validated = _normalize_for_persistence(recipe)
        serialized = validated.model_dump_json()

        def _op() -> RecipeRecord:
            now = utc_now_iso()
            with self._db.connection(immediate=True) as conn:
                job_row = conn.execute(
                    "SELECT * FROM jobs WHERE job_id = ?",
                    (job_id,),
                ).fetchone()
                if job_row is None:
                    raise JobNotFoundError()

                if (
                    worker_id is not None
                    and job_row["worker_id"] is not None
                    and str(job_row["worker_id"]) != worker_id
                ):
                    existing_for_job = conn.execute(
                        "SELECT * FROM recipes WHERE job_id = ? OR video_id = ? ORDER BY created_at ASC LIMIT 1",
                        (job_id, video_id),
                    ).fetchone()
                    if existing_for_job is not None:
                        return _row_to_recipe_record(existing_for_job)
                    raise DatabaseError("Job lease was reassigned before recipe persistence.")

                existing = conn.execute(
                    """
                    SELECT * FROM recipes
                    WHERE job_id = ? OR video_id = ?
                    ORDER BY created_at ASC
                    LIMIT 1
                    """,
                    (job_id, video_id),
                ).fetchone()
                if existing is not None:
                    return _row_to_recipe_record(existing)

                conn.execute(
                    """
                    INSERT INTO recipes (
                        recipe_id,
                        video_id,
                        job_id,
                        title,
                        language,
                        recipe_json,
                        created_at,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        validated.recipe_id,
                        video_id,
                        job_id,
                        validated.title,
                        validated.language,
                        serialized,
                        now,
                        now,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM recipes WHERE recipe_id = ?",
                    (validated.recipe_id,),
                ).fetchone()
                assert row is not None
                return _row_to_recipe_record(row)

        return self._db.run_write_with_retry(_op)

    def complete_job_with_verified_recipe(
        self,
        *,
        job_id: str,
        recipe_id: str,
        worker_id: str | None = None,
    ) -> None:
        """Transition a job to completed ONLY after its persisted recipe has been verified."""
        if not recipe_id or not recipe_id.strip():
            raise DatabaseError("Cannot mark job completed without a valid non-null recipe_id.")

        def _op() -> None:
            now = utc_now_iso()
            with self._db.connection(immediate=True) as conn:
                job_row = conn.execute(
                    "SELECT * FROM jobs WHERE job_id = ?",
                    (job_id,),
                ).fetchone()
                if job_row is None:
                    raise JobNotFoundError()

                if (
                    worker_id is not None
                    and job_row["worker_id"] is not None
                    and str(job_row["worker_id"]) != worker_id
                ):
                    raise DatabaseError("Job lease was reassigned before completion.")

                recipe_row = conn.execute(
                    "SELECT recipe_id FROM recipes WHERE recipe_id = ?",
                    (recipe_id,),
                ).fetchone()
                if recipe_row is None:
                    raise DatabaseError("Verified recipe row missing during job completion.")

                conn.execute(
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
                    """,
                    (
                        JobStatus.COMPLETED.value,
                        JobStage.COMPLETED.value,
                        recipe_id,
                        now,
                        now,
                        job_id,
                    ),
                )

        self._db.run_write_with_retry(_op)

    def count_by_video_id(self, video_id: str) -> int:
        """Return total persisted recipes for video_id."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM recipes WHERE video_id = ?",
                (video_id,),
            ).fetchone()
            return int(row["cnt"]) if row is not None else 0
