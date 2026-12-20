"""Tests for safe local filesystem serving of evidence frames and uploaded videos."""

from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.dependencies import ServiceContainer
from app.main import create_app
from app.services.recipe_service import EVIDENCE_FRAMES_UNAVAILABLE_WARNING
from app.services.storage_keys import frame_id_for_timestamp, frame_key
from app.worker.runner import build_worker_runner

SAMPLE_VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"v" * 2048
SAMPLE_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def test_local_recipe_serves_real_evidence_frames_and_video_with_range_support(
    make_settings: Callable[..., Settings],
    tmp_path: Path,
) -> None:
    settings = make_settings(STORAGE_BACKEND="local", PIPELINE_MODE="mock")
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    upload = client.post(
        "/api/v1/videos",
        files={"file": ("dal_tadka.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    )
    assert upload.status_code == 201
    video_id = upload.json()["video_id"]

    job_id = client.post(f"/api/v1/videos/{video_id}/process").json()["job_id"]
    res = build_worker_runner(settings).run_once()
    assert res is not None and res.recipe_id is not None

    # Mock recipe uses evidence frame timestamps [12.0, 34.0, 68.5]; place only the first two on disk
    jpg_src = tmp_path / "frame.jpg"
    jpg_src.write_bytes(SAMPLE_JPEG_BYTES)
    container.storage.put_file(frame_key(video_id, frame_id_for_timestamp(12.0)), jpg_src)
    container.storage.put_file(frame_key(video_id, frame_id_for_timestamp(34.0)), jpg_src)

    recipe = client.get(f"/api/v1/recipes/{res.recipe_id}").json()
    assert recipe["video_url"] == f"http://testserver/api/v1/media/videos/{video_id}/video"

    # Existing frames resolve to working HTTP URLs; missing 68.5s frame is omitted with honest warning
    assert len(recipe["steps"][0]["evidence_frames"]) == 1
    assert len(recipe["steps"][1]["evidence_frames"]) == 1
    assert recipe["steps"][2]["evidence_frames"] == []
    assert EVIDENCE_FRAMES_UNAVAILABLE_WARNING in recipe["warnings"]

    frame_url = recipe["steps"][0]["evidence_frames"][0]["image_url"]
    frame_resp = client.get(frame_url)
    assert frame_resp.status_code == 200
    assert frame_resp.headers["content-type"] == "image/jpeg"
    assert frame_resp.headers["x-content-type-options"] == "nosniff"
    assert "private" in frame_resp.headers["cache-control"]
    assert frame_resp.content == SAMPLE_JPEG_BYTES

    # Video endpoint supports HTTP Range requests for browser seeking
    video_resp = client.get(recipe["video_url"], headers={"Range": "bytes=0-15"})
    assert video_resp.status_code == 206
    assert video_resp.content == SAMPLE_VIDEO_BYTES[:16]
    assert video_resp.headers["x-content-type-options"] == "nosniff"

    # Once all frames exist, EVIDENCE_FRAMES_UNAVAILABLE warning is NOT emitted
    container.storage.put_file(frame_key(video_id, frame_id_for_timestamp(68.5)), jpg_src)
    complete_recipe = client.get(f"/api/v1/recipes/{res.recipe_id}").json()
    assert len(complete_recipe["steps"][2]["evidence_frames"]) == 1
    assert EVIDENCE_FRAMES_UNAVAILABLE_WARNING not in complete_recipe["warnings"]

    # Security: persisted SQLite record never leaks disk paths or hardcoded URLs
    persisted = container.recipe_repo.get_by_id(res.recipe_id)
    assert persisted is not None
    assert all(ef.image_url is None for st in persisted.steps for ef in st.evidence_frames)
    assert str(container.settings.MEDIA_DIR) not in str(complete_recipe)

    # Confirm job_id stayed intact
    assert client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "completed"


def test_local_media_endpoints_reject_traversal_invalid_ids_and_s3_mode(
    make_settings: Callable[..., Settings],
) -> None:
    local_app = create_app(make_settings(STORAGE_BACKEND="local", PIPELINE_MODE="mock"))
    local_client = TestClient(local_app)

    for bad_path in (
        "/api/v1/media/videos/..%2Fsecret/frames/frame_000000000.jpg",
        "/api/v1/media/videos/vid_ok/frames/..%2F..%2Fandaaz_se.db.jpg",
        "/api/v1/media/videos/bad$id/frames/frame_000000000.jpg",
        "/api/v1/media/videos/vid_missing/frames/frame_000000000.jpg",
        "/api/v1/media/videos/bad$id/video",
        "/api/v1/media/videos/vid_missing/video",
    ):
        assert local_client.get(bad_path).status_code in (404, 422)

    s3_app = create_app(
        make_settings(STORAGE_BACKEND="s3", S3_BUCKET="andaaz-test-bucket", PIPELINE_MODE="mock")
    )
    s3_client = TestClient(s3_app)
    assert s3_client.get("/api/v1/media/videos/vid_any/frames/frame_000000000.jpg").status_code == 404
    assert s3_client.get("/api/v1/media/videos/vid_any/video").status_code == 404
