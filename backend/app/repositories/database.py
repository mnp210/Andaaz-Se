"""SQLite connection management, backward-compatible migrations, and WAL configuration."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import TypeVar

from app.errors import AppError, DatabaseError

logger = logging.getLogger(__name__)

T = TypeVar("T")

LOCK_RETRY_ATTEMPTS = 4
LOCK_RETRY_BASE_SECONDS = 0.02

BASE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS videos (
    video_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
    storage_backend TEXT NOT NULL,
    storage_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'uploaded' CHECK (status IN ('uploaded')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('queued', 'processing', 'completed', 'failed')),
    stage TEXT NOT NULL CHECK (
        stage IN (
            'uploading',
            'transcribing',
            'extracting_frames',
            'visual_analysis',
            'aligning',
            'generating_recipe',
            'validating',
            'completed'
        )
    ),
    progress INTEGER NOT NULL DEFAULT 0 CHECK (progress >= 0 AND progress <= 100),
    recipe_id TEXT REFERENCES recipes(recipe_id) ON DELETE SET NULL,
    error TEXT,
    error_code TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    worker_id TEXT,
    started_at TEXT,
    heartbeat_at TEXT,
    completed_at TEXT,
    transcription_job_name TEXT,
    transcription_provider TEXT,
    transcription_status TEXT,
    transcript_key TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recipes (
    recipe_id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
    job_id TEXT NOT NULL UNIQUE REFERENCES jobs(job_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    language TEXT,
    recipe_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS idx_jobs_video_id ON jobs(video_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_claim_queue ON jobs(status, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_heartbeat ON jobs(status, heartbeat_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_non_failed_video
    ON jobs(video_id)
    WHERE status IN ('queued', 'processing', 'completed');
CREATE INDEX IF NOT EXISTS idx_recipes_video_id ON recipes(video_id);
"""

JOBS_COLUMN_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("error_code", "ALTER TABLE jobs ADD COLUMN error_code TEXT;"),
    (
        "attempt_count",
        "ALTER TABLE jobs ADD COLUMN attempt_count INTEGER NOT NULL DEFAULT 0;",
    ),
    ("worker_id", "ALTER TABLE jobs ADD COLUMN worker_id TEXT;"),
    ("started_at", "ALTER TABLE jobs ADD COLUMN started_at TEXT;"),
    ("heartbeat_at", "ALTER TABLE jobs ADD COLUMN heartbeat_at TEXT;"),
    ("completed_at", "ALTER TABLE jobs ADD COLUMN completed_at TEXT;"),
    (
        "transcription_job_name",
        "ALTER TABLE jobs ADD COLUMN transcription_job_name TEXT;",
    ),
    (
        "transcription_provider",
        "ALTER TABLE jobs ADD COLUMN transcription_provider TEXT;",
    ),
    (
        "transcription_status",
        "ALTER TABLE jobs ADD COLUMN transcription_status TEXT;",
    ),
    ("transcript_key", "ALTER TABLE jobs ADD COLUMN transcript_key TEXT;"),
)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


def is_transient_lock_error(exc: sqlite3.Error) -> bool:
    """Return True when a SQLite OperationalError indicates transient lock contention."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def resolve_sqlite_path(database_url: str) -> Path:
    """Resolve a sqlite:/// URL or filesystem path to a concrete local Path."""
    raw = database_url.strip()
    if not raw:
        raise DatabaseError("DATABASE_URL must not be empty.")

    if raw.startswith("sqlite:///"):
        path_part = raw[len("sqlite:///") :]
        if not path_part or path_part == ":memory:":
            raise DatabaseError("File-backed SQLite path is required for DATABASE_URL.")
        if (
            len(path_part) >= 3
            and path_part[0] == "/"
            and path_part[2] == ":"
            and path_part[1].isalpha()
        ):
            path_part = path_part[1:]
        return Path(path_part)

    if "://" in raw:
        raise DatabaseError("Only sqlite:/// DATABASE_URL values are supported.")

    return Path(raw)


