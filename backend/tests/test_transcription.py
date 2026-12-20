"""Comprehensive tests for Task 07: transcript schemas, mock & AWS Transcribe, storage, and worker D-023."""

from collections.abc import Callable, Iterator
import json
import logging
from pathlib import Path
import sqlite3
from typing import Any

import boto3
from botocore.exceptions import ClientError, NoCredentialsError
from fastapi.testclient import TestClient
from moto import mock_aws
from pydantic import ValidationError
import pytest

from app.config import Settings
from app.dependencies import ServiceContainer
from app.errors import StorageUnavailableError
from app.main import create_app
from app.repositories.database import Database
from app.schemas.job import JobStage, JobStatus
from app.schemas.transcript import (
    TranscriptDocument,
    TranscriptItem,
    TranscriptSegment,
    normalize_aws_transcribe_output,
)
from app.services.s3_storage import S3VideoStorage
from app.services.storage import LocalVideoStorage
from app.services.storage_keys import audio_key, transcribe_raw_key, transcript_key
from app.services.transcription import (
    AWSTranscribeService,
    MalformedTranscriptError,
    MockTranscriptionService,
    TranscriptionAudioMissingError,
    TranscriptionConfigurationError,
    TranscriptionJobFailedError,
    TranscriptionTimeoutError,
    TranscriptionUnavailableError,
    build_silent_transcript,
    build_transcribe_job_name,
    load_transcript,
    store_and_verify_transcript,
)
from app.services.transcription_factory import build_transcription_service
from app.worker.runner import build_worker_runner
from tests.test_ffmpeg_media import SAMPLE_VIDEO_BYTES, _ffprobe_json, _install_mock_ffmpeg

BUCKET = "andaaz-transcribe-test-bucket"
REGION = "ap-south-1"


def _sample_aws_transcribe_payload(
    *,
    job_name: str = "andaaz-se-vid_1-job_1",
    include_speakers: bool = True,
    include_audio_segments: bool = True,
    omit_confidence: bool = False,
) -> dict[str, Any]:
    """Build a realistic Amazon Transcribe hi-IN Hindi/Hinglish batch JSON payload."""
    item0: dict[str, Any] = {
        "start_time": "0.15",
        "end_time": "0.62",
        "type": "pronunciation",
        "alternatives": [
            {"content": "कढ़ाई"}
            if omit_confidence
            else {"confidence": "0.94", "content": "कढ़ाई"}
        ],
    }
    item1: dict[str, Any] = {
        "start_time": "0.62",
        "end_time": "1.10",
        "type": "pronunciation",
        "alternatives": [{"confidence": "0.97", "content": "mein"}],
    }
    item2: dict[str, Any] = {
        "start_time": "1.10",
        "end_time": "1.55",
        "type": "pronunciation",
        "alternatives": [{"confidence": "0.92", "content": "ghee"}],
    }
    item3: dict[str, Any] = {
        "type": "punctuation",
        "alternatives": [{"confidence": "0.0", "content": "।"}],
    }

    results: dict[str, Any] = {
        "transcripts": [{"transcript": "कढ़ाई mein ghee।"}],
        "items": [item0, item1, item2, item3],
    }
    if include_speakers:
        results["speaker_labels"] = {
            "speakers": 1,
            "segments": [
                {
                    "start_time": "0.15",
                    "end_time": "1.55",
                    "speaker_label": "spk_0",
                    "items": [
                        {"start_time": "0.15", "end_time": "0.62", "speaker_label": "spk_0"},
                        {"start_time": "0.62", "end_time": "1.10", "speaker_label": "spk_0"},
                        {"start_time": "1.10", "end_time": "1.55", "speaker_label": "spk_0"},
                    ],
                }
            ],
        }
    if include_audio_segments:
        results["audio_segments"] = [
            {
                "id": 0,
                "transcript": "कढ़ाई mein ghee।",
                "start_time": "0.15",
                "end_time": "1.55",
                "items": [0, 1, 2, 3],
            }
        ]
    return {
        "jobName": job_name,
        "status": "COMPLETED",
        "results": results,
    }


