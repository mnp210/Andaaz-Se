"""Tests for FFmpeg/ffprobe media probing, extraction, storage, and worker lifecycles."""

from collections.abc import Callable, Iterator
import json
import logging
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import parse_qs, urlparse

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws
import pytest
import requests

from app.config import Settings
from app.dependencies import ServiceContainer
from app.errors import StorageConfigurationError, StorageUnavailableError
from app.main import create_app
from app.processing.ffmpeg_service import (
    CorruptedMediaError,
    FFmpegMediaService,
    MediaExtractionError,
    MediaProcessingTimeoutError,
    MediaToolUnavailableError,
    MediaValidationError,
    format_return_code,
    parse_showinfo_timestamps,
    sanitize_media_stderr,
)
from app.schemas.job import JobStatus
from app.services.s3_storage import S3VideoStorage
from app.services.storage import LocalVideoStorage
from app.services.storage_keys import audio_key, frame_key, manifest_key
from app.worker.pipeline import load_media_manifest
from app.worker.runner import build_worker_runner

BUCKET = "andaaz-media-test-bucket"
REGION = "ap-south-1"
SAMPLE_VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"m" * 4096

HAS_REAL_FFMPEG = (
    shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
)


def _ffprobe_json(
    *,
    duration: str = "12.500",
    size: str = "4120",
    format_name: str = "mov,mp4,m4a,3gp,3g2,mj2",
    width: int = 1920,
    height: int = 1080,
    avg_frame_rate: str = "30000/1001",
    video_codec: str = "h264",
    include_video: bool = True,
    include_audio: bool = True,
    audio_codec: str = "aac",
    sample_rate: str = "44100",
    channels: int = 2,
) -> str:
    streams: list[dict[str, object]] = []
    if include_video:
        streams.append(
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": video_codec,
                "width": width,
                "height": height,
                "avg_frame_rate": avg_frame_rate,
                "r_frame_rate": avg_frame_rate,
                "duration": duration,
            }
        )
    if include_audio:
        streams.append(
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": audio_codec,
                "sample_rate": sample_rate,
                "channels": channels,
            }
        )
    return json.dumps(
        {
            "streams": streams,
            "format": {
                "format_name": format_name,
                "duration": duration,
                "size": size,
            },
        }
    )


def _install_mock_ffmpeg(
    monkeypatch: pytest.MonkeyPatch,
    *,
    probe_stdout: str | None = None,
    probe_returncode: int = 0,
    audio_returncode: int = 0,
    frame_returncode: int = 0,
    frame_timestamps: tuple[float, ...] = (0.0, 2.033, 4.067),
    stderr_on_fail: str = "Invalid data found when processing input",
    timeout_stage: str | None = None,
) -> list[list[str]]:
    """Patch shutil.which and subprocess.run for deterministic unit and worker testing."""
    recorded_calls: list[list[str]] = []
    effective_probe = probe_stdout if probe_stdout is not None else _ffprobe_json()

    monkeypatch.setattr(
        shutil,
        "which",
        lambda name: f"/mock/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None,
    )

    def _fake_run(
        args: list[str],
        *,
        shell: bool = False,
        timeout: int | None = None,
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        assert shell is False, "Subprocess execution must never set shell=True"
        cmd = [str(a) for a in args]
        recorded_calls.append(cmd)
        exe = Path(cmd[0]).name.lower()

        if "-version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=f"{exe} version mock\n", stderr="")

        if "probe" in exe:
            if timeout_stage == "probe":
                raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout or 30)
            if probe_returncode != 0:
                return subprocess.CompletedProcess(
                    cmd, probe_returncode, stdout="", stderr=stderr_on_fail
                )
            return subprocess.CompletedProcess(cmd, 0, stdout=effective_probe, stderr="")

        # ffmpeg audio extraction
        if "flac" in cmd:
            if timeout_stage == "audio_extraction":
                raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout or 180)
            if audio_returncode != 0:
                return subprocess.CompletedProcess(
                    cmd, audio_returncode, stdout="", stderr=stderr_on_fail
                )
            out_path = Path(cmd[-1])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"fLaC\x00\x00\x00\x22mockflacpayload")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        # ffmpeg frame extraction
        if timeout_stage == "frame_extraction":
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout or 180)
        if frame_returncode != 0:
            return subprocess.CompletedProcess(
                cmd, frame_returncode, stdout="", stderr=stderr_on_fail
            )

        pattern_path = Path(cmd[-1])
        pattern_path.parent.mkdir(parents=True, exist_ok=True)
        showinfo_lines: list[str] = []
        for idx, ts in enumerate(frame_timestamps, start=1):
            frame_file = pattern_path.parent / f"raw_{idx:06d}.jpg"
            frame_file.write_bytes(b"\xff\xd8\xff\xe0" + f"frame-{idx}-{ts}".encode())
            showinfo_lines.append(
                f"[Parsed_showinfo_2 @ 0x01] n:   {idx - 1} pts: {int(ts * 1000)} pts_time:{ts:.6f} fmt:yuvj420p"
            )
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout="",
            stderr="\n".join(showinfo_lines) + "\n",
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    return recorded_calls


