"""Deterministic, validated object-key layout shared by all storage backends.

Layout (S3):
    videos/{video_id}/original/{filename}
    videos/{video_id}/frames/{frame_id}.jpg
    videos/{video_id}/audio/audio.flac
    videos/{video_id}/transcript.json
    videos/{video_id}/manifest.json
    videos/{video_id}/visual_analysis.json
    videos/{video_id}/alignment.json
    videos/{video_id}/transcribe_raw/{job_name}.json
"""

import os
import re
from pathlib import PurePosixPath

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
TRANSCRIBE_JOB_PATTERN = re.compile(r"^[0-9A-Za-z._-]{1,200}$")

# Whitelist of every key shape the application is allowed to read or write in S3.
S3_KEY_PATTERN = re.compile(
    r"^videos/[A-Za-z0-9_-]{1,64}/"
    r"(?:original/[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
    r"|frames/[A-Za-z0-9_-]{1,64}\.jpg"
    r"|audio/audio\.flac"
    r"|transcript\.json"
    r"|manifest\.json"
    r"|visual_analysis\.json"
    r"|alignment\.json"
    r"|transcribe_raw/[0-9A-Za-z._-]{1,200}\.json)$"
)
MAX_KEY_LENGTH = 1024


class InvalidStorageKeyError(ValueError):
    """Raised when an identifier, filename or object key fails validation."""


def validate_identifier(value: str, *, label: str) -> str:
    """Validate a video/frame identifier used inside object keys."""
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise InvalidStorageKeyError(f"Invalid {label}.")
    return value


def sanitize_filename(filename: str) -> str:
    """Return a key-safe filename (ASCII letters, digits, '.', '_', '-').

    The original user-supplied filename is preserved separately in SQLite; this value
    is only used inside object keys.
    """
    base = PurePosixPath(filename.replace("\\", "/")).name
    stem, ext = os.path.splitext(base)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")[:100] or "video"
    ext = re.sub(r"[^A-Za-z0-9.]", "", ext.lower())[:10]
    safe = f"{stem}{ext}"
    if not FILENAME_PATTERN.fullmatch(safe):
        raise InvalidStorageKeyError("Invalid filename.")
    return safe


def original_video_key(video_id: str, filename: str) -> str:
    return f"videos/{validate_identifier(video_id, label='video id')}/original/{sanitize_filename(filename)}"


def frame_key(video_id: str, frame_id: str) -> str:
    vid = validate_identifier(video_id, label="video id")
    fid = validate_identifier(frame_id, label="frame id")
    return f"videos/{vid}/frames/{fid}.jpg"


def audio_key(video_id: str) -> str:
    return f"videos/{validate_identifier(video_id, label='video id')}/audio/audio.flac"


def transcript_key(video_id: str) -> str:
    return f"videos/{validate_identifier(video_id, label='video id')}/transcript.json"


def manifest_key(video_id: str) -> str:
    return f"videos/{validate_identifier(video_id, label='video id')}/manifest.json"


def visual_analysis_key(video_id: str) -> str:
    return f"videos/{validate_identifier(video_id, label='video id')}/visual_analysis.json"


def alignment_key(video_id: str) -> str:
    return f"videos/{validate_identifier(video_id, label='video id')}/alignment.json"


def transcribe_raw_key(video_id: str, job_name: str) -> str:
    vid = validate_identifier(video_id, label="video id")
    if not isinstance(job_name, str) or not TRANSCRIBE_JOB_PATTERN.fullmatch(job_name):
        raise InvalidStorageKeyError("Invalid transcribe job name.")
    return f"videos/{vid}/transcribe_raw/{job_name}.json"


def frame_id_for_timestamp(timestamp_seconds: float) -> str:
    """Deterministic frame id derived from the timestamp in the original video timeline."""
    millis = max(0, int(round(timestamp_seconds * 1000)))
    return f"frame_{millis:09d}"


def validate_s3_key(key: str) -> str:
    """Reject any S3 key that does not match the application's key layout."""
    if (
        not isinstance(key, str)
        or len(key) > MAX_KEY_LENGTH
        or not S3_KEY_PATTERN.fullmatch(key)
    ):
        raise InvalidStorageKeyError("Invalid storage key.")
    return key