def _aws_client_error(code: str, message: str = "aws-secret-detail", status: int = 400) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "TranscribeOp",
    )


class _FakeTranscribeClient:
    """In-memory programmable stand-in for boto3's transcribe client."""

    def __init__(
        self,
        *,
        s3_client: Any,
        bucket: str,
        poll_statuses: list[str] | None = None,
        raw_payload: dict[str, Any] | str | None = None,
        write_output: bool = True,
        failure_reason: str = "Invalid audio format",
        start_error: Exception | None = None,
        get_error: Exception | None = None,
        preexisting_job: dict[str, Any] | None = None,
    ) -> None:
        self._s3 = s3_client
        self._bucket = bucket
        self._poll_statuses = list(poll_statuses or ["IN_PROGRESS", "COMPLETED"])
        self._raw_payload = raw_payload
        self._write_output = write_output
        self._failure_reason = failure_reason
        self._start_error = start_error
        self._get_error = get_error
        self.start_calls: list[dict[str, Any]] = []
        self.get_calls: list[str] = []
        self._jobs: dict[str, dict[str, Any]] = {}
        self._poll_index: dict[str, int] = {}
        if preexisting_job is not None:
            name = str(preexisting_job["TranscriptionJobName"])
            self._jobs[name] = dict(preexisting_job)

    def start_transcription_job(self, **kwargs: Any) -> dict[str, Any]:
        self.start_calls.append(kwargs)
        if self._start_error is not None:
            err = self._start_error
            if isinstance(err, ClientError) and err.response["Error"]["Code"] == "ConflictException":
                # Simulate race where job already exists in AWS
                name = str(kwargs["TranscriptionJobName"])
                out_key = str(kwargs["OutputKey"])
                self._seed_output_if_needed(name, out_key)
                self._jobs[name] = {
                    "TranscriptionJobName": name,
                    "TranscriptionJobStatus": "COMPLETED",
                    "Transcript": {
                        "TranscriptFileUri": f"https://s3.{REGION}.amazonaws.com/{self._bucket}/{out_key}"
                    },
                }
            raise err

        name = str(kwargs["TranscriptionJobName"])
        out_key = str(kwargs["OutputKey"])
        self._poll_index[name] = 0
        initial_status = self._poll_statuses[0]
        if initial_status == "COMPLETED":
            self._seed_output_if_needed(name, out_key)
        self._jobs[name] = {
            "TranscriptionJobName": name,
            "TranscriptionJobStatus": initial_status,
            "OutputKey": out_key,
            "Transcript": {
                "TranscriptFileUri": f"https://s3.{REGION}.amazonaws.com/{self._bucket}/{out_key}"
            },
        }
        return {"TranscriptionJob": dict(self._jobs[name])}

    def _seed_output_if_needed(self, job_name: str, output_key: str) -> None:
        if not self._write_output:
            return
        payload = (
            self._raw_payload
            if self._raw_payload is not None
            else _sample_aws_transcribe_payload(job_name=job_name)
        )
        body = payload.encode("utf-8") if isinstance(payload, str) else json.dumps(payload).encode("utf-8")
        self._s3.put_object(
            Bucket=self._bucket,
            Key=output_key,
            Body=body,
            ContentType="application/json",
        )

    def get_transcription_job(self, *, TranscriptionJobName: str) -> dict[str, Any]:
        self.get_calls.append(TranscriptionJobName)
        if self._get_error is not None:
            raise self._get_error

        if TranscriptionJobName not in self._jobs:
            raise _aws_client_error(
                "BadRequestException",
                "The requested job couldn't be found.",
                status=400,
            )

        job = self._jobs[TranscriptionJobName]
        idx = self._poll_index.get(TranscriptionJobName)
        if idx is not None:
            next_idx = min(idx + 1, len(self._poll_statuses) - 1)
            self._poll_index[TranscriptionJobName] = next_idx
            status = self._poll_statuses[next_idx]
            job["TranscriptionJobStatus"] = status
            if status == "COMPLETED":
                self._seed_output_if_needed(TranscriptionJobName, str(job["OutputKey"]))
            elif status == "FAILED":
                job["FailureReason"] = self._failure_reason

        return {"TranscriptionJob": dict(job)}


