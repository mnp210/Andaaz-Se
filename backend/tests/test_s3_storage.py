"""Amazon S3 storage tests using Moto (no real AWS account or credentials required)."""

from collections.abc import Callable, Iterator
import json
import logging
from pathlib import Path
import sqlite3
from urllib.parse import parse_qs, urlparse

import boto3
from botocore.exceptions import ClientError, EndpointConnectionError, NoCredentialsError
from fastapi.testclient import TestClient
from moto import mock_aws
from pydantic import ValidationError
import pytest
import requests

from app.config import Settings
from app.dependencies import ServiceContainer, build_service_container
from app.errors import (
    StorageConfigurationError,
    StorageObjectNotFoundError,
    StorageUnavailableError,
)
from app.main import create_app
from app.schemas.job import JobStatus
from app.services.s3_storage import S3VideoStorage, translate_aws_error
from app.services.storage import LocalVideoStorage
from app.services.storage_factory import build_storage
from app.services.storage_keys import (
    InvalidStorageKeyError,
    audio_key,
    frame_id_for_timestamp,
    frame_key,
    original_video_key,
    sanitize_filename,
    transcript_key,
    validate_s3_key,
)
from app.worker.runner import build_worker_runner

BUCKET = "andaaz-test-bucket"
REGION = "ap-south-1"
VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"v" * 2048


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Moto-mocked AWS with fake credentials (never real ones)."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing-access-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing-secret-key")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    with mock_aws():
        yield


@pytest.fixture
def s3_client(aws: None) -> object:
    client = boto3.client("s3", region_name=REGION)
    client.create_bucket(
        Bucket=BUCKET,
        CreateBucketConfiguration={"LocationConstraint": REGION},
    )
    return client


@pytest.fixture
def s3_settings(
    s3_client: object,
    make_settings: Callable[..., Settings],
    tmp_path: Path,
) -> Settings:
    work_tmp = tmp_path / "worker_tmp"
    work_tmp.mkdir()
    return make_settings(
        STORAGE_BACKEND="s3",
        S3_BUCKET=BUCKET,
        AWS_REGION=REGION,
        WORKER_TEMP_DIR=work_tmp.as_posix(),
        WORKER_POLL_INTERVAL=0.05,
    )


def _upload(client: TestClient, name: str = "family_recipe.mp4") -> str:
    res = client.post(
        "/api/v1/videos",
        files={"file": (name, VIDEO_BYTES, "video/mp4")},
    )
    assert res.status_code == 201, res.text
    return res.json()["video_id"]


def _list_keys(s3: object) -> list[str]:
    resp = s3.list_objects_v2(Bucket=BUCKET)  # type: ignore[attr-defined]
    return [obj["Key"] for obj in resp.get("Contents", [])]


# ---------------------------------------------------------------- key layout ----------


def test_deterministic_object_key_layout_and_validation() -> None:
    assert original_video_key("vid_abc", "recipe.mp4") == "videos/vid_abc/original/recipe.mp4"
    assert frame_key("vid_abc", "frame_000012000") == "videos/vid_abc/frames/frame_000012000.jpg"
    assert audio_key("vid_abc") == "videos/vid_abc/audio/audio.flac"
    assert transcript_key("vid_abc") == "videos/vid_abc/transcript.json"
    assert frame_id_for_timestamp(12.0) == "frame_000012000"

    assert sanitize_filename("../../My Recipe (final)!.MOV") == "My_Recipe_final.mov"
    assert sanitize_filename("रेसिपी.mp4") == "video.mp4"

    for good in (
        "videos/vid_abc/original/recipe.mp4",
        "videos/vid_abc/frames/frame_1.jpg",
        "videos/vid_abc/audio/audio.flac",
        "videos/vid_abc/transcript.json",
    ):
        assert validate_s3_key(good) == good

    for bad in (
        "../etc/passwd",
        "/videos/vid_abc/original/a.mp4",
        "videos/vid_abc/original/../../x.mp4",
        "videos/vid_abc/original/.hidden.mp4",
        "videos/vid abc/original/a.mp4",
        "videos/vid_abc/other/a.mp4",
        "other/vid_abc/original/a.mp4",
        "videos/vid_abc/original/a\\b.mp4",
        "videos/vid_abc/original/" + "a" * 200 + ".mp4",
    ):
        with pytest.raises(InvalidStorageKeyError):
            validate_s3_key(bad)

    with pytest.raises(InvalidStorageKeyError):
        original_video_key("../vid", "a.mp4")


