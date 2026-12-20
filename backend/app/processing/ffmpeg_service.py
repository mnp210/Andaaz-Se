"""FFmpeg and ffprobe media probing, audio extraction, frame sampling, and artifact upload."""

from collections.abc import Callable
from datetime import UTC, datetime
import json
import logging
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from app.config import Settings
from app.errors import StorageError
from app.schemas.media import (
    ExtractedAudioArtifact,
    ExtractedFrameArtifact,
    MediaArtifactManifest,
    ProbedVideoMetadata,
)
from app.services.storage import VideoStorage
from app.services.storage_keys import (
    audio_key,
    frame_id_for_timestamp,
    frame_key,
    manifest_key,
    validate_identifier,
)

logger = logging.getLogger(__name__)

_SHOWINFO_PTS_RE = re.compile(
    r"\[Parsed_showinfo[^\]]*\][^\n]*?\bn:\s*(\d+)\b[^\n]*?\bpts_time:\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)"
)

_URL_REDACT_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_QUERY_SECRET_REDACT_RE = re.compile(
    r"(?:[?&](?:X-Amz-[A-Za-z0-9_-]+|token|sig|signature|key|secret|password)=[^\s&'\"]+)",
    re.IGNORECASE,
)
_AWS_KEY_REDACT_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_WIN_PATH_REDACT_RE = re.compile(r"\b[A-Za-z]:[\\/][^\s'\"]+")
_UNC_PATH_REDACT_RE = re.compile(r"\\\\[^\s'\"]+")
_UNIX_PATH_REDACT_RE = re.compile(r"(?<![A-Za-z0-9])/(?:[A-Za-z0-9._-]+/)+[A-Za-z0-9._?\-=&%]+")

_CORRUPT_MEDIA_MARKERS: tuple[str, ...] = (
    "invalid data found when processing input",
    "moov atom not found",
    "ebml header parsing failed",
    "error reading header",
    "could not find codec parameters",
    "unknown format",
    "invalid argument",
    "end of file",
    "does not contain any stream",
    "unsupported codec",
    "decoder",
)


class MediaProcessingError(Exception):
    """Structured base error for media probing and extraction failures."""

    def __init__(
        self,
        public_message: str,
        *,
        error_code: str,
        retryable: bool = False,
    ) -> None:
        super().__init__(public_message)
        self.public_message = public_message
        self.error_code = error_code
        self.retryable = retryable


class MediaToolUnavailableError(MediaProcessingError):
    """Raised when ffmpeg or ffprobe is missing or not executable."""

    def __init__(self, tool_name: str = "ffmpeg") -> None:
        safe_tool = "ffprobe" if "probe" in tool_name.lower() else "ffmpeg"
        super().__init__(
            f"Required media processing tool ({safe_tool}) is unavailable on the worker.",
            error_code="MEDIA_TOOL_UNAVAILABLE",
            retryable=False,
        )


class CorruptedMediaError(MediaProcessingError):
    """Raised when an uploaded media file is unreadable, truncated, or malformed."""

    def __init__(
        self,
        public_message: str = "Uploaded video file is corrupted or unreadable.",
        *,
        error_code: str = "CORRUPTED_MEDIA",
    ) -> None:
        super().__init__(
            public_message,
            error_code=error_code,
            retryable=False,
        )


class MediaValidationError(MediaProcessingError):
    """Raised when probed video metadata violates duration, size, or stream requirements."""

    def __init__(
        self,
        public_message: str,
        *,
        error_code: str = "INVALID_MEDIA_METADATA",
    ) -> None:
        super().__init__(
            public_message,
            error_code=error_code,
            retryable=False,
        )


class MediaProcessingTimeoutError(MediaProcessingError):
    """Raised when an ffmpeg or ffprobe subprocess exceeds its configured timeout."""

    def __init__(self, stage: str) -> None:
        super().__init__(
            f"Media processing timed out during {stage}.",
            error_code="MEDIA_PROCESSING_TIMEOUT",
            retryable=True,
        )