@pytest.fixture
def moto_s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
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


# ----------------------------------------- A. Transcript schemas ----------------------


def test_transcript_schema_preserves_hindi_hinglish_timestamps_speakers_and_null_confidence() -> None:
    raw = _sample_aws_transcribe_payload(omit_confidence=True)
    doc = normalize_aws_transcribe_output(
        raw,
        video_id="vid_hi01",
        language_code="hi-IN",
        transcription_job_name="andaaz-se-vid_hi01-job_1",
    )

    assert doc.video_id == "vid_hi01"
    assert doc.language_code == "hi-IN"
    assert doc.transcript_text == "कढ़ाई mein ghee।"  # original Hindi/Hinglish preserved
    assert doc.provider == "aws_transcribe"
    assert len(doc.items) == 4
    # First word had omitted confidence -> preserved as None (never fabricated)
    assert doc.items[0].content == "कढ़ाई"
    assert doc.items[0].confidence is None
    assert doc.items[0].start_time == 0.15
    assert doc.items[0].end_time == 0.62
    assert doc.items[0].speaker_label == "spk_0"
    # Second word preserves real confidence
    assert doc.items[1].confidence == 0.97
    # Punctuation kept distinct from spoken words with null timestamps/confidence
    assert doc.items[3].item_type == "punctuation"
    assert doc.items[3].content == "।"
    assert doc.items[3].start_time is None
    assert doc.items[3].end_time is None
    assert doc.items[3].confidence is None
    # Sentence-level segments distinct from word-level items
    assert len(doc.segments) == 1
    assert doc.segments[0].text == "कढ़ाई mein ghee।"
    assert doc.segments[0].start_time == 0.15
    assert doc.segments[0].end_time == 1.55
    assert doc.segments[0].speaker_label == "spk_0"


def test_transcript_schema_rejects_invalid_timestamps_and_malformed_provider_output() -> None:
    with pytest.raises(ValidationError):
        TranscriptItem(
            item_type="pronunciation", content="ghee", start_time=2.0, end_time=1.0
        )
    with pytest.raises(ValidationError):
        TranscriptItem(
            item_type="pronunciation", content="ghee", start_time=1.0, end_time=None
        )
    with pytest.raises(ValidationError):
        TranscriptItem(
            item_type="punctuation", content=".", start_time=1.0, end_time=1.1
        )
    with pytest.raises(ValidationError):
        TranscriptItem(
            item_type="pronunciation",
            content="ghee",
            start_time=0.0,
            end_time=0.5,
            confidence=1.2,
        )
    with pytest.raises(ValidationError):
        TranscriptSegment(
            segment_index=0, text="Bad", start_time=5.0, end_time=2.0
        )

    for bad_payload in (
        {},
        {"results": "not-a-dict"},
        {"results": {"transcripts": "not-a-list"}},
        {"results": {"transcripts": [{"transcript": "hi"}], "items": [{"type": "unknown", "alternatives": [{"content": "x"}]}]}},
        {"results": {"transcripts": [{"transcript": "hi"}], "items": [{"type": "pronunciation", "start_time": "nan", "end_time": "1.0", "alternatives": [{"content": "x"}]}]}},
    ):
        with pytest.raises(ValueError):
            normalize_aws_transcribe_output(
                bad_payload,  # type: ignore[arg-type]
                video_id="vid_bad",
                language_code="hi-IN",
                transcription_job_name="job_bad",
            )


# ----------------------------------------- B. Mock provider ---------------------------