def _apply_jobs_migrations(conn: sqlite3.Connection) -> None:
    """Add Task 04 worker lifecycle columns non-destructively to pre-existing jobs tables."""
    rows = conn.execute("PRAGMA table_info(jobs);").fetchall()
    existing_columns = {str(row["name"]) for row in rows}
    for column_name, ddl in JOBS_COLUMN_MIGRATIONS:
        if column_name not in existing_columns:
            conn.execute(ddl)


class Database:
    """Lightweight thread-safe and multi-process-safe SQLite database manager."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._db_path = resolve_sqlite_path(database_url)
        self._init_lock = threading.Lock()
        self._initialized = False

    @property
    def db_path(self) -> Path:
        """Return resolved filesystem path of the SQLite database file."""
        return self._db_path

    def _open_raw_connection(
        self,
        *,
        autocommit_manual: bool = False,
    ) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        isolation_level: str | None = None if autocommit_manual else ""
        conn = sqlite3.connect(
            self._db_path,
            timeout=10.0,
            isolation_level=isolation_level,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 10000;")
        return conn

    def initialize(self) -> None:
        """Initialize WAL mode, foreign keys, tables, migrations, and indexes idempotently."""
        if self._initialized and self._db_path.exists():
            return

        with self._init_lock:
            if self._initialized and self._db_path.exists():
                return
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_raw_connection()
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.executescript(BASE_TABLES_SQL)
                _apply_jobs_migrations(conn)
                conn.executescript(INDEXES_SQL)
                conn.execute("PRAGMA foreign_keys = ON;")
                conn.commit()
                self._initialized = True
            except sqlite3.Error as exc:
                logger.exception("Failed to initialize or migrate SQLite database.")
                raise DatabaseError() from exc
            finally:
                if conn is not None:
                    conn.close()

    @contextmanager
    def connection(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        """Yield a short-lived transactional SQLite connection with foreign keys enabled.

        When immediate=True, acquires an IMMEDIATE write lock up front to serialize
        atomic claim/recovery mutations across processes safely.
        """
        self.initialize()
        conn: sqlite3.Connection | None = None
        try:
            conn = self._open_raw_connection(autocommit_manual=immediate)
            if immediate:
                conn.execute("BEGIN IMMEDIATE;")
        except sqlite3.Error as exc:
            if conn is not None:
                conn.close()
            logger.exception("Failed to open SQLite database connection.")
            raise DatabaseError() from exc

        try:
            yield conn
            if immediate:
                if conn.in_transaction:
                    conn.execute("COMMIT;")
            else:
                conn.commit()
        except AppError:
            self._safe_rollback(conn, immediate=immediate)
            raise
        except sqlite3.Error as exc:
            self._safe_rollback(conn, immediate=immediate)
            logger.exception("SQLite transaction failed.")
            raise DatabaseError() from exc
        except Exception:
            self._safe_rollback(conn, immediate=immediate)
            raise
        finally:
            conn.close()

    @staticmethod
    def _safe_rollback(conn: sqlite3.Connection, *, immediate: bool) -> None:
        try:
            if immediate:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
            else:
                conn.rollback()
        except sqlite3.Error:
            logger.warning("Rollback after SQLite error encountered secondary failure.")

    def run_write_with_retry(self, operation: Callable[[], T]) -> T:
        """Execute a short write operation with bounded backoff on transient SQLite lock contention."""
        for attempt in range(1, LOCK_RETRY_ATTEMPTS + 1):
            try:
                return operation()
            except DatabaseError as exc:
                cause = exc.__cause__
                if (
                    isinstance(cause, sqlite3.Error)
                    and is_transient_lock_error(cause)
                    and attempt < LOCK_RETRY_ATTEMPTS
                ):
                    time.sleep(LOCK_RETRY_BASE_SECONDS * attempt)
                    continue
                raise
        raise DatabaseError()