class MediaExtractionError(MediaProcessingError):
    """Raised when audio or frame extraction fails unexpectedly."""

    def __init__(
        self,
        public_message: str = "Failed to extract media artifacts from video.",
        *,
        error_code: str = "MEDIA_EXTRACTION_FAILED",
        retryable: bool = False,
    ) -> None:
        super().__init__(
            public_message,
            error_code=error_code,
            retryable=retryable,
        )


def _safe_child_path(root: Path, relative_name: str) -> Path:
    """Resolve a child path inside root and reject any path traversal outside root."""
    resolved_root = root.resolve()
    candidate = (resolved_root / relative_name).resolve()
    if resolved_root not in candidate.parents:
        raise ValueError("Output path escaped isolated temporary directory.")
    return candidate


def _parse_frame_rate(raw_rate: object) -> float | None:
    """Parse an ffprobe rational frame-rate string (e.g. '30000/1001') into float FPS."""
    if raw_rate is None:
        return None
    text = str(raw_rate).strip()
    if not text or text == "0/0":
        return None
    if "/" in text:
        num_str, den_str = text.split("/", 1)
        try:
            num = float(num_str)
            den = float(den_str)
        except ValueError:
            return None
        if den <= 0.0 or num <= 0.0:
            return None
        fps = num / den
    else:
        try:
            fps = float(text)
        except ValueError:
            return None
    if not math.isfinite(fps) or fps <= 0.0 or fps > 1000.0:
        return None
    return round(fps, 4)


def _parse_positive_float(raw_val: object) -> float | None:
    if raw_val is None:
        return None
    try:
        val = float(str(raw_val).strip())
    except ValueError:
        return None
    if not math.isfinite(val) or val <= 0.0:
        return None
    return val


def _parse_positive_int(raw_val: object) -> int | None:
    if raw_val is None:
        return None
    try:
        val = int(str(raw_val).strip())
    except ValueError:
        return None
    return val if val > 0 else None


def parse_showinfo_timestamps(stderr_text: str) -> dict[int, float]:
    """Extract frame index -> original presentation timestamp (seconds) from FFmpeg showinfo output."""
    timestamps: dict[int, float] = {}
    for match in _SHOWINFO_PTS_RE.finditer(stderr_text):
        idx = int(match.group(1))
        pts_seconds = float(match.group(2))
        if math.isfinite(pts_seconds) and pts_seconds >= 0.0:
            timestamps[idx] = pts_seconds
    return timestamps


def _looks_like_corrupt_input(stderr_text: str) -> bool:
    lowered = stderr_text.lower()
    return any(marker in lowered for marker in _CORRUPT_MEDIA_MARKERS)


def format_return_code(returncode: int) -> str:
    """Format a subprocess exit code with signed and 32-bit hex representations."""
    unsigned = returncode & 0xFFFFFFFF
    signed = unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned
    return f"{returncode} (signed={signed}, hex=0x{unsigned:08x})"


def sanitize_media_stderr(
    stderr_text: str,
    *,
    max_lines: int = 4,
    max_chars: int = 320,
) -> str:
    """Extract a short diagnostic summary from FFmpeg/ffprobe stderr with paths, URLs, and secrets redacted."""
    if not stderr_text:
        return ""

    candidate_lines: list[str] = []
    for raw_line in stderr_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or "User Data=" in stripped:
            continue
        redacted = _URL_REDACT_RE.sub("<redacted-url>", stripped)
        redacted = _QUERY_SECRET_REDACT_RE.sub("?<redacted-params>", redacted)
        redacted = _AWS_KEY_REDACT_RE.sub("<redacted-key>", redacted)
        redacted = _WIN_PATH_REDACT_RE.sub("<path>", redacted)
        redacted = _UNC_PATH_REDACT_RE.sub("<path>", redacted)
        redacted = _UNIX_PATH_REDACT_RE.sub("<path>", redacted)
        candidate_lines.append(redacted)

    if not candidate_lines:
        return ""

    summary = " | ".join(candidate_lines[-max_lines:])
    if len(summary) > max_chars:
        return summary[-max_chars:]
    return summary