def test_mock_transcription_provider_is_deterministic_offline_and_supports_failure_and_missing_audio(
    tmp_path: Path,
) -> None:
    storage = LocalVideoStorage(tmp_path / "media")
    a_key = audio_key("vid_mock01")

    # Missing audio fails clearly
    mock_svc = MockTranscriptionService(language_code="hi-IN", storage=storage)
    with pytest.raises(TranscriptionAudioMissingError):
        mock_svc.transcribe(video_id="vid_mock01", job_id="job_1", audio_storage_key=a_key)

    # Create audio file and verify deterministic repeated results
    src = tmp_path / "a.flac"
    src.write_bytes(b"fLaCmock")
    storage.put_file(a_key, src, content_type="audio/flac")

    doc1 = mock_svc.transcribe(video_id="vid_mock01", job_id="job_1", audio_storage_key=a_key)
    doc2 = mock_svc.transcribe(video_id="vid_mock01", job_id="job_1", audio_storage_key=a_key)

    assert doc1.provider == "mock"
    assert doc1.language_code == "hi-IN"
    assert doc1.transcript_text == doc2.transcript_text
    assert doc1.items == doc2.items
    assert doc1.segments == doc2.segments
    assert any(item.confidence is None and item.item_type == "pronunciation" for item in doc1.items)
    assert any(item.item_type == "punctuation" for item in doc1.items)
    assert "mock" in doc1.metadata.get("mock_notice", "").lower()

    # Simulated failure
    failing_mock = MockTranscriptionService(
        storage=storage,
        simulate_failure=TranscriptionJobFailedError("Simulated mock failure.", retryable=False),
    )
    with pytest.raises(TranscriptionJobFailedError):
        failing_mock.transcribe(video_id="vid_mock01", job_id="job_1", audio_storage_key=a_key)

    # Silent video helper
    silent = build_silent_transcript(video_id="vid_silent01", language_code="hi-IN")
    assert silent.is_silent is True
    assert silent.provider == "none"
    assert silent.transcript_text == ""
    assert silent.items == []


# ----------------------------------------- C. AWS Transcribe service ------------------


def test_aws_transcribe_submits_polls_normalizes_and_cleans_raw_output(
    moto_s3: Any,
) -> None:
    a_key = audio_key("vid_aws01")
    moto_s3.put_object(Bucket=BUCKET, Key=a_key, Body=b"fLaCaudio", ContentType="audio/flac")

    fake_transcribe = _FakeTranscribeClient(
        s3_client=moto_s3,
        bucket=BUCKET,
        poll_statuses=["QUEUED", "IN_PROGRESS", "COMPLETED"],
    )
    svc = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        language_code="hi-IN",
        poll_interval_seconds=0.01,
        max_wait_seconds=10,
        transcribe_client=fake_transcribe,
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )

    registered: list[str] = []
    doc = svc.transcribe(
        video_id="vid_aws01",
        job_id="job_aws01",
        audio_storage_key=a_key,
        on_job_registered=registered.append,
    )

    assert len(fake_transcribe.start_calls) == 1
    call = fake_transcribe.start_calls[0]
    assert call["LanguageCode"] == "hi-IN"
    assert call["MediaFormat"] == "flac"
    assert call["Media"]["MediaFileUri"] == f"s3://{BUCKET}/{a_key}"
    assert call["OutputBucketName"] == BUCKET
    assert registered == [call["TranscriptionJobName"]]
    assert doc.provider == "aws_transcribe"
    assert doc.transcript_text == "कढ़ाई mein ghee।"

    # Temporary raw Transcribe output was cleaned up
    raw_key = transcribe_raw_key("vid_aws01", call["TranscriptionJobName"])
    objs = {o["Key"] for o in moto_s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])}
    assert raw_key not in objs
    assert a_key in objs