# ---------------------------------------------------------- storage selection ---------


def test_local_mode_starts_and_works_without_aws_credentials(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """STORAGE_BACKEND=local never touches boto3/AWS."""

    def _boom(*_a: object, **_k: object) -> None:
        raise AssertionError("boto3 must not be used in local mode")

    monkeypatch.setattr(boto3, "client", _boom)
    monkeypatch.setattr(boto3.session.Session, "client", _boom)

    settings = make_settings()
    assert settings.STORAGE_BACKEND == "local"
    app = create_app(settings)
    container: ServiceContainer = app.state.container
    assert isinstance(container.storage, LocalVideoStorage)

    client = TestClient(app)
    video_id = _upload(client)
    job_id = client.post(f"/api/v1/videos/{video_id}/process").json()["job_id"]
    assert build_worker_runner(settings).run_once() is not None
    status = client.get(f"/api/v1/jobs/{job_id}").json()
    assert status["status"] == "completed"
    recipe = client.get(f"/api/v1/recipes/{status['recipe_id']}").json()
    assert recipe["video_url"] == f"http://testserver/api/v1/media/videos/{video_id}/video"


def test_s3_mode_selects_s3_adapter_and_validates_configuration(
    make_settings: Callable[..., Settings],
) -> None:
    storage = build_storage(make_settings(STORAGE_BACKEND="s3", S3_BUCKET=BUCKET))
    assert isinstance(storage, S3VideoStorage)
    assert storage.backend_name == "s3"
    assert storage.bucket == BUCKET
    assert BUCKET in repr(storage) and "secret" not in repr(storage).lower()

    app = create_app(make_settings(STORAGE_BACKEND="s3", S3_BUCKET=BUCKET))
    assert isinstance(app.state.container.storage, S3VideoStorage)

    with pytest.raises(ValueError):
        build_storage(make_settings(STORAGE_BACKEND="s3", S3_BUCKET=""))
    with pytest.raises(ValueError):
        build_storage(make_settings(STORAGE_BACKEND="s3", S3_BUCKET="Bad_Bucket!"))
    with pytest.raises(ValidationError):
        make_settings(STORAGE_BACKEND="gcs")
    with pytest.raises(ValidationError):
        make_settings(PRESIGNED_URL_EXPIRES_SECONDS=999999)
    assert make_settings().PRESIGNED_URL_EXPIRES_SECONDS == 900


# ------------------------------------------------------------------- upload ----------


def test_api_upload_stores_encrypted_object_with_correct_key_and_hides_key(
    s3_settings: Settings,
    s3_client: object,
) -> None:
    app = create_app(s3_settings)
    client = TestClient(app)
    res = client.post(
        "/api/v1/videos",
        files={"file": ("../../Family Recipe.MP4", VIDEO_BYTES, "video/mp4")},
    )
    assert res.status_code == 201
    body = res.json()
    assert set(body) == {"video_id", "filename", "status"}
    assert body["filename"] == "Family Recipe.MP4"
    assert "videos/" not in res.text and BUCKET not in res.text and "s3" not in res.text.lower()

    expected_key = f"videos/{body['video_id']}/original/Family_Recipe.mp4"
    assert _list_keys(s3_client) == [expected_key]
    head = s3_client.head_object(Bucket=BUCKET, Key=expected_key)  # type: ignore[attr-defined]
    assert head["ServerSideEncryption"] == "AES256"
    assert head["ContentType"] == "video/mp4"
    assert head["ContentLength"] == len(VIDEO_BYTES)

    record = app.state.container.video_repo.get_by_id(body["video_id"])
    assert record is not None
    assert record.storage_backend == "s3"
    assert record.storage_key == expected_key
    # Nothing was written to the local media directory
    media = Path(s3_settings.MEDIA_DIR)
    assert not media.exists() or not any(p.is_file() for p in media.rglob("*"))
    # Temp staging file was removed
    assert list(Path(s3_settings.WORKER_TEMP_DIR).iterdir()) == []


def test_s3_upload_validation_and_oversize_leave_no_objects_or_temp_files(
    make_settings: Callable[..., Settings],
    s3_client: object,
    tmp_path: Path,
) -> None:
    work_tmp = tmp_path / "wt"
    work_tmp.mkdir()
    settings = make_settings(
        STORAGE_BACKEND="s3",
        S3_BUCKET=BUCKET,
        MAX_VIDEO_MB=1,
        WORKER_TEMP_DIR=work_tmp.as_posix(),
    )
    client = TestClient(create_app(settings))

    big = client.post(
        "/api/v1/videos",
        files={"file": ("big.mp4", b"x" * (1024 * 1024 + 10), "video/mp4")},
    )
    assert big.status_code == 413
    assert big.json()["error"]["code"] == "VIDEO_TOO_LARGE"

    bad_type = client.post(
        "/api/v1/videos", files={"file": ("a.txt", b"hello", "text/plain")}
    )
    assert bad_type.status_code == 415

    empty = client.post("/api/v1/videos", files={"file": ("e.mp4", b"", "video/mp4")})
    assert empty.status_code == 415

    assert _list_keys(s3_client) == []
    assert list(work_tmp.iterdir()) == []


def test_s3_object_removed_when_sqlite_insert_fails(
    s3_settings: Settings,
    s3_client: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.errors import DatabaseError

    app = create_app(s3_settings)
    container: ServiceContainer = app.state.container

    def _fail(**_k: object) -> None:
        raise DatabaseError()

    monkeypatch.setattr(container.video_repo, "create", _fail)
    res = TestClient(app).post(
        "/api/v1/videos", files={"file": ("a.mp4", VIDEO_BYTES, "video/mp4")}
    )
    assert res.status_code == 500
    assert _list_keys(s3_client) == []


# ----------------------------------------------------------- adapter operations -------


def test_adapter_exists_download_presign_delete_roundtrip(
    s3_client: object,
    tmp_path: Path,
) -> None:
    tmp = tmp_path / "t"
    tmp.mkdir()
    storage = S3VideoStorage(bucket=BUCKET, region=REGION, temp_dir=tmp)
    key = "videos/vid_abc/original/recipe.mp4"
    source = tmp_path / "src.mp4"
    source.write_bytes(VIDEO_BYTES)

    assert storage.exists(key) is False
    storage.put_file(key, source, content_type="video/mp4")
    assert storage.exists(key) is True

    dest = storage.download_to_path(key, tmp_path / "out" / "copy.mp4")
    assert dest.read_bytes() == VIDEO_BYTES
    assert not list((tmp_path / "out").glob("*.part"))

    with storage.local_copy(key) as local_path:
        assert local_path.read_bytes() == VIDEO_BYTES
        workdir = local_path.parent
        assert workdir.exists()
    assert not workdir.exists()

    url = storage.generate_presigned_url(key)
    assert url is not None
    query = parse_qs(urlparse(url).query)
    assert query["X-Amz-Expires"] == ["900"]
    assert "X-Amz-Signature" in query
    assert requests.get(url, timeout=10).content == VIDEO_BYTES

    short = storage.generate_presigned_url(key, expires_in=60)
    assert short is not None and parse_qs(urlparse(short).query)["X-Amz-Expires"] == ["60"]
    capped = storage.generate_presigned_url(key, expires_in=10**6)
    assert capped is not None and parse_qs(urlparse(capped).query)["X-Amz-Expires"] == ["3600"]

    assert storage.generate_presigned_url("../../etc/passwd") is None
    assert storage.exists("../../etc/passwd") is False

    storage.delete(key)
    assert storage.exists(key) is False
    storage.delete(key)  # idempotent


def test_adapter_missing_object_and_missing_bucket(s3_client: object, tmp_path: Path) -> None:
    storage = S3VideoStorage(bucket=BUCKET, region=REGION)
    with pytest.raises(StorageObjectNotFoundError):
        storage.download_to_path("videos/vid_abc/original/none.mp4", tmp_path / "x.mp4")
    assert not (tmp_path / "x.mp4").exists()
    with pytest.raises(StorageObjectNotFoundError):
        with storage.local_copy("videos/vid_abc/original/none.mp4"):
            pass
    with pytest.raises(StorageObjectNotFoundError):
        storage.download_to_path("not/a/valid/key", tmp_path / "y.mp4")

    missing_bucket = S3VideoStorage(bucket="bucket-that-does-not-exist", region=REGION)
    src = tmp_path / "s.mp4"
    src.write_bytes(b"data")
    with pytest.raises(StorageConfigurationError):
        missing_bucket.put_file("videos/vid_abc/original/a.mp4", src)


class _FailingClient:
    """Fake S3 client that raises a configured exception for every call."""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def __getattr__(self, name: str) -> Callable[..., None]:
        def _raise(*_a: object, **_k: object) -> None:
            raise self._exc

        return _raise


def _client_error(code: str, status: int) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": "secret-detail https://signed.example?X-Amz-Signature=abc"},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "Operation",
    )


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_client_error("AccessDenied", 403), StorageConfigurationError),
        (_client_error("NoSuchBucket", 404), StorageConfigurationError),
        (_client_error("InvalidAccessKeyId", 403), StorageConfigurationError),
        (_client_error("SignatureDoesNotMatch", 403), StorageConfigurationError),
        (NoCredentialsError(), StorageConfigurationError),
        (_client_error("NoSuchKey", 404), StorageObjectNotFoundError),
        (_client_error("404", 404), StorageObjectNotFoundError),
        (_client_error("SlowDown", 503), StorageUnavailableError),
        (_client_error("InternalError", 500), StorageUnavailableError),
        (_client_error("ExpiredToken", 400), StorageUnavailableError),
        (_client_error("RequestExpired", 400), StorageUnavailableError),
        (EndpointConnectionError(endpoint_url="https://s3.example"), StorageUnavailableError),
    ],
)
def test_aws_errors_are_translated_to_safe_storage_errors(
    exc: Exception,
    expected: type[Exception],
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        translated = translate_aws_error(exc, "test")
    assert type(translated) is expected
    assert "secret-detail" not in translated.message
    assert "X-Amz" not in translated.message
    assert "secret-detail" not in caplog.text and "X-Amz-Signature" not in caplog.text


def test_api_returns_safe_errors_for_s3_failures(
    make_settings: Callable[..., Settings],
    tmp_path: Path,
) -> None:
    settings = make_settings(STORAGE_BACKEND="s3", S3_BUCKET=BUCKET)

    def _post(storage: S3VideoStorage) -> object:
        return TestClient(create_app(settings, storage=storage)).post(
            "/api/v1/videos", files={"file": ("a.mp4", VIDEO_BYTES, "video/mp4")}
        )

    denied = _post(
        S3VideoStorage(bucket=BUCKET, region=REGION, client=_FailingClient(_client_error("AccessDenied", 403)))
    )
    assert denied.status_code == 500  # type: ignore[attr-defined]
    assert denied.json() == {  # type: ignore[attr-defined]
        "error": {
            "code": "STORAGE_CONFIGURATION_ERROR",
            "message": "Storage is not configured correctly.",
        }
    }

    down = _post(
        S3VideoStorage(
            bucket=BUCKET,
            region=REGION,
            client=_FailingClient(EndpointConnectionError(endpoint_url="https://internal.s3.endpoint")),
        )
    )
    assert down.status_code == 503  # type: ignore[attr-defined]
    assert down.json()["error"]["code"] == "STORAGE_UNAVAILABLE"  # type: ignore[attr-defined]
    for res in (denied, down):
        assert BUCKET not in res.text  # type: ignore[attr-defined]
        assert "internal.s3.endpoint" not in res.text  # type: ignore[attr-defined]
        assert "Traceback" not in res.text  # type: ignore[attr-defined]


def test_missing_bucket_via_api_returns_safe_configuration_error(
    make_settings: Callable[..., Settings],
    aws: None,
) -> None:
    client = TestClient(create_app(make_settings(STORAGE_BACKEND="s3", S3_BUCKET="no-such-bucket-xyz")))
    res = client.post("/api/v1/videos", files={"file": ("a.mp4", VIDEO_BYTES, "video/mp4")})
    assert res.status_code == 500
    assert res.json()["error"]["code"] == "STORAGE_CONFIGURATION_ERROR"
    assert "no-such-bucket-xyz" not in res.text


# ------------------------------------------------- worker + recipe presigned URLs -----


def _run_full_lifecycle(settings: Settings) -> tuple[TestClient, ServiceContainer, str, str, str]:
    app = create_app(settings)
    client = TestClient(app)
    video_id = _upload(client)
    job_id = client.post(f"/api/v1/videos/{video_id}/process").json()["job_id"]
    assert client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "queued"
    runner = build_worker_runner(settings)
    assert runner.run_once() is not None
    status = client.get(f"/api/v1/jobs/{job_id}").json()
    assert status["status"] == "completed", status
    return client, app.state.container, video_id, job_id, status["recipe_id"]


def test_worker_downloads_from_s3_and_cleans_temp_files(s3_settings: Settings) -> None:
    client, container, video_id, job_id, recipe_id = _run_full_lifecycle(s3_settings)
    assert list(Path(s3_settings.WORKER_TEMP_DIR).iterdir()) == []
    assert container.recipe_repo.count_by_video_id(video_id) == 1
    assert client.get(f"/api/v1/recipes/{recipe_id}").status_code == 200


def test_recipe_endpoint_generates_temporary_urls_dynamically_and_never_persists_them(
    s3_settings: Settings,
    s3_client: object,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        client, container, video_id, _job, recipe_id = _run_full_lifecycle(s3_settings)

        first = client.get(f"/api/v1/recipes/{recipe_id}").json()
        video_key = container.video_repo.get_by_id(video_id).storage_key  # type: ignore[union-attr]

        # Video playback URL: temporary, signed, 900s default; no evidence frames uploaded yet
        assert first["video_url"] is not None
        parsed = urlparse(first["video_url"])
        assert parse_qs(parsed.query)["X-Amz-Expires"] == ["900"]
        assert "X-Amz-Signature" in parsed.query
        assert requests.get(first["video_url"], timeout=10).content == VIDEO_BYTES
        for step in first["steps"]:
            assert step["evidence_frames"] == []

        # Upload an evidence frame for step 1 (timestamp 12.0) -> its URL appears dynamically
        frame_file = tmp_path / "f.jpg"
        frame_file.write_bytes(b"\xff\xd8\xff\xe0jpegdata")
        container.storage.put_file(
            frame_key(video_id, frame_id_for_timestamp(12.0)), frame_file, content_type="image/jpeg"
        )
        second = client.get(f"/api/v1/recipes/{recipe_id}").json()
        frame_url = second["steps"][0]["evidence_frames"][0]["image_url"]
        assert frame_url is not None and "X-Amz-Signature" in frame_url
        assert requests.get(frame_url, timeout=10).content == b"\xff\xd8\xff\xe0jpegdata"
        # Missing S3 frames are omitted from public response rather than returning image_url=null
        assert second["steps"][1]["evidence_frames"] == []

        # Public response never exposes raw keys or the bucket outside of the signed URL host/path
        assert video_key not in json.dumps({**second, "video_url": None, "steps": []})

        # Signed URLs are never persisted in SQLite
        with sqlite3.connect(container.database.db_path) as conn:
            stored = conn.execute("SELECT recipe_json FROM recipes").fetchone()[0]
        assert "X-Amz" not in stored and "amazonaws" not in stored
        stored_json = json.loads(stored)
        assert stored_json["video_url"] is None

        # Video removed -> video_url becomes null (asset unavailable)
        container.storage.delete(video_key)
        third = client.get(f"/api/v1/recipes/{recipe_id}").json()
        assert third["video_url"] is None

    assert "X-Amz-Signature" not in caplog.text
    assert "testing-secret-key" not in caplog.text


def test_recipe_returns_null_urls_when_storage_fails(
    s3_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, container, _vid, _job, recipe_id = _run_full_lifecycle(s3_settings)

    def _down(*_a: object, **_k: object) -> bool:
        raise StorageUnavailableError()

    monkeypatch.setattr(container.storage, "exists", _down)
    res = client.get(f"/api/v1/recipes/{recipe_id}")
    assert res.status_code == 200
    assert res.json()["video_url"] is None


def test_worker_fails_permanently_when_s3_object_missing(s3_settings: Settings) -> None:
    app = create_app(s3_settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container
    video_id = _upload(client)
    job_id = client.post(f"/api/v1/videos/{video_id}/process").json()["job_id"]
    container.storage.delete(container.video_repo.get_by_id(video_id).storage_key)  # type: ignore[union-attr]

    runner = build_worker_runner(s3_settings)
    assert runner.run_until_idle() == 1  # permanent: no retries
    job = container.job_repo.get_by_id(job_id)
    assert job is not None
    assert job.status == JobStatus.FAILED
    assert job.attempt_count == 1
    assert job.error_code == "STORAGE_OBJECT_NOT_FOUND"
    assert job.error == "Stored file not found."


def test_worker_retries_transient_s3_failure_then_succeeds(
    s3_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app(s3_settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container
    video_id = _upload(client)
    job_id = client.post(f"/api/v1/videos/{video_id}/process").json()["job_id"]

    runner = build_worker_runner(s3_settings)
    storage = runner._pipeline._storage
    real_local_copy = storage.local_copy
    calls = {"n": 0}

    def _flaky(key: str):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            raise StorageUnavailableError()
        return real_local_copy(key)

    monkeypatch.setattr(storage, "local_copy", _flaky)

    first = runner.run_once()
    assert first is not None and first.outcome == "requeued"
    assert container.job_repo.get_by_id(job_id).status == JobStatus.QUEUED  # type: ignore[union-attr]
    second = runner.run_once()
    assert second is not None and second.outcome == "completed"


def test_worker_rejects_video_stored_on_a_different_backend(
    s3_settings: Settings,
) -> None:
    """A video recorded as 'local' cannot be processed by an S3-configured worker."""
    container = build_service_container(s3_settings)
    container.video_repo.create(
        video_id="vid_legacy_local",
        filename="old.mp4",
        content_type="video/mp4",
        size_bytes=10,
        storage_backend="local",
        storage_key="videos/vid_legacy_local/original.mp4",
    )
    container.job_repo.create_or_get_for_video(job_id="job_legacy_local", video_id="vid_legacy_local")
    runner = build_worker_runner(s3_settings)
    assert runner.run_until_idle() == 1
    job = container.job_repo.get_by_id("job_legacy_local")
    assert job is not None
    assert job.status == JobStatus.FAILED
    assert job.error_code == "STORAGE_BACKEND_MISMATCH"