class FFmpegMediaService:
    """Storage-agnostic FFmpeg/ffprobe service for probing and artifact extraction."""

    def __init__(
        self,
        *,
        ffmpeg_path: str = "ffmpeg",
        ffprobe_path: str = "ffprobe",
        ffprobe_timeout_seconds: int = 30,
        ffmpeg_timeout_seconds: int = 300,
        max_video_mb: int = 200,
        max_video_seconds: int = 600,
        audio_sample_rate: int = 16000,
        audio_channels: int = 1,
        require_audio_stream: bool = False,
        frame_sample_interval_seconds: float = 2.0,
        max_extracted_frames: int = 60,
        frame_max_dimension: int = 1280,
        frame_jpeg_quality: int = 3,
        temp_dir: str | Path | None = None,
    ) -> None:
        self._ffmpeg_path = ffmpeg_path.strip() or "ffmpeg"
        self._ffprobe_path = ffprobe_path.strip() or "ffprobe"
        self._ffprobe_timeout = max(1, ffprobe_timeout_seconds)
        self._ffmpeg_timeout = max(5, ffmpeg_timeout_seconds)
        self._max_video_mb = max_video_mb
        self._max_video_bytes = max_video_mb * 1024 * 1024
        self._max_video_seconds = float(max_video_seconds)
        self._audio_sample_rate = audio_sample_rate
        self._audio_channels = audio_channels
        self._require_audio_stream = require_audio_stream
        self._frame_interval = frame_sample_interval_seconds
        self._max_frames = max_extracted_frames
        self._frame_max_dimension = frame_max_dimension
        self._frame_jpeg_quality = frame_jpeg_quality
        self._temp_dir = str(temp_dir) if temp_dir else None

    @classmethod
    def from_settings(cls, settings: Settings) -> "FFmpegMediaService":
        """Build FFmpegMediaService from application Settings."""
        return cls(
            ffmpeg_path=settings.FFMPEG_PATH,
            ffprobe_path=settings.FFPROBE_PATH,
            ffprobe_timeout_seconds=settings.FFPROBE_TIMEOUT_SECONDS,
            ffmpeg_timeout_seconds=settings.FFMPEG_TIMEOUT_SECONDS,
            max_video_mb=settings.MAX_VIDEO_MB,
            max_video_seconds=settings.MAX_VIDEO_SECONDS,
            audio_sample_rate=settings.AUDIO_SAMPLE_RATE,
            audio_channels=settings.AUDIO_CHANNELS,
            require_audio_stream=settings.REQUIRE_AUDIO_STREAM,
            frame_sample_interval_seconds=settings.FRAME_SAMPLE_INTERVAL_SECONDS,
            max_extracted_frames=settings.MAX_EXTRACTED_FRAMES,
            frame_max_dimension=settings.FRAME_MAX_DIMENSION,
            frame_jpeg_quality=settings.FRAME_JPEG_QUALITY,
            temp_dir=settings.WORKER_TEMP_DIR.strip() or None,
        )

    @staticmethod
    def _resolve_executable(configured: str, *, tool_label: str) -> str:
        candidate_path = Path(configured)
        if candidate_path.is_file():
            return str(candidate_path.resolve())
        located = shutil.which(configured)
        if located:
            return located
        raise MediaToolUnavailableError(tool_label)

    def _run_command(
        self,
        args: list[str],
        *,
        timeout_seconds: int,
        stage: str,
        tool_label: str,
    ) -> subprocess.CompletedProcess[str]:
        """Run a subprocess safely with shell=False and structured timeout/OS error handling."""
        try:
            return subprocess.run(
                args,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                check=False,
            )
        except (FileNotFoundError, PermissionError) as exc:
            logger.error("Media executable unavailable during %s (%s)", stage, tool_label)
            raise MediaToolUnavailableError(tool_label) from exc
        except subprocess.TimeoutExpired as exc:
            logger.warning(
                "Media subprocess timed out (stage=%s, timeout_seconds=%s)",
                stage,
                timeout_seconds,
            )
            raise MediaProcessingTimeoutError(stage) from exc
        except OSError as exc:
            logger.error("OS error invoking media tool during %s (%s)", stage, type(exc).__name__)
            raise MediaExtractionError(
                f"Media tool execution failed during {stage}.",
                error_code="MEDIA_SUBPROCESS_OS_ERROR",
                retryable=True,
            ) from exc

    def verify_binaries(self) -> tuple[str, str]:
        """Verify both ffprobe and ffmpeg exist and respond to -version."""
        ffprobe_bin = self._resolve_executable(self._ffprobe_path, tool_label="ffprobe")
        ffmpeg_bin = self._resolve_executable(self._ffmpeg_path, tool_label="ffmpeg")

        probe_check = self._run_command(
            [ffprobe_bin, "-version"],
            timeout_seconds=min(10, self._ffprobe_timeout),
            stage="ffprobe_verify",
            tool_label="ffprobe",
        )
        if probe_check.returncode != 0:
            raise MediaToolUnavailableError("ffprobe")

        ffmpeg_check = self._run_command(
            [ffmpeg_bin, "-version"],
            timeout_seconds=min(10, self._ffmpeg_timeout),
            stage="ffmpeg_verify",
            tool_label="ffmpeg",
        )
        if ffmpeg_check.returncode != 0:
            raise MediaToolUnavailableError("ffmpeg")

        return ffprobe_bin, ffmpeg_bin

    def probe_video(
        self,
        video_path: Path,
        *,
        ffprobe_bin: str | None = None,
    ) -> ProbedVideoMetadata:
        """Inspect container, video stream, and audio stream metadata via ffprobe."""
        resolved_input = video_path.resolve()
        if not resolved_input.is_file():
            raise CorruptedMediaError(
                "Source video file does not exist.",
                error_code="VIDEO_FILE_MISSING",
            )
        actual_size = resolved_input.stat().st_size
        if actual_size <= 0:
            raise CorruptedMediaError(
                "Source video file is empty.",
                error_code="EMPTY_VIDEO_FILE",
            )

        executable = ffprobe_bin or self._resolve_executable(
            self._ffprobe_path, tool_label="ffprobe"
        )
        result = self._run_command(
            [
                executable,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(resolved_input),
            ],
            timeout_seconds=self._ffprobe_timeout,
            stage="probe",
            tool_label="ffprobe",
        )
        if result.returncode != 0:
            logger.warning(
                "ffprobe failed (returncode=%s, detail=%s)",
                format_return_code(result.returncode),
                sanitize_media_stderr(result.stderr),
            )
            raise CorruptedMediaError()

        try:
            payload = json.loads(result.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise CorruptedMediaError("Unable to parse video metadata.") from exc

        if not isinstance(payload, dict):
            raise CorruptedMediaError("Unexpected metadata structure from ffprobe.")

        streams_raw = payload.get("streams")
        format_raw = payload.get("format")
        streams = streams_raw if isinstance(streams_raw, list) else []
        fmt = format_raw if isinstance(format_raw, dict) else {}

        video_stream: dict[str, object] | None = None
        audio_stream: dict[str, object] | None = None

        for stream in streams:
            if not isinstance(stream, dict):
                continue
            codec_type = str(stream.get("codec_type") or "").lower()
            disposition = stream.get("disposition")
            attached_pic = (
                isinstance(disposition, dict) and disposition.get("attached_pic") == 1
            )
            if codec_type == "video" and not attached_pic and video_stream is None:
                video_stream = stream
            elif codec_type == "audio" and audio_stream is None:
                audio_stream = stream

        if video_stream is None:
            raise MediaValidationError(
                "Uploaded file does not contain a usable video stream.",
                error_code="MISSING_VIDEO_STREAM",
            )

        video_codec = str(video_stream.get("codec_name") or "").strip()
        if not video_codec or video_codec == "unknown":
            raise MediaValidationError(
                "Uploaded video uses an unrecognized video codec.",
                error_code="UNSUPPORTED_VIDEO_CODEC",
            )

        width = _parse_positive_int(video_stream.get("width"))
        height = _parse_positive_int(video_stream.get("height"))
        if width is None or height is None:
            raise MediaValidationError(
                "Uploaded video has invalid frame dimensions.",
                error_code="INVALID_VIDEO_DIMENSIONS",
            )

        fps = _parse_frame_rate(video_stream.get("avg_frame_rate")) or _parse_frame_rate(
            video_stream.get("r_frame_rate")
        )
        if fps is None:
            raise MediaValidationError(
                "Uploaded video has an invalid frame rate.",
                error_code="INVALID_FRAME_RATE",
            )

        duration = _parse_positive_float(fmt.get("duration")) or _parse_positive_float(
            video_stream.get("duration")
        )
        if duration is None:
            raise CorruptedMediaError(
                "Unable to determine a valid positive duration for the uploaded video.",
                error_code="INVALID_VIDEO_DURATION",
            )

        container_format = str(fmt.get("format_name") or "").strip() or "unknown"
        probed_size = _parse_positive_int(fmt.get("size")) or actual_size

        has_audio = audio_stream is not None
        audio_codec: str | None = None
        audio_sample_rate: int | None = None
        audio_channels: int | None = None
        if audio_stream is not None:
            raw_acodec = str(audio_stream.get("codec_name") or "").strip()
            audio_codec = raw_acodec or None
            audio_sample_rate = _parse_positive_int(audio_stream.get("sample_rate"))
            audio_channels = _parse_positive_int(audio_stream.get("channels"))

        metadata = ProbedVideoMetadata(
            duration_seconds=round(duration, 3),
            size_bytes=max(actual_size, probed_size),
            container_format=container_format,
            width=width,
            height=height,
            frame_rate=fps,
            video_codec=video_codec,
            has_audio=has_audio,
            audio_codec=audio_codec,
            audio_sample_rate=audio_sample_rate,
            audio_channels=audio_channels,
        )
        self.validate_probed_media(metadata)
        return metadata

    def validate_probed_media(self, metadata: ProbedVideoMetadata) -> None:
        """Enforce size, duration, dimension, and optional audio-stream policies."""
        if metadata.size_bytes > self._max_video_bytes:
            raise MediaValidationError(
                f"Uploaded video exceeds the maximum allowed size of {self._max_video_mb} MB.",
                error_code="VIDEO_SIZE_EXCEEDED",
            )
        if metadata.duration_seconds > self._max_video_seconds:
            max_seconds = int(self._max_video_seconds)
            minutes_suffix = (
                f" ({max_seconds // 60} minutes)"
                if max_seconds >= 60 and max_seconds % 60 == 0
                else ""
            )
            raise MediaValidationError(
                f"Uploaded video exceeds the maximum allowed duration of {max_seconds} seconds{minutes_suffix}.",
                error_code="VIDEO_DURATION_EXCEEDED",
            )
        if self._require_audio_stream and not metadata.has_audio:
            raise MediaValidationError(
                "Uploaded video does not contain an audio stream.",
                error_code="MISSING_AUDIO_STREAM",
            )

    def extract_audio_flac(
        self,
        video_path: Path,
        output_dir: Path,
        *,
        ffmpeg_bin: str | None = None,
    ) -> Path:
        """Extract a mono 16 kHz FLAC audio track suitable for Amazon Transcribe."""
        resolved_input = video_path.resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        audio_output = _safe_child_path(output_dir, "audio.flac")
        executable = ffmpeg_bin or self._resolve_executable(
            self._ffmpeg_path, tool_label="ffmpeg"
        )

        result = self._run_command(
            [
                executable,
                "-hide_banner",
                "-nostdin",
                "-y",
                "-i",
                str(resolved_input),
                "-vn",
                "-sn",
                "-dn",
                "-ac",
                str(self._audio_channels),
                "-ar",
                str(self._audio_sample_rate),
                "-c:a",
                "flac",
                str(audio_output),
            ],
            timeout_seconds=self._ffmpeg_timeout,
            stage="audio_extraction",
            tool_label="ffmpeg",
        )
        if result.returncode != 0:
            logger.warning(
                "FFmpeg audio extraction failed (returncode=%s, detail=%s)",
                format_return_code(result.returncode),
                sanitize_media_stderr(result.stderr),
            )
            if _looks_like_corrupt_input(result.stderr):
                raise CorruptedMediaError()
            raise MediaExtractionError(
                "Failed to extract audio stream from video.",
                error_code="AUDIO_EXTRACTION_FAILED",
                retryable=False,
            )

        if not audio_output.is_file() or audio_output.stat().st_size <= 0:
            raise MediaExtractionError(
                "Audio extraction produced an empty file.",
                error_code="EMPTY_AUDIO_ARTIFACT",
                retryable=False,
            )

        return audio_output

    def compute_effective_frame_interval(self, duration_seconds: float) -> float:
        """Compute frame sampling interval respecting both configured cadence and max frame cap."""
        min_for_cap = duration_seconds / float(self._max_frames)
        return round(max(self._frame_interval, min_for_cap), 6)

    def extract_frames(
        self,
        video_path: Path,
        output_dir: Path,
        *,
        duration_seconds: float,
        ffmpeg_bin: str | None = None,
    ) -> tuple[float, list[tuple[float, Path]]]:
        """Extract timestamped JPEG frames preserving original video timeline timestamps."""
        resolved_input = video_path.resolve()
        frames_dir = _safe_child_path(output_dir, "frames")
        frames_dir.mkdir(parents=True, exist_ok=True)
        pattern_target = _safe_child_path(frames_dir, "raw_%06d.jpg")

        effective_interval = self.compute_effective_frame_interval(duration_seconds)
        vf_filter = (
            f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{effective_interval:.6f})',"
            f"scale='min({self._frame_max_dimension},iw)':-2,"
            "showinfo"
        )
        executable = ffmpeg_bin or self._resolve_executable(
            self._ffmpeg_path, tool_label="ffmpeg"
        )

        result = self._run_command(
            [
                executable,
                "-hide_banner",
                "-nostdin",
                "-y",
                "-i",
                str(resolved_input),
                "-vf",
                vf_filter,
                "-fps_mode",
                "vfr",
                "-q:v",
                str(self._frame_jpeg_quality),
                "-frames:v",
                str(self._max_frames),
                str(pattern_target),
            ],
            timeout_seconds=self._ffmpeg_timeout,
            stage="frame_extraction",
            tool_label="ffmpeg",
        )
        if result.returncode != 0:
            logger.warning(
                "FFmpeg frame extraction failed (returncode=%s, detail=%s)",
                format_return_code(result.returncode),
                sanitize_media_stderr(result.stderr),
            )
            if _looks_like_corrupt_input(result.stderr):
                raise CorruptedMediaError()
            raise MediaExtractionError(
                "Failed to extract visual frames from video.",
                error_code="FRAME_EXTRACTION_FAILED",
                retryable=False,
            )

        raw_files = sorted(
            p for p in frames_dir.glob("raw_*.jpg") if p.is_file() and p.stat().st_size > 0
        )
        if not raw_files:
            raise MediaExtractionError(
                "No visual frames could be extracted from the uploaded video.",
                error_code="NO_FRAMES_EXTRACTED",
                retryable=False,
            )

        showinfo_pts = parse_showinfo_timestamps(result.stderr or "")
        timestamped_frames: list[tuple[float, Path]] = []

        for idx, frame_path in enumerate(raw_files):
            resolved_frame = _safe_child_path(frames_dir, frame_path.name)
            raw_ts = showinfo_pts.get(idx, idx * effective_interval)
            clamped_ts = min(max(0.0, raw_ts), duration_seconds)
            timestamped_frames.append((round(clamped_ts, 3), resolved_frame))

        return effective_interval, timestamped_frames

    def process_and_store(
        self,
        *,
        video_id: str,
        original_video_key: str,
        video_path: Path,
        storage: VideoStorage,
        on_substage: Callable[[str], None] | None = None,
    ) -> MediaArtifactManifest:
        """Probe, extract audio + frames in isolated temp storage, upload artifacts, and clean up.

        Original uploaded video is never modified or deleted. If artifact uploads fail mid-way,
        partially uploaded derived artifacts are cleaned up best-effort.
        """
        validate_identifier(video_id, label="video id")
        workdir = Path(
            tempfile.mkdtemp(prefix="andaaz_ffmpeg_", dir=self._temp_dir)
        )
        uploaded_derived_keys: list[str] = []

        try:
            ffprobe_bin, ffmpeg_bin = self.verify_binaries()

            if on_substage is not None:
                on_substage("probing")
            metadata = self.probe_video(video_path, ffprobe_bin=ffprobe_bin)

            audio_local_path: Path | None = None
            if metadata.has_audio:
                if on_substage is not None:
                    on_substage("extracting_audio")
                audio_local_path = self.extract_audio_flac(
                    video_path,
                    workdir,
                    ffmpeg_bin=ffmpeg_bin,
                )

            if on_substage is not None:
                on_substage("extracting_frames")
            effective_interval, extracted_frames = self.extract_frames(
                video_path,
                workdir,
                duration_seconds=metadata.duration_seconds,
                ffmpeg_bin=ffmpeg_bin,
            )

            if on_substage is not None:
                on_substage("uploading_artifacts")

            audio_artifact: ExtractedAudioArtifact | None = None
            if audio_local_path is not None:
                target_audio_key = audio_key(video_id)
                storage.put_file(
                    target_audio_key,
                    audio_local_path,
                    content_type="audio/flac",
                )
                uploaded_derived_keys.append(target_audio_key)
                audio_artifact = ExtractedAudioArtifact(
                    storage_key=target_audio_key,
                    format="flac",
                    sample_rate=self._audio_sample_rate,
                    channels=self._audio_channels,
                    size_bytes=audio_local_path.stat().st_size,
                )

            frame_artifacts: list[ExtractedFrameArtifact] = []
            seen_frame_ids: set[str] = set()
            for ts_seconds, local_frame_path in extracted_frames:
                fid = frame_id_for_timestamp(ts_seconds)
                if fid in seen_frame_ids:
                    continue
                seen_frame_ids.add(fid)

                target_frame_key = frame_key(video_id, fid)
                storage.put_file(
                    target_frame_key,
                    local_frame_path,
                    content_type="image/jpeg",
                )
                uploaded_derived_keys.append(target_frame_key)
                frame_artifacts.append(
                    ExtractedFrameArtifact(
                        frame_id=fid,
                        timestamp_seconds=ts_seconds,
                        storage_key=target_frame_key,
                        size_bytes=local_frame_path.stat().st_size,
                    )
                )

            manifest = MediaArtifactManifest(
                video_id=video_id,
                storage_backend=storage.backend_name,
                original_video_key=original_video_key,
                source_metadata=metadata,
                audio=audio_artifact,
                frames=frame_artifacts,
                frame_sample_interval_seconds=effective_interval,
                created_at=datetime.now(UTC).isoformat(),
            )

            manifest_local_path = _safe_child_path(workdir, "manifest.json")
            manifest_local_path.write_text(
                manifest.model_dump_json(indent=2),
                encoding="utf-8",
            )
            target_manifest_key = manifest_key(video_id)
            storage.put_file(
                target_manifest_key,
                manifest_local_path,
                content_type="application/json",
            )
            uploaded_derived_keys.append(target_manifest_key)
            return manifest

        except Exception:
            for derived_key in reversed(uploaded_derived_keys):
                try:
                    storage.delete(derived_key)
                except StorageError:
                    logger.warning("Best-effort cleanup of partial derived artifact failed.")
                except Exception:
                    logger.warning("Unexpected error cleaning up partial derived artifact.")
            raise
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