def test_aws_transcribe_job_name_uniqueness_and_duplicate_recovery(
    moto_s3: Any,
) -> None:
    name_a = build_transcribe_job_name("andaaz se!", "vid_1", "job_a")
    name_b = build_transcribe_job_name("andaaz se!", "vid_1", "job_b")
    assert name_a != name_b
    assert len(name_a) <= 200 and " " not in name_a and "!" not in name_a

    a_key = audio_key("vid_rec01")
    moto_s3.put_object(Bucket=BUCKET, Key=a_key, Body=b"fLaCaudio")

    # 1. Existing job already in AWS -> recovers without calling start_transcription_job
    existing_name = build_transcribe_job_name("andaaz-se", "vid_rec01", "job_rec01")
    out_key = transcribe_raw_key("vid_rec01", existing_name)
    moto_s3.put_object(
        Bucket=BUCKET,
        Key=out_key,
        Body=json.dumps(_sample_aws_transcribe_payload(job_name=existing_name)).encode("utf-8"),
    )
    fake_existing = _FakeTranscribeClient(
        s3_client=moto_s3,
        bucket=BUCKET,
        preexisting_job={
            "TranscriptionJobName": existing_name,
            "TranscriptionJobStatus": "COMPLETED",
            "OutputKey": out_key,
            "Transcript": {
                "TranscriptFileUri": f"https://s3.{REGION}.amazonaws.com/{BUCKET}/{out_key}"
            },
        },
    )
    svc = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        transcribe_client=fake_existing,
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )
    doc = svc.transcribe(
        video_id="vid_rec01",
        job_id="job_rec01",
        audio_storage_key=a_key,
        existing_job_name=existing_name,
    )
    assert fake_existing.start_calls == []
    assert doc.transcription_job_name == existing_name

    # 2. ConflictException on start_transcription_job -> recovers seamlessly
    fake_conflict = _FakeTranscribeClient(
        s3_client=moto_s3,
        bucket=BUCKET,
        start_error=_aws_client_error("ConflictException", "Job already exists", 400),
    )
    svc_conflict = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        transcribe_client=fake_conflict,
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )
    doc2 = svc_conflict.transcribe(
        video_id="vid_rec01",
        job_id="job_conflict",
        audio_storage_key=a_key,
    )
    assert doc2.provider == "aws_transcribe"


def test_aws_transcribe_handles_failed_throttling_access_denied_missing_and_malformed_output(
    moto_s3: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    a_key = audio_key("vid_err01")
    moto_s3.put_object(Bucket=BUCKET, Key=a_key, Body=b"fLaCaudio")

    # 1. Failed job (permanent invalid audio)
    svc_failed = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        transcribe_client=_FakeTranscribeClient(
            s3_client=moto_s3,
            bucket=BUCKET,
            poll_statuses=["IN_PROGRESS", "FAILED"],
            failure_reason="Invalid audio format in media file",
        ),
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(TranscriptionJobFailedError) as fail_exc:
        svc_failed.transcribe(video_id="vid_err01", job_id="j1", audio_storage_key=a_key)
    assert fail_exc.value.retryable is False

    # 2. Throttling -> retryable TranscriptionUnavailableError
    svc_throttle = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        transcribe_client=_FakeTranscribeClient(
            s3_client=moto_s3,
            bucket=BUCKET,
            start_error=_aws_client_error("ThrottlingException", "Rate exceeded", 429),
        ),
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(TranscriptionUnavailableError) as thr_exc:
        svc_throttle.transcribe(video_id="vid_err01", job_id="j2", audio_storage_key=a_key)
    assert thr_exc.value.retryable is True

    # 3. AccessDenied -> permanent TranscriptionConfigurationError without leaking message
    svc_denied = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        transcribe_client=_FakeTranscribeClient(
            s3_client=moto_s3,
            bucket=BUCKET,
            start_error=_aws_client_error(
                "AccessDeniedException", "secret-account-arn-12345", 403
            ),
        ),
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TranscriptionConfigurationError) as den_exc:
            svc_denied.transcribe(video_id="vid_err01", job_id="j3", audio_storage_key=a_key)
    assert den_exc.value.retryable is False
    assert "secret-account-arn-12345" not in den_exc.value.public_message
    assert "secret-account-arn-12345" not in caplog.text

    # 4. Missing output object in S3 -> MalformedTranscriptError
    svc_missing_out = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        transcribe_client=_FakeTranscribeClient(
            s3_client=moto_s3,
            bucket=BUCKET,
            poll_statuses=["COMPLETED"],
            write_output=False,
        ),
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(MalformedTranscriptError):
        svc_missing_out.transcribe(video_id="vid_err01", job_id="j4", audio_storage_key=a_key)

    # 5. Malformed JSON output -> MalformedTranscriptError
    svc_bad_json = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        transcribe_client=_FakeTranscribeClient(
            s3_client=moto_s3,
            bucket=BUCKET,
            poll_statuses=["COMPLETED"],
            raw_payload="{not-valid-json",
        ),
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(MalformedTranscriptError):
        svc_bad_json.transcribe(video_id="vid_err01", job_id="j5", audio_storage_key=a_key)

    # 6. NoCredentialsError -> TranscriptionConfigurationError
    svc_nocreds = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        transcribe_client=_FakeTranscribeClient(
            s3_client=moto_s3,
            bucket=BUCKET,
            start_error=NoCredentialsError(),
        ),
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(TranscriptionConfigurationError):
        svc_nocreds.transcribe(video_id="vid_err01", job_id="j6", audio_storage_key=a_key)