@pytest.fixture
def moto_s3_bucket(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing-secret")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    with mock_aws():
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(
            Bucket=BUCKET,
            CreateBucketConfiguration={"LocationConstraint": REGION},
        )
        yield s3


# ------------------------------------------- probing, extraction & timestamps ---------


def test_probe_video_parses_metadata_and_enforces_shell_false(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_mock_ffmpeg(monkeypatch)
    video_file = tmp_path / "sample.mp4"
    video_file.write_bytes(SAMPLE_VIDEO_BYTES)

    service = FFmpegMediaService(temp_dir=tmp_path)
    meta = service.probe_video(video_file)

    assert meta.duration_seconds == 12.5
    assert meta.width == 1920
    assert meta.height == 1080
    assert meta.frame_rate == pytest.approx(29.97, rel=1e-3)
    assert meta.video_codec == "h264"
    assert meta.has_audio is True
    assert meta.audio_codec == "aac"
    assert meta.audio_sample_rate == 44100
    assert meta.audio_channels == 2
    assert "mp4" in meta.container_format
    assert meta.size_bytes >= len(SAMPLE_VIDEO_BYTES)
    assert any("-show_streams" in call for call in calls)


def test_audio_and_frame_extraction_preserve_original_showinfo_timestamps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_mock_ffmpeg(
        monkeypatch,
        frame_timestamps=(0.0, 2.033, 4.067, 8.125),
    )
    video_file = tmp_path / "cook.mp4"
    video_file.write_bytes(SAMPLE_VIDEO_BYTES)
    scratch = tmp_path / "scratch"
    storage = LocalVideoStorage(tmp_path / "media")

    service = FFmpegMediaService(
        audio_sample_rate=16000,
        audio_channels=1,
        frame_sample_interval_seconds=2.0,
        max_extracted_frames=60,
        frame_max_dimension=1280,
        temp_dir=scratch,
    )
    scratch.mkdir()

    manifest = service.process_and_store(
        video_id="vid_cook01",
        original_video_key="videos/vid_cook01/original.mp4",
        video_path=video_file,
        storage=storage,
    )

    # Scratch directory was cleaned up inside scratch
    assert list(scratch.iterdir()) == []

    # Audio FLAC verified
    assert manifest.audio is not None
    assert manifest.audio.storage_key == "videos/vid_cook01/audio/audio.flac"
    assert manifest.audio.format == "flac"
    assert manifest.audio.sample_rate == 16000
    assert manifest.audio.channels == 1
    assert storage.exists(manifest.audio.storage_key)

    # Exact original VFR presentation timestamps preserved
    assert [f.timestamp_seconds for f in manifest.frames] == [0.0, 2.033, 4.067, 8.125]
    assert [f.frame_id for f in manifest.frames] == [
        "frame_000000000",
        "frame_000002033",
        "frame_000004067",
        "frame_000008125",
    ]
    for frame in manifest.frames:
        assert frame.storage_key == frame_key("vid_cook01", frame.frame_id)
        assert storage.exists(frame.storage_key)

    # Audio command includes -ac 1 -ar 16000 -c:a flac -vn
    audio_cmd = next(c for c in calls if "flac" in c)
    assert "-vn" in audio_cmd
    assert audio_cmd[audio_cmd.index("-ac") + 1] == "1"
    assert audio_cmd[audio_cmd.index("-ar") + 1] == "16000"

    # Stored manifest round-trips cleanly
    loaded = load_media_manifest(storage, "vid_cook01")
    assert loaded == manifest


def test_parse_showinfo_timestamps_handles_multiple_lines() -> None:
    stderr = (
        "[Parsed_showinfo_1 @ 0x99] n:   0 pts: 0 pts_time:0.000000 pos: 48\n"
        "[Parsed_showinfo_1 @ 0x99] n:   1 pts: 2040 pts_time:2.040500 pos: 912\n"
    )
    parsed = parse_showinfo_timestamps(stderr)
    assert parsed == {0: 0.0, 1: 2.0405}


# ------------------------------------ missing audio, corrupt media & limits -----------


def test_missing_audio_stream_skips_flac_gracefully_or_fails_when_required(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_mock_ffmpeg(
        monkeypatch,
        probe_stdout=_ffprobe_json(include_audio=False),
    )
    video_file = tmp_path / "silent.mp4"
    video_file.write_bytes(SAMPLE_VIDEO_BYTES)
    storage = LocalVideoStorage(tmp_path / "media")

    # 1. Default (require_audio_stream=False): skips audio extraction, extracts frames
    lenient = FFmpegMediaService(require_audio_stream=False, temp_dir=tmp_path)
    manifest = lenient.process_and_store(
        video_id="vid_silent",
        original_video_key="videos/vid_silent/original.mp4",
        video_path=video_file,
        storage=storage,
    )
    assert manifest.source_metadata.has_audio is False
    assert manifest.audio is None
    assert not storage.exists(audio_key("vid_silent"))
    assert len(manifest.frames) == 3
    assert not any("flac" in c for c in calls)

    # 2. Strict (require_audio_stream=True): rejects video with MISSING_AUDIO_STREAM
    strict = FFmpegMediaService(require_audio_stream=True, temp_dir=tmp_path)
    with pytest.raises(MediaValidationError) as exc_info:
        strict.probe_video(video_file)
    assert exc_info.value.error_code == "MISSING_AUDIO_STREAM"
    assert exc_info.value.retryable is False


def test_corrupted_or_out_of_bounds_media_is_rejected_permanently(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    video_file = tmp_path / "bad.mp4"
    video_file.write_bytes(SAMPLE_VIDEO_BYTES)

    # 1. Non-zero ffprobe exit (corrupted container)
    _install_mock_ffmpeg(monkeypatch, probe_returncode=1)
    svc = FFmpegMediaService(temp_dir=tmp_path)
    with pytest.raises(CorruptedMediaError) as corrupt_exc:
        svc.probe_video(video_file)
    assert corrupt_exc.value.retryable is False

    # 2. Missing video stream (audio-only file disguised as .mp4)
    _install_mock_ffmpeg(monkeypatch, probe_stdout=_ffprobe_json(include_video=False))
    with pytest.raises(MediaValidationError) as no_vid_exc:
        svc.probe_video(video_file)
    assert no_vid_exc.value.error_code == "MISSING_VIDEO_STREAM"

    # 3. Exceeds configured MAX_VIDEO_SECONDS (custom override)
    _install_mock_ffmpeg(monkeypatch, probe_stdout=_ffprobe_json(duration="450.0"))
    short_limit_svc = FFmpegMediaService(max_video_seconds=300)
    with pytest.raises(MediaValidationError) as dur_exc:
        short_limit_svc.probe_video(video_file)
    assert dur_exc.value.error_code == "VIDEO_DURATION_EXCEEDED"
    assert dur_exc.value.retryable is False


def test_video_duration_boundaries_for_600_second_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default limit is 600s (10 minutes): 300s and 600s pass; >600s fails with VIDEO_DURATION_EXCEEDED."""
    settings = Settings(_env_file=None)
    assert settings.MAX_VIDEO_SECONDS == 600
    assert settings.FFMPEG_TIMEOUT_SECONDS == 300
    assert settings.MAX_VIDEO_MB == 200

    video_file = tmp_path / "boundary.mp4"
    video_file.write_bytes(SAMPLE_VIDEO_BYTES)
    svc = FFmpegMediaService.from_settings(settings)

    # 300s (5 minutes) — accepted
    _install_mock_ffmpeg(monkeypatch, probe_stdout=_ffprobe_json(duration="300.0"))
    meta_300 = svc.probe_video(video_file)
    assert meta_300.duration_seconds == 300.0

    # 600s (exact 10-minute boundary) — accepted and frame interval adapts to 60-frame cap
    _install_mock_ffmpeg(monkeypatch, probe_stdout=_ffprobe_json(duration="600.0"))
    meta_600 = svc.probe_video(video_file)
    assert meta_600.duration_seconds == 600.0
    assert svc.compute_effective_frame_interval(600.0) == 10.0

    # >600s (600.1s and 601.0s) — permanently rejected with clear 600s / 10-minute error
    for over_duration in ("600.1", "601.0"):
        _install_mock_ffmpeg(monkeypatch, probe_stdout=_ffprobe_json(duration=over_duration))
        with pytest.raises(MediaValidationError) as exc_info:
            svc.probe_video(video_file)
        assert exc_info.value.error_code == "VIDEO_DURATION_EXCEEDED"
        assert exc_info.value.retryable is False
        assert "600 seconds" in exc_info.value.public_message
        assert "10 minutes" in exc_info.value.public_message


def test_worker_pipeline_enforces_600_second_duration_boundary(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worker accepts 600s video and permanently fails >600s video with VIDEO_DURATION_EXCEEDED."""
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="media",
        MEDIA_EXTRACTION_ENABLED=True,
    )
    app = create_app(settings)

    # 1. Exact 600.0s video succeeds through async worker media extraction
    _install_mock_ffmpeg(
        monkeypatch,
        probe_stdout=_ffprobe_json(duration="600.0"),
        frame_timestamps=(0.0, 10.0, 20.0),
    )
    with TestClient(app) as client:
        up_ok = client.post(
            "/api/v1/videos",
            files={"file": ("ten_min_curry.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
        )
        assert up_ok.status_code == 201
        vid_ok = up_ok.json()["video_id"]
        proc_ok = client.post(f"/api/v1/videos/{vid_ok}/process")
        assert proc_ok.status_code == 202
        job_ok_id = proc_ok.json()["job_id"]

        runner = build_worker_runner(settings)
        outcome_ok = runner.run_once()
        assert outcome_ok is not None
        assert outcome_ok.outcome == "completed"

        status_ok = client.get(f"/api/v1/jobs/{job_ok_id}").json()
        assert status_ok["status"] == JobStatus.COMPLETED.value

        # 2. 601.0s video fails permanently with VIDEO_DURATION_EXCEEDED
        _install_mock_ffmpeg(
            monkeypatch,
            probe_stdout=_ffprobe_json(duration="601.0"),
            frame_timestamps=(0.0, 10.0),
        )
        up_over = client.post(
            "/api/v1/videos",
            files={"file": ("over_ten_min.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
        )
        assert up_over.status_code == 201
        vid_over = up_over.json()["video_id"]
        proc_over = client.post(f"/api/v1/videos/{vid_over}/process")
        assert proc_over.status_code == 202
        job_over_id = proc_over.json()["job_id"]

        outcome_over = runner.run_once()
        assert outcome_over is not None
        assert outcome_over.outcome == "failed"

        status_over = client.get(f"/api/v1/jobs/{job_over_id}").json()
        assert status_over["status"] == JobStatus.FAILED.value
        assert status_over["error"]["code"] == "VIDEO_DURATION_EXCEEDED"
        assert "600 seconds" in status_over["error"]["message"]
        assert "10 minutes" in status_over["error"]["message"]


# ------------------------ missing binary, timeout, non-zero exit & cleanup ------------


def test_missing_ffmpeg_or_ffprobe_raises_tool_unavailable_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    svc = FFmpegMediaService(
        ffmpeg_path="nonexistent_ffmpeg_binary",
        ffprobe_path="nonexistent_ffprobe_binary",
        temp_dir=tmp_path,
    )
    with pytest.raises(MediaToolUnavailableError) as exc_info:
        svc.verify_binaries()
    assert exc_info.value.error_code == "MEDIA_TOOL_UNAVAILABLE"
    assert exc_info.value.retryable is False


@pytest.mark.parametrize("stage", ["probe", "audio_extraction", "frame_extraction"])
def test_subprocess_timeout_raises_retryable_timeout_and_cleans_temp_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
) -> None:
    _install_mock_ffmpeg(monkeypatch, timeout_stage=stage)
    video_file = tmp_path / "slow.mp4"
    video_file.write_bytes(SAMPLE_VIDEO_BYTES)
    scratch = tmp_path / "scratch_timeout"
    scratch.mkdir()
    storage = LocalVideoStorage(tmp_path / "media")

    svc = FFmpegMediaService(temp_dir=scratch)
    with pytest.raises(MediaProcessingTimeoutError) as exc_info:
        svc.process_and_store(
            video_id="vid_slow",
            original_video_key="videos/vid_slow/original.mp4",
            video_path=video_file,
            storage=storage,
        )
    assert exc_info.value.retryable is True
    assert list(scratch.iterdir()) == []


def test_nonzero_ffmpeg_exit_does_not_leak_stderr_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sensitive_stderr = "Fatal crash on D:/secret/path/file.mp4?X-Amz-Signature=supersecret"
    _install_mock_ffmpeg(
        monkeypatch,
        frame_returncode=2,
        stderr_on_fail=sensitive_stderr,
    )
    video_file = tmp_path / "err.mp4"
    video_file.write_bytes(SAMPLE_VIDEO_BYTES)
    scratch = tmp_path / "scratch_err"
    scratch.mkdir()
    storage = LocalVideoStorage(tmp_path / "media")

    svc = FFmpegMediaService(temp_dir=scratch)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(MediaExtractionError) as exc_info:
            svc.process_and_store(
                video_id="vid_err",
                original_video_key="videos/vid_err/original.mp4",
                video_path=video_file,
                storage=storage,
            )

    assert "supersecret" not in exc_info.value.public_message
    assert "D:/secret" not in exc_info.value.public_message
    assert "supersecret" not in caplog.text
    assert "D:/secret" not in caplog.text
    assert list(scratch.iterdir()) == []


def test_sanitized_stderr_diagnostics_preserve_ffmpeg_error_and_redact_sensitive_tokens() -> None:
    """Actionable FFmpeg option/codec errors remain visible while paths, URLs, and keys are stripped."""
    formatted_rc = format_return_code(2880417800)
    assert "2880417800" in formatted_rc
    assert "0xabafb008" in formatted_rc
    assert "-1414549496" in formatted_rc

    option_err = sanitize_media_stderr(
        "Unrecognized option 'vsync'.\nError splitting the argument list: Option not found\n"
    )
    assert "Unrecognized option 'vsync'." in option_err
    assert "Option not found" in option_err

    secret_err = sanitize_media_stderr(
        "Error opening C:\\Users\\alice\\secret.mp4 and https://bucket.s3.amazonaws.com/k?X-Amz-Signature=topsecret key AKIAIOSFODNN7EXAMPLE"
    )
    assert "C:\\Users\\alice" not in secret_err
    assert "topsecret" not in secret_err
    assert "AKIAIOSFODNN7EXAMPLE" not in secret_err
    assert "<path>" in secret_err
    assert "<redacted-url>" in secret_err
    assert "<redacted-key>" in secret_err


def test_real_os_subprocess_execution_via_configurable_wrapper_scripts(
    tmp_path: Path,
) -> None:
    """Exercise real subprocess.run (without mocks) via configurable FFMPEG_PATH / FFPROBE_PATH."""
    helper_py = tmp_path / "fake_media_tool.py"
    helper_py.write_text(
        """
import json, pathlib, sys

mode = sys.argv[1]
args = sys.argv[2:]
if "-version" in args:
    print(f"{mode} synthetic version 1.0")
    sys.exit(0)
if mode == "probe":
    print(json.dumps({
        "streams": [
            {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 640, "height": 360, "avg_frame_rate": "25/1", "duration": "4.0"},
            {"index": 1, "codec_type": "audio", "codec_name": "aac", "sample_rate": "16000", "channels": 1}
        ],
        "format": {"format_name": "mp4", "duration": "4.0", "size": "4096"}
    }))
    sys.exit(0)
out = pathlib.Path(args[-1])
out.parent.mkdir(parents=True, exist_ok=True)
if "flac" in args:
    out.write_bytes(b"fLaC-real-subprocess")
else:
    for i, ts in enumerate((0.0, 2.0), start=1):
        (out.parent / f"raw_{i:06d}.jpg").write_bytes(b"\\xff\\xd8\\xff\\xe0jpg")
        sys.stderr.write(f"[Parsed_showinfo_0 @ 0x1] n: {i-1} pts: {i} pts_time:{ts:.6f}\\n")
sys.exit(0)
""".strip(),
        encoding="utf-8",
    )

    if sys.platform == "win32":
        ffprobe_wrapper = tmp_path / "custom_ffprobe.cmd"
        ffmpeg_wrapper = tmp_path / "custom_ffmpeg.cmd"
        ffprobe_wrapper.write_text(
            f'@"{sys.executable}" "{helper_py}" probe %*\r\n', encoding="utf-8"
        )
        ffmpeg_wrapper.write_text(
            f'@"{sys.executable}" "{helper_py}" ffmpeg %*\r\n', encoding="utf-8"
        )
    else:
        ffprobe_wrapper = tmp_path / "custom_ffprobe.sh"
        ffmpeg_wrapper = tmp_path / "custom_ffmpeg.sh"
        ffprobe_wrapper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{helper_py}" probe "$@"\n',
            encoding="utf-8",
        )
        ffmpeg_wrapper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{helper_py}" ffmpeg "$@"\n',
            encoding="utf-8",
        )
        ffprobe_wrapper.chmod(0o755)
        ffmpeg_wrapper.chmod(0o755)

    video_file = tmp_path / "real_proc.mp4"
    video_file.write_bytes(SAMPLE_VIDEO_BYTES)
    storage = LocalVideoStorage(tmp_path / "media")

    svc = FFmpegMediaService(
        ffmpeg_path=str(ffmpeg_wrapper),
        ffprobe_path=str(ffprobe_wrapper),
        temp_dir=tmp_path,
    )
    manifest = svc.process_and_store(
        video_id="vid_subproc",
        original_video_key="videos/vid_subproc/original.mp4",
        video_path=video_file,
        storage=storage,
    )
    assert manifest.audio is not None
    assert [f.timestamp_seconds for f in manifest.frames] == [0.0, 2.0]
    assert storage.exists(manifest_key("vid_subproc"))


# ------------------------ storage failure rollback & original preservation ------------


def test_storage_upload_failure_cleans_partial_artifacts_and_preserves_original_video(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.0, 4.0))
    storage = LocalVideoStorage(tmp_path / "media")
    original_key = "videos/vid_rollback/original.mp4"
    orig_source = tmp_path / "orig.mp4"
    orig_source.write_bytes(SAMPLE_VIDEO_BYTES)
    storage.put_file(original_key, orig_source, content_type="video/mp4")

    real_put = storage.put_file
    put_calls = {"n": 0}

    def _fail_on_third_put(
        storage_key: str, source: Path, *, content_type: str | None = None
    ) -> None:
        put_calls["n"] += 1
        # Call 1 = audio.flac, Call 2 = frame 0, Call 3 = frame 1 -> fail!
        if put_calls["n"] == 3:
            raise StorageUnavailableError()
        real_put(storage_key, source, content_type=content_type)

    monkeypatch.setattr(storage, "put_file", _fail_on_third_put)

    scratch = tmp_path / "scratch_rb"
    scratch.mkdir()
    svc = FFmpegMediaService(temp_dir=scratch)

    with pytest.raises(StorageUnavailableError):
        svc.process_and_store(
            video_id="vid_rollback",
            original_video_key=original_key,
            video_path=orig_source,
            storage=storage,
        )

    # Original video MUST still exist untouched
    assert storage.exists(original_key)
    # Partially uploaded derived audio & frame 0 were rolled back
    assert not storage.exists(audio_key("vid_rollback"))
    assert not storage.exists(frame_key("vid_rollback", "frame_000000000"))
    assert not storage.exists(manifest_key("vid_rollback"))
    assert list(scratch.iterdir()) == []


# ----------------------- worker lifecycle: local storage & Moto S3 --------------------


def test_worker_media_pipeline_lifecycle_with_local_storage(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.5, 5.0))
    settings = make_settings(STORAGE_BACKEND="local", PIPELINE_MODE="media")
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    up = client.post(
        "/api/v1/videos",
        files={"file": ("dal_tadka.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    )
    assert up.status_code == 201
    video_id = up.json()["video_id"]

    proc = client.post(f"/api/v1/videos/{video_id}/process")
    assert proc.status_code == 202
    job_id = proc.json()["job_id"]

    runner = build_worker_runner(settings)
    outcome = runner.run_once()
    assert outcome is not None
    assert outcome.outcome == "completed"
    assert outcome.recipe_id is None
    assert outcome.manifest is not None

    job_status = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job_status == {
        "job_id": job_id,
        "status": "completed",
        "stage": "completed",
        "progress": 100,
        "recipe_id": None,
        "error": None,
    }

    stored_video = container.video_repo.get_by_id(video_id)
    assert stored_video is not None
    assert container.storage.exists(stored_video.storage_key)
    assert container.storage.exists(audio_key(video_id))
    assert container.storage.exists(frame_key(video_id, "frame_000002500"))
    persisted_manifest = load_media_manifest(container.storage, video_id)
    assert persisted_manifest is not None
    assert [f.timestamp_seconds for f in persisted_manifest.frames] == [0.0, 2.5, 5.0]


def test_worker_media_extraction_with_s3_moto_and_dynamic_presigned_frame_urls(
    make_settings: Callable[..., Settings],
    moto_s3_bucket: object,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.5, 3.25, 6.75))
    work_tmp = tmp_path / "s3_worker_tmp"
    work_tmp.mkdir()

    # Run PIPELINE_MODE=mock with MEDIA_EXTRACTION_ENABLED=True on Moto S3:
    # exercises real S3 download -> FFmpeg extraction -> S3 upload of audio/frames/manifest
    # -> recipe persistence -> presigned URLs for both video_url AND extracted frame image_urls!
    settings = make_settings(
        STORAGE_BACKEND="s3",
        S3_BUCKET=BUCKET,
        AWS_REGION=REGION,
        PIPELINE_MODE="mock",
        MEDIA_EXTRACTION_ENABLED=True,
        WORKER_TEMP_DIR=work_tmp.as_posix(),
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container
    assert isinstance(container.storage, S3VideoStorage)

    up = client.post(
        "/api/v1/videos",
        files={"file": ("paneer_bhurji.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    )
    assert up.status_code == 201
    video_id = up.json()["video_id"]
    job_id = client.post(f"/api/v1/videos/{video_id}/process").json()["job_id"]

    runner = build_worker_runner(settings)
    result = runner.run_once()
    assert result is not None
    assert result.outcome == "completed"
    assert result.recipe_id is not None
    assert list(work_tmp.iterdir()) == []

    # Verify S3 objects exist in Moto bucket
    resp = moto_s3_bucket.list_objects_v2(Bucket=BUCKET)  # type: ignore[attr-defined]
    s3_keys = {obj["Key"] for obj in resp.get("Contents", [])}
    assert f"videos/{video_id}/original/paneer_bhurji.mp4" in s3_keys
    assert f"videos/{video_id}/audio/audio.flac" in s3_keys
    assert f"videos/{video_id}/frames/frame_000000500.jpg" in s3_keys
    assert f"videos/{video_id}/frames/frame_000003250.jpg" in s3_keys
    assert f"videos/{video_id}/frames/frame_000006750.jpg" in s3_keys
    assert f"videos/{video_id}/manifest.json" in s3_keys

    # Recipe endpoint generates live presigned URLs for video AND every extracted frame!
    recipe_res = client.get(f"/api/v1/recipes/{result.recipe_id}")
    assert recipe_res.status_code == 200
    recipe_body = recipe_res.json()
    assert recipe_body["video_url"] is not None
    assert "X-Amz-Signature" in parse_qs(urlparse(recipe_body["video_url"]).query)

    frame_urls = [
        step["evidence_frames"][0]["image_url"] for step in recipe_body["steps"]
    ]
    assert all(url is not None and "X-Amz-Signature" in url for url in frame_urls)
    assert requests.get(frame_urls[0], timeout=10).status_code == 200


def test_worker_classifies_media_and_storage_errors_into_retry_vs_permanent(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Timeout during FFmpeg is retryable up to WORKER_MAX_ATTEMPTS
    _install_mock_ffmpeg(monkeypatch, timeout_stage="frame_extraction")
    settings = make_settings(
        PIPELINE_MODE="media",
        WORKER_MAX_ATTEMPTS=2,
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    v1 = client.post(
        "/api/v1/videos",
        files={"file": ("timeout_vid.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    j1 = client.post(f"/api/v1/videos/{v1}/process").json()["job_id"]

    runner = build_worker_runner(settings)
    first = runner.run_once()
    assert first is not None and first.outcome == "requeued"
    second = runner.run_once()
    assert second is not None and second.outcome == "failed"
    job1 = container.job_repo.get_by_id(j1)
    assert job1 is not None
    assert job1.status == JobStatus.FAILED
    assert job1.attempt_count == 2
    assert job1.error_code == "MEDIA_PROCESSING_TIMEOUT"

    # 2. StorageConfigurationError on upload fails permanently on attempt 1
    _install_mock_ffmpeg(monkeypatch)
    v2 = client.post(
        "/api/v1/videos",
        files={"file": ("perm_storage.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    j2 = client.post(f"/api/v1/videos/{v2}/process").json()["job_id"]

    runner2 = build_worker_runner(settings)

    def _perm_put_fail(*_a: object, **_k: object) -> None:
        raise StorageConfigurationError()

    monkeypatch.setattr(runner2._pipeline._storage, "put_file", _perm_put_fail)
    assert runner2.run_until_idle() == 1
    job2 = container.job_repo.get_by_id(j2)
    assert job2 is not None
    assert job2.status == JobStatus.FAILED
    assert job2.attempt_count == 1
    assert job2.error_code == "STORAGE_CONFIGURATION_ERROR"


# -------------------------- real FFmpeg binary integration test -----------------------


@pytest.mark.skipif(
    not HAS_REAL_FFMPEG,
    reason="Real FFmpeg/ffprobe binaries are not installed on this Windows host.",
)
def test_real_ffmpeg_binary_end_to_end_synthetic_mp4_extraction(
    tmp_path: Path,
) -> None:
    """Generate a real 3-second MP4 with lavfi testsrc+sine and run full FFmpeg extraction."""
    ffmpeg_bin = shutil.which("ffmpeg")
    assert ffmpeg_bin is not None
    synthetic_mp4 = tmp_path / "synthetic.mp4"

    gen = subprocess.run(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=3:size=320x240:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(synthetic_mp4),
        ],
        shell=False,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert gen.returncode == 0, gen.stderr

    storage = LocalVideoStorage(tmp_path / "media")
    service = FFmpegMediaService(
        frame_sample_interval_seconds=1.0,
        temp_dir=tmp_path,
    )
    manifest = service.process_and_store(
        video_id="vid_real_ffmpeg",
        original_video_key="videos/vid_real_ffmpeg/original.mp4",
        video_path=synthetic_mp4,
        storage=storage,
    )
    assert manifest.source_metadata.width == 320
    assert manifest.source_metadata.height == 240
    assert manifest.source_metadata.has_audio is True
    assert manifest.audio is not None
    assert storage.exists(manifest.audio.storage_key)
    assert [f.timestamp_seconds for f in manifest.frames] == [0.0, 1.0, 2.0]
    for frame in manifest.frames:
        assert storage.exists(frame.storage_key)
    assert storage.exists(manifest_key("vid_real_ffmpeg"))
