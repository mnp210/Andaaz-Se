"""SQLite repository for uploaded video metadata."""

from dataclasses import dataclass
import sqlite3

from app.repositories.database import Database, utc_now_iso


@dataclass(frozen=True, slots=True)
class VideoRecord:
    """Persisted metadata for an uploaded video."""

    video_id: str
    filename: str
    content_type: str
    size_bytes: int
    storage_backend: str
    storage_key: str
    status: str
    created_at: str
    updated_at: str


def _row_to_video(row: sqlite3.Row) -> VideoRecord:
    return VideoRecord(
        video_id=str(row["video_id"]),
        filename=str(row["filename"]),
        content_type=str(row["content_type"]),
        size_bytes=int(row["size_bytes"]),
        storage_backend=str(row["storage_backend"]),
        storage_key=str(row["storage_key"]),
        status=str(row["status"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


class VideoRepository:
    """Persistence operations for the videos table."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def create(
        self,
        *,
        video_id: str,
        filename: str,
        content_type: str,
        size_bytes: int,
        storage_backend: str,
        storage_key: str,
    ) -> VideoRecord:
        """Insert a new uploaded video record."""
        now = utc_now_iso()
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO videos (
                    video_id,
                    filename,
                    content_type,
                    size_bytes,
                    storage_backend,
                    storage_key,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'uploaded', ?, ?)
                """,
                (
                    video_id,
                    filename,
                    content_type,
                    size_bytes,
                    storage_backend,
                    storage_key,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM videos WHERE video_id = ?",
                (video_id,),
            ).fetchone()
            assert row is not None
            return _row_to_video(row)

    def get_by_id(self, video_id: str) -> VideoRecord | None:
        """Fetch a video record by primary key."""
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM videos WHERE video_id = ?",
                (video_id,),
            ).fetchone()
            return _row_to_video(row) if row is not None else None