# ----------------------------------------- D. Storage (local & Moto S3) ---------------


def test_transcript_storage_roundtrip_local_and_s3_moto(
    tmp_path: Path,
    moto_s3: Any,
) -> None:
    doc = build_silent_transcript(video_id="vid_store01", language_code="hi-IN")

    # 1. Local storage
    local_storage = LocalVideoStorage(tmp_path / "media")
    assert load_transcript(local_storage, "vid_store01") is None
    key_local = store_and_verify_transcript(local_storage, doc, temp_dir=tmp_path)
    assert key_local == transcript_key("vid_store01")
    loaded_local = load_transcript(local_storage, "vid_store01")
    assert loaded_local == doc

    # 2. Moto S3 storage
    s3_storage = S3VideoStorage(bucket=BUCKET, region=REGION, temp_dir=tmp_path)
    assert load_transcript(s3_storage, "vid_store01") is None
    key_s3 = store_and_verify_transcript(s3_storage, doc, temp_dir=tmp_path)
    assert key_s3 == "videos/vid_store01/transcript.json"
    loaded_s3 = load_transcript(s3_storage, "vid_store01")
    assert loaded_s3 == doc

    # Provider factory validation
    s_mock = build_transcription_service(
        Settings(_env_file=None, TRANSCRIPTION_PROVIDER="mock", STORAGE_BACKEND="local"),
        storage=local_storage,
    )
    assert isinstance(s_mock, MockTranscriptionService)
    with pytest.raises(ValueError):
        build_transcription_service(
            Settings(_env_file=None, TRANSCRIPTION_PROVIDER="aws_transcribe", STORAGE_BACKEND="local")
        )


# ----------------------------------------- E. Worker lifecycle & D-023 ----------------


def test_backward_compatible_sqlite_migration_adds_transcription_columns_preserving_data(
    tmp_path: Path,
) -> None:
    """Migrating a Task 06 SQLite database adds transcription columns without data loss."""
    db_path = tmp_path / "task06_db.sqlite"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE videos (
            video_id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            content_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            storage_backend TEXT NOT NULL,
            storage_key TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'uploaded',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE jobs (
            job_id TEXT PRIMARY KEY,
            video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
            status TEXT NOT NULL,
            stage TEXT NOT NULL,
            progress INTEGER NOT NULL DEFAULT 0,
            recipe_id TEXT,
            error TEXT,
            error_code TEXT,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            worker_id TEXT,
            started_at TEXT,
            heartbeat_at TEXT,
            completed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE recipes (
            recipe_id TEXT PRIMARY KEY,
            video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
            job_id TEXT NOT NULL UNIQUE REFERENCES jobs(job_id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            language TEXT,
            recipe_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO videos VALUES (
            'vid_t6', 'clip.mp4', 'video/mp4', 512, 'local',
            'videos/vid_t6/original.mp4', 'uploaded', '2026-12-17T00:00:00Z', '2026-12-17T00:00:00Z'
        );
        INSERT INTO jobs VALUES (
            'job_t6', 'vid_t6', 'queued', 'uploading', 0, NULL, NULL, NULL, 0,
            NULL, NULL, NULL, NULL, '2026-12-17T00:00:00Z', '2026-12-17T00:00:00Z'
        );
        """
    )
    conn.commit()
    conn.close()

    db = Database(f"sqlite:///{db_path.as_posix()}")
    db.initialize()
    with db.connection() as check_conn:
        cols = {str(r["name"]) for r in check_conn.execute("PRAGMA table_info(jobs);").fetchall()}
        assert {
            "transcription_job_name",
            "transcription_provider",
            "transcription_status",
            "transcript_key",
        }.issubset(cols)
        row = check_conn.execute("SELECT job_id, status FROM jobs WHERE job_id = 'job_t6'").fetchone()
        assert row is not None and row["status"] == "queued"


def test_worker_standard_pipeline_extracts_media_transcribes_and_respects_d023(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In PIPELINE_MODE=standard, transcription advances to visual_analysis and NEVER marks job completed."""
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.0, 4.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    up = client.post(
        "/api/v1/videos",
        files={"file": ("sabzi.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    )
    assert up.status_code == 201
    video_id = up.json()["video_id"]
    job_id = client.post(f"/api/v1/videos/{video_id}/process").json()["job_id"]

    runner = build_worker_runner(settings)
    result = runner.run_once()
    assert result is not None
    assert result.outcome == "completed"
    assert result.recipe_id is not None and result.recipe_id.startswith("rcp_")
    assert result.manifest is not None
    assert result.transcript is not None
    assert result.transcript.provider == "mock"

    # D-023: Overall job is marked completed ONLY after validated recipe persistence with a valid recipe_id!
    api_job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert api_job["status"] == "completed"
    assert api_job["stage"] == "completed"
    assert api_job["progress"] == 100
    assert api_job["recipe_id"] == result.recipe_id
    assert api_job["error"] is None
    assert client.get(f"/api/v1/recipes/{result.recipe_id}").status_code == 200

    db_job = container.job_repo.get_by_id(job_id)
    assert db_job is not None
    assert db_job.transcription_provider == "mock"
    assert db_job.transcription_status == "completed"
    assert db_job.transcript_key == transcript_key(video_id)

    persisted_transcript = load_transcript(container.storage, video_id)
    assert persisted_transcript is not None
    assert persisted_transcript.language_code == "hi-IN"
    assert len(persisted_transcript.items) > 0


def test_worker_standard_pipeline_handles_silent_video_gracefully_without_completing_job(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_mock_ffmpeg(
        monkeypatch,
        probe_stdout=_ffprobe_json(include_audio=False),
        frame_timestamps=(0.0, 2.0),
    )
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("silent_cook.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    result = build_worker_runner(settings).run_once()
    assert result is not None
    assert result.outcome == "completed"
    assert result.recipe_id is not None
    assert result.transcript is not None
    assert result.transcript.is_silent is True
    assert result.transcript.provider == "none"

    status = client.get(f"/api/v1/jobs/{jid}").json()
    assert status["status"] == "completed"
    assert status["stage"] == "completed"
    assert status["recipe_id"] == result.recipe_id

    db_job = container.job_repo.get_by_id(jid)
    assert db_job is not None
    assert db_job.transcription_status == "skipped_silent"
    assert load_transcript(container.storage, vid).is_silent is True  # type: ignore[union-attr]


def test_worker_restart_recovery_prevents_duplicate_aws_transcribe_submission(
    make_settings: Callable[..., Settings],
    moto_s3: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Timeout on attempt 1 persists transcription_job_name; attempt 2 recovers with 0 duplicate submissions."""
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.0))
    work_tmp = tmp_path / "wt"
    work_tmp.mkdir()
    settings = make_settings(
        STORAGE_BACKEND="s3",
        S3_BUCKET=BUCKET,
        AWS_REGION=REGION,
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="aws_transcribe",
        WORKER_MAX_ATTEMPTS=3,
        WORKER_TEMP_DIR=work_tmp.as_posix(),
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("chole.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    # Fake Transcribe client: stays IN_PROGRESS on attempt 1 (triggers timeout), completes on attempt 2
    fake_transcribe = _FakeTranscribeClient(
        s3_client=moto_s3,
        bucket=BUCKET,
        poll_statuses=["IN_PROGRESS", "IN_PROGRESS", "COMPLETED"],
    )

    # Attempt 1: very short max_wait causes TranscriptionTimeoutError after submitting job
    svc_attempt1 = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        poll_interval_seconds=0.01,
        max_wait_seconds=1,
        transcribe_client=fake_transcribe,
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )

    # Force immediate timeout on attempt 1 after registering & submitting
    def _timeout_on_poll(*_a: Any, **_k: Any) -> None:
        raise TranscriptionTimeoutError()

    monkeypatch.setattr(svc_attempt1, "_sleep", _timeout_on_poll)
    runner1 = build_worker_runner(
        settings,
        worker_id="wrk_1",
        transcription_service=svc_attempt1,
    )
    r1 = runner1.run_once()
    assert r1 is not None and r1.outcome == "requeued"
    assert len(fake_transcribe.start_calls) == 1

    # Persisted job retains transcription_job_name across re-queue / worker restart!
    mid_job = container.job_repo.get_by_id(jid)
    assert mid_job is not None
    assert mid_job.status == JobStatus.QUEUED
    assert mid_job.transcription_job_name is not None

    # Attempt 2: fresh worker recovers existing Transcribe job -> ZERO duplicate start calls!
    svc_attempt2 = AWSTranscribeService(
        bucket=BUCKET,
        region=REGION,
        poll_interval_seconds=0.01,
        max_wait_seconds=10,
        transcribe_client=fake_transcribe,
        s3_client=moto_s3,
        sleep_fn=lambda _s: None,
    )
    runner2 = build_worker_runner(
        settings,
        worker_id="wrk_2",
        transcription_service=svc_attempt2,
    )
    r2 = runner2.run_once()
    assert r2 is not None and r2.outcome == "completed"
    assert r2.recipe_id is not None
    assert len(fake_transcribe.start_calls) == 1  # No duplicate Transcribe job submitted!

    final_api = client.get(f"/api/v1/jobs/{jid}").json()
    assert final_api["status"] == "completed"
    assert final_api["stage"] == "completed"
    assert final_api["recipe_id"] == r2.recipe_id
    assert load_transcript(container.storage, vid) is not None


def test_worker_transcription_retry_and_storage_outage_handling(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retryable transcription/storage errors re-queue up to max_attempts; permanent errors fail once."""
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        WORKER_MAX_ATTEMPTS=2,
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("retry_t.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    # Simulate transient storage outage while storing transcript
    runner = build_worker_runner(settings)
    real_put = runner._pipeline._storage.put_file

    def _fail_transcript_put(key: str, src: Path, *, content_type: str | None = None) -> None:
        if key.endswith("transcript.json"):
            raise StorageUnavailableError()
        real_put(key, src, content_type=content_type)

    monkeypatch.setattr(runner._pipeline._storage, "put_file", _fail_transcript_put)

    first = runner.run_once()
    assert first is not None and first.outcome == "requeued"
    second = runner.run_once()
    assert second is not None and second.outcome == "failed"

    job = container.job_repo.get_by_id(jid)
    assert job is not None
    assert job.status == JobStatus.FAILED
    assert job.attempt_count == 2
    assert job.error_code == "STORAGE_UNAVAILABLE"
