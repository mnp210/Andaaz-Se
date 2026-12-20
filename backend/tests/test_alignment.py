"""Comprehensive tests for Task 09: deterministic speech-to-visual alignment engine, storage, and worker D-023."""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws
from pydantic import ValidationError
import pytest

from app.config import Settings
from app.dependencies import ServiceContainer
from app.main import create_app
from app.schemas.alignment import (
    AlignedSegmentEntry,
    AlignedVisualMatch,
    AlignmentDocument,
    AlignmentEvidenceFrame,
    AlignmentMetadata,
    UnmatchedTranscriptSegment,
    UnmatchedVisualObservation,
    validate_alignment_against_sources,
)
from app.schemas.job import JobStage, JobStatus
from app.schemas.transcript import TranscriptDocument, TranscriptItem, TranscriptSegment
from app.schemas.visual_analysis import (
    VisualAnalysisDocument,
    VisualEvidenceFrame,
    VisualObservation,
)
from app.services.alignment import (
    AlignmentConfig,
    AlignmentMalformedOutputError,
    AlignmentUnavailableError,
    DeterministicAlignmentService,
    load_alignment,
    store_and_verify_alignment,
)
from app.services.s3_storage import S3VideoStorage
from app.services.storage import LocalVideoStorage
from app.services.storage_keys import (
    alignment_key,
    frame_id_for_timestamp,
    frame_key,
    transcript_key,
    visual_analysis_key,
)
from app.worker.runner import build_worker_runner
from tests.test_ffmpeg_media import SAMPLE_VIDEO_BYTES, _install_mock_ffmpeg

BUCKET = "andaaz-alignment-test-bucket"
REGION = "ap-south-1"


def _make_transcript(
    *,
    video_id: str = "vid_aln01",
    segments: list[TranscriptSegment] | None = None,
    items: list[TranscriptItem] | None = None,
) -> TranscriptDocument:
    segs = segments if segments is not None else []
    its = items if items is not None else []
    return TranscriptDocument(
        video_id=video_id,
        language_code="hi-IN",
        transcript_text=" ".join(s.text for s in segs),
        is_silent=not segs,
        items=its,
        segments=segs,
        provider="mock" if segs else "none",
        completed_at="2026-12-17T00:00:00+00:00",
    )


def _make_observation(
    *,
    video_id: str = "vid_aln01",
    obs_id: str,
    start_time: float,
    end_time: float,
    action: str = "stirring",
    description: str = "Stirring spiced potatoes in a kadhai.",
    ingredients: list[str] | None = None,
    utensils: list[str] | None = None,
    visual_confidence: float | None = None,
    frame_timestamps: tuple[float, ...] | None = None,
) -> VisualObservation:
    ts_list = frame_timestamps if frame_timestamps is not None else (start_time,)
    ev = [
        VisualEvidenceFrame(
            timestamp=ts,
            frame_key=frame_key(video_id, frame_id_for_timestamp(ts)),
        )
        for ts in ts_list
    ]
    return VisualObservation(
        observation_id=obs_id,
        start_time=start_time,
        end_time=end_time,
        action=action,
        description=description,
        visible_ingredients=ingredients or [],
        visible_utensils=utensils or [],
        visual_confidence=visual_confidence,
        evidence_frames=ev,
    )


def _make_visual(
    *,
    video_id: str = "vid_aln01",
    observations: list[VisualObservation] | None = None,
) -> VisualAnalysisDocument:
    return VisualAnalysisDocument(
        video_id=video_id,
        provider="mock",
        model_id=None,
        created_at="2026-12-17T00:00:00+00:00",
        observations=observations if observations is not None else [],
        warnings=[],
    )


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


# ----------------------------------------- Schema validation --------------------------


def test_alignment_schema_validation_and_source_reference_checks() -> None:
    seg = TranscriptSegment(segment_index=0, text="Kadhai mein jeera daalo", start_time=1.0, end_time=3.5)
    obs = _make_observation(
        obs_id="obs_001",
        start_time=1.5,
        end_time=3.0,
        action="adding_ingredients",
        description="Adding cumin seeds to kadhai.",
        ingredients=["cumin seeds"],
        utensils=["kadhai"],
        visual_confidence=None,
        frame_timestamps=(1.5, 3.0),
    )
    transcript = _make_transcript(segments=[seg])
    visual = _make_visual(observations=[obs])

    doc = DeterministicAlignmentService().align(transcript=transcript, visual_analysis=visual)
    assert doc.video_id == "vid_aln01"
    assert doc.transcript_key == transcript_key("vid_aln01")
    assert doc.visual_analysis_key == visual_analysis_key("vid_aln01")
    assert len(doc.aligned_segments) == 1
    assert doc.aligned_segments[0].alignment_score is not None
    assert doc.aligned_segments[0].alignment_score == doc.aligned_segments[0].matched_observations[0].combined_score
    assert doc.aligned_segments[0].speech_confidence is None
    assert doc.aligned_segments[0].visual_confidence is None
    # Heuristic score must NOT be mislabeled as calibrated alignment_confidence
    assert doc.aligned_segments[0].alignment_confidence is None

    # Invalid timestamps rejected
    with pytest.raises(ValidationError):
        AlignedSegmentEntry(
            alignment_id="aln_bad",
            segment_index=0,
            start_time=5.0,
            end_time=2.0,
        )
    with pytest.raises(ValidationError):
        AlignedSegmentEntry(
            alignment_id="aln_inf",
            segment_index=0,
            start_time=0.0,
            end_time=float("inf"),
        )
    with pytest.raises(ValidationError):
        AlignedVisualMatch(
            observation_id="obs_001",
            observation_start_time=3.0,
            observation_end_time=1.0,
            match_type="exact_overlap",
            overlap_seconds=0.0,
            temporal_gap_seconds=0.0,
            temporal_score=1.0,
            semantic_score=0.5,
            combined_score=0.85,
        )

    # Invalid confidence values rejected (> 1.0, < 0.0, inf)
    for bad_conf in (1.2, -0.1, float("inf")):
        with pytest.raises(ValidationError):
            AlignedSegmentEntry(
                alignment_id="aln_bad_conf",
                segment_index=0,
                start_time=0.0,
                end_time=1.0,
                speech_confidence=bad_conf,
            )

    # Alignment score and confidence cannot be set when matched_observations is empty
    with pytest.raises(ValidationError):
        AlignedSegmentEntry(
            alignment_id="aln_no_match",
            segment_index=0,
            start_time=0.0,
            end_time=1.0,
            alignment_confidence=0.5,
            matched_observations=[],
        )
    with pytest.raises(ValidationError):
        AlignedSegmentEntry(
            alignment_id="aln_no_match_score",
            segment_index=0,
            start_time=0.0,
            end_time=1.0,
            alignment_score=0.5,
            matched_observations=[],
        )

    # Invalid source references rejected by validate_alignment_against_sources
    bad_seg_doc = doc.model_copy(
        update={
            "aligned_segments": [
                doc.aligned_segments[0].model_copy(update={"segment_index": 99})
            ]
        }
    )
    with pytest.raises(ValueError, match="unknown segment_index"):
        validate_alignment_against_sources(bad_seg_doc, transcript, visual)

    bad_obs_doc = doc.model_copy(
        update={
            "aligned_segments": [
                doc.aligned_segments[0].model_copy(
                    update={
                        "matched_observations": [
                            doc.aligned_segments[0].matched_observations[0].model_copy(
                                update={"observation_id": "obs_nonexistent"}
                            )
                        ]
                    }
                )
            ]
        }
    )
    with pytest.raises(ValueError, match="unknown observation_id"):
        validate_alignment_against_sources(bad_obs_doc, transcript, visual)

    bad_frame_doc = doc.model_copy(
        update={
            "aligned_segments": [
                doc.aligned_segments[0].model_copy(
                    update={
                        "evidence_frames": [
                            AlignmentEvidenceFrame(
                                timestamp=1.5,
                                frame_key="videos/vid_aln01/frames/frame_999999999.jpg",
                            )
                        ]
                    }
                )
            ]
        }
    )
    with pytest.raises(ValueError, match="invalid evidence frame"):
        validate_alignment_against_sources(bad_frame_doc, transcript, visual)


def test_alignment_handles_empty_transcript_and_empty_visual_observations() -> None:
    svc = DeterministicAlignmentService()

    # Empty transcript, non-empty visual -> all observations retained as unmatched
    obs = _make_observation(obs_id="obs_001", start_time=2.0, end_time=4.0)
    doc_no_speech = svc.align(
        transcript=_make_transcript(segments=[]),
        visual_analysis=_make_visual(observations=[obs]),
    )
    assert doc_no_speech.aligned_segments == []
    assert doc_no_speech.unmatched_transcript_segments == []
    assert len(doc_no_speech.unmatched_visual_observations) == 1
    assert doc_no_speech.unmatched_visual_observations[0].observation_id == "obs_001"
    assert any("EMPTY_TRANSCRIPT" in w for w in doc_no_speech.warnings)

    # Non-empty transcript, empty visual -> all segments retained as unmatched
    seg = TranscriptSegment(segment_index=0, text="Aloo kaat lo", start_time=0.0, end_time=2.0)
    doc_no_visual = svc.align(
        transcript=_make_transcript(segments=[seg]),
        visual_analysis=_make_visual(observations=[]),
    )
    assert doc_no_visual.aligned_segments == []
    assert len(doc_no_visual.unmatched_transcript_segments) == 1
    assert doc_no_visual.unmatched_transcript_segments[0].segment_index == 0
    assert doc_no_visual.unmatched_visual_observations == []
    assert any("EMPTY_VISUAL_ANALYSIS" in w for w in doc_no_visual.warnings)


# ----------------------------------------- Alignment algorithm ------------------------


def test_alignment_exact_partial_proximity_unmatched_and_confidence_separation() -> None:
    items = [
        TranscriptItem(item_type="pronunciation", content="Kadhai", start_time=1.0, end_time=1.5, confidence=0.90),
        TranscriptItem(item_type="pronunciation", content="jeera", start_time=1.5, end_time=2.0, confidence=0.80),
        TranscriptItem(item_type="pronunciation", content="Aloo", start_time=8.0, end_time=8.5, confidence=None),
        TranscriptItem(item_type="pronunciation", content="bhoon", start_time=8.5, end_time=9.0, confidence=None),
        TranscriptItem(item_type="pronunciation", content="Dhaniya", start_time=20.0, end_time=21.0, confidence=0.95),
        TranscriptItem(item_type="pronunciation", content="Namak", start_time=50.0, end_time=51.0, confidence=0.88),
    ]
    segments = [
        # Seg 0: exact overlap with obs_001 (1.0..4.0 contains 1.5..3.5) + Hinglish semantic match
        TranscriptSegment(
            segment_index=0,
            text="Kadhai mein jeera daalo",
            start_time=1.0,
            end_time=4.0,
            item_start_index=0,
            item_end_index=1,
        ),
        # Seg 1: partial overlap with obs_002 (8.0..11.0 overlaps 9.5..13.0) + missing speech & visual confidence
        TranscriptSegment(
            segment_index=1,
            text="Aloo ko bhoon lo",
            start_time=8.0,
            end_time=11.0,
            item_start_index=2,
            item_end_index=3,
        ),
        # Seg 2: no overlap, within 5s proximity of obs_003 (20.0..21.5 vs 23.0..24.0, gap=1.5s)
        TranscriptSegment(
            segment_index=2,
            text="Dhaniya upar se daalo",
            start_time=20.0,
            end_time=21.5,
            item_start_index=4,
            item_end_index=4,
        ),
        # Seg 3: far from every observation (50.0..52.0) -> unmatched transcript segment
        TranscriptSegment(
            segment_index=3,
            text="Namak swaad anusaar",
            start_time=50.0,
            end_time=52.0,
            item_start_index=5,
            item_end_index=5,
        ),
    ]

    observations = [
        _make_observation(
            obs_id="obs_001",
            start_time=1.5,
            end_time=3.5,
            action="adding_ingredients",
            description="Adding cumin seeds into a kadhai.",
            ingredients=["cumin seeds"],
            utensils=["kadhai"],
            visual_confidence=0.72,
            frame_timestamps=(1.5, 3.5),
        ),
        _make_observation(
            obs_id="obs_002",
            start_time=9.5,
            end_time=13.0,
            action="frying",
            description="Frying spiced potatoes in kadhai.",
            ingredients=["potatoes"],
            utensils=["kadhai"],
            visual_confidence=None,
            frame_timestamps=(9.5, 13.0),
        ),
        _make_observation(
            obs_id="obs_003",
            start_time=23.0,
            end_time=24.0,
            action="cooking",
            description="Garnishing dish with fresh coriander leaves.",
            ingredients=["coriander leaves"],
            utensils=["kadhai"],
            visual_confidence=0.64,
            frame_timestamps=(23.0, 24.0),
        ),
        # Far visual observation (80.0..82.0) -> unmatched visual observation
        _make_observation(
            obs_id="obs_004",
            start_time=80.0,
            end_time=82.0,
            action="cooking",
            description="Plating finished dish.",
            ingredients=["cooked potatoes"],
            utensils=["plate"],
            visual_confidence=0.91,
            frame_timestamps=(80.0,),
        ),
    ]

    doc = DeterministicAlignmentService().align(
        transcript=_make_transcript(segments=segments, items=items),
        visual_analysis=_make_visual(observations=observations),
    )

    assert doc.metadata.matched_segment_count == 3
    assert doc.metadata.unmatched_segment_count == 1
    assert doc.metadata.unmatched_observation_count == 1

    # Seg 0: exact_overlap; speech_confidence (0.85), visual_confidence (0.72), alignment_confidence (None), and heuristic alignment_score stay distinct!
    e0 = doc.aligned_segments[0]
    assert e0.segment_index == 0
    assert e0.start_time == 1.0 and e0.end_time == 4.0
    assert e0.matched_observations[0].observation_id == "obs_001"
    assert e0.matched_observations[0].match_type == "exact_overlap"
    assert e0.matched_observations[0].overlap_seconds == 2.0
    assert e0.matched_observations[0].temporal_gap_seconds == 0.0
    assert e0.speech_confidence == 0.85
    assert e0.visual_confidence == 0.72
    assert e0.alignment_score == e0.matched_observations[0].combined_score
    assert e0.alignment_confidence is None
    assert e0.alignment_score != e0.speech_confidence
    assert e0.alignment_score != e0.visual_confidence
    assert [f.timestamp for f in e0.evidence_frames] == [1.5, 3.5]

    # Seg 1: partial_overlap; missing speech/visual/alignment confidences all remain None while heuristic alignment_score is preserved
    e1 = doc.aligned_segments[1]
    assert e1.segment_index == 1
    assert e1.matched_observations[0].observation_id == "obs_002"
    assert e1.matched_observations[0].match_type == "partial_overlap"
    assert e1.matched_observations[0].overlap_seconds == 1.5
    assert e1.speech_confidence is None
    assert e1.visual_confidence is None
    assert e1.alignment_confidence is None
    assert e1.alignment_score == e1.matched_observations[0].combined_score

    # Seg 2: temporal_proximity without overlap -> explicitly marked uncertain
    e2 = doc.aligned_segments[2]
    assert e2.segment_index == 2
    assert e2.matched_observations[0].observation_id == "obs_003"
    assert e2.matched_observations[0].match_type == "temporal_proximity"
    assert e2.matched_observations[0].overlap_seconds == 0.0
    assert e2.matched_observations[0].temporal_gap_seconds == 1.5
    assert e2.is_uncertain is True
    assert "PROXIMITY_ONLY_NO_OVERLAP" in e2.uncertainty_reasons

    # Unmatched transcript segment & unmatched visual observation retained with original timestamps
    assert doc.unmatched_transcript_segments[0].segment_index == 3
    assert doc.unmatched_transcript_segments[0].start_time == 50.0
    assert doc.unmatched_visual_observations[0].observation_id == "obs_004"
    assert doc.unmatched_visual_observations[0].start_time == 80.0
    assert doc.unmatched_visual_observations[0].visual_confidence == 0.91


def test_alignment_multiple_candidates_deterministic_tie_breaking_and_point_granularity() -> None:
    # Single-frame point observations (start == end) vs multi-second transcript segment (different granularities)
    seg = TranscriptSegment(segment_index=0, text="Stirring in kadhai", start_time=2.0, end_time=6.0)
    # Two identical-score observations -> deterministic tie-breaking by start_time then observation_id
    obs_b = _make_observation(
        obs_id="obs_002",
        start_time=4.0,
        end_time=4.0,
        action="stirring",
        description="Stirring in kadhai.",
        utensils=["kadhai"],
        frame_timestamps=(4.0,),
    )
    obs_a = _make_observation(
        obs_id="obs_001",
        start_time=4.0,
        end_time=4.0,
        action="stirring",
        description="Stirring in kadhai.",
        utensils=["kadhai"],
        frame_timestamps=(4.0,),
    )
    obs_c = _make_observation(
        obs_id="obs_003",
        start_time=3.0,
        end_time=3.0,
        action="stirring",
        description="Stirring in kadhai.",
        utensils=["kadhai"],
        frame_timestamps=(3.0,),
    )

    svc = DeterministicAlignmentService()
    transcript = _make_transcript(segments=[seg])

    # Pass observations in reversed order -> output order must still be 100% deterministic
    doc1 = svc.align(transcript=transcript, visual_analysis=_make_visual(observations=[obs_b, obs_a, obs_c]))
    doc2 = svc.align(transcript=transcript, visual_analysis=_make_visual(observations=[obs_c, obs_a, obs_b]))

    assert doc1.aligned_segments == doc2.aligned_segments
    ranked_ids = [m.observation_id for m in doc1.aligned_segments[0].matched_observations]
    # Earlier start_time (3.0 -> obs_003) wins first; equal start_time (4.0) breaks tie by obs_id (obs_001 before obs_002)
    assert ranked_ids == ["obs_003", "obs_001", "obs_002"]
    assert doc1.aligned_segments[0].is_uncertain is True
    assert "AMBIGUOUS_CANDIDATE_TIE" in doc1.aligned_segments[0].uncertainty_reasons
    # Original timeline timestamps preserved
    assert [f.timestamp for f in doc1.aligned_segments[0].evidence_frames] == [3.0, 4.0]


# ----------------------------------------- Storage (local & Moto S3) ------------------


def test_alignment_storage_local_moto_s3_corruption_and_readback_failure(
    tmp_path: Path,
    moto_s3: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seg = TranscriptSegment(segment_index=0, text="Aloo fry karo", start_time=0.0, end_time=2.5)
    obs = _make_observation(
        video_id="vid_loc",
        obs_id="obs_001",
        start_time=1.0,
        end_time=2.0,
        action="frying",
        description="Frying potatoes.",
        ingredients=["potatoes"],
        frame_timestamps=(1.0, 2.0),
    )
    doc_local = DeterministicAlignmentService().align(
        transcript=_make_transcript(video_id="vid_loc", segments=[seg]),
        visual_analysis=_make_visual(video_id="vid_loc", observations=[obs]),
    )

    local_storage = LocalVideoStorage(tmp_path / "media")
    assert load_alignment(local_storage, "vid_loc") is None
    saved_key = store_and_verify_alignment(local_storage, doc_local, temp_dir=tmp_path)
    assert saved_key == alignment_key("vid_loc")
    assert load_alignment(local_storage, "vid_loc") == doc_local

    # Corrupted JSON syntax
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken-json", encoding="utf-8")
    local_storage.put_file(saved_key, bad_json, content_type="application/json")
    with pytest.raises(AlignmentMalformedOutputError):
        load_alignment(local_storage, "vid_loc")

    # Invalid schema during readback
    bad_schema = tmp_path / "bad_schema.json"
    bad_schema.write_text('{"schema_version": "1.0", "video_id": "vid_loc"}', encoding="utf-8")
    local_storage.put_file(saved_key, bad_schema, content_type="application/json")
    with pytest.raises(AlignmentMalformedOutputError):
        load_alignment(local_storage, "vid_loc")

    # Readback verification failure cleans up uploaded artifact
    local_storage.delete(saved_key)
    with monkeypatch.context() as mp:
        mp.setattr("app.services.alignment.load_alignment", lambda *_a, **_k: None)
        with pytest.raises(AlignmentMalformedOutputError, match="could not be verified"):
            store_and_verify_alignment(local_storage, doc_local, temp_dir=tmp_path)
    assert not local_storage.exists(saved_key)

    # Moto S3 persistence & readback verification
    s3_storage = S3VideoStorage(bucket=BUCKET, region=REGION, temp_dir=tmp_path)
    obs_s3 = _make_observation(
        video_id="vid_s3",
        obs_id="obs_001",
        start_time=0.5,
        end_time=2.0,
        frame_timestamps=(0.5,),
    )
    doc_s3 = DeterministicAlignmentService().align(
        transcript=_make_transcript(video_id="vid_s3", segments=[seg]),
        visual_analysis=_make_visual(video_id="vid_s3", observations=[obs_s3]),
    )
    assert load_alignment(s3_storage, "vid_s3") is None
    s3_key = store_and_verify_alignment(s3_storage, doc_s3, temp_dir=tmp_path)
    assert s3_key == "videos/vid_s3/alignment.json"
    assert load_alignment(s3_storage, "vid_s3") == doc_s3


# ----------------------------------------- Worker integration & D-023 -----------------


def test_worker_standard_pipeline_advances_to_generating_recipe_and_reuses_alignment_on_restart(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Standard pipeline runs media -> transcription -> visual -> aligning -> generating_recipe (status=processing, recipe_id=null)."""
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.5, 5.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("jeera_aloo.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    result = build_worker_runner(settings, recipe_generation_service=None).run_once()
    assert result is not None
    assert result.outcome == "stage_advanced"
    assert result.recipe_id is None
    assert result.alignment is not None
    assert result.alignment.metadata.matched_segment_count > 0

    # D-023: before recipe generation runs, job MUST remain processing at stage='generating_recipe' with recipe_id=None
    api_status = client.get(f"/api/v1/jobs/{jid}").json()
    assert api_status == {
        "job_id": jid,
        "status": "processing",
        "stage": "generating_recipe",
        "progress": 92,
        "recipe_id": None,
        "error": None,
    }
    persisted = load_alignment(container.storage, vid)
    assert persisted is not None
    assert persisted == result.alignment

    # Worker restart reuses existing valid alignment.json with 0 duplicate alignment calls and completes via Task 10!
    container.job_repo.requeue_for_retry(jid, worker_id=None)

    class _ExplodingAlignmentService:
        def align(self, **_kwargs: Any) -> AlignmentDocument:
            raise AssertionError("Should have reused existing alignment.json without recomputing")

    rerun = build_worker_runner(
        settings,
        alignment_service=_ExplodingAlignmentService(),  # type: ignore[arg-type]
    ).run_once()
    assert rerun is not None and rerun.outcome == "completed"
    assert rerun.recipe_id is not None
    assert rerun.alignment == persisted
    assert client.get(f"/api/v1/jobs/{jid}").json()["status"] == "completed"


def test_worker_alignment_retryable_and_permanent_failure_classification(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
        WORKER_MAX_ATTEMPTS=2,
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    # 1. Retryable alignment failure retries up to WORKER_MAX_ATTEMPTS (2)
    v1 = client.post(
        "/api/v1/videos",
        files={"file": ("retry_aln.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    j1 = client.post(f"/api/v1/videos/{v1}/process").json()["job_id"]

    class _FlakyAlignmentService:
        def align(self, **_kwargs: Any) -> AlignmentDocument:
            raise AlignmentUnavailableError("Temporary alignment error.")

    flaky_runner = build_worker_runner(
        settings,
        alignment_service=_FlakyAlignmentService(),  # type: ignore[arg-type]
    )
    r1 = flaky_runner.run_once()
    assert r1 is not None and r1.outcome == "requeued"
    r2 = flaky_runner.run_once()
    assert r2 is not None and r2.outcome == "failed"
    job1 = container.job_repo.get_by_id(j1)
    assert job1 is not None
    assert job1.status == JobStatus.FAILED
    assert job1.attempt_count == 2
    assert job1.error_code == "ALIGNMENT_UNAVAILABLE"

    # 2. Permanent alignment failure fails immediately on attempt 1
    v2 = client.post(
        "/api/v1/videos",
        files={"file": ("perm_aln.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    j2 = client.post(f"/api/v1/videos/{v2}/process").json()["job_id"]

    class _PermAlignmentService:
        def align(self, **_kwargs: Any) -> AlignmentDocument:
            raise AlignmentMalformedOutputError("Invalid alignment source.")

    perm_runner = build_worker_runner(
        settings,
        alignment_service=_PermAlignmentService(),  # type: ignore[arg-type]
    )
    assert perm_runner.run_until_idle() == 1
    job2 = container.job_repo.get_by_id(j2)
    assert job2 is not None
    assert job2.status == JobStatus.FAILED
    assert job2.attempt_count == 1
    assert job2.error_code == "ALIGNMENT_MALFORMED_OUTPUT"


def test_worker_handoff_lease_release_abandoned_safety_and_stage_resume(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Task 09.1 handoff invariants:
    1. Worker releases both worker_id and heartbeat_at and exits run_until_idle cleanly after alignment.
    2. Cleanly handed-off job at generating_recipe is NEVER falsely marked failed by abandoned-job recovery.
    3. Handed-off job at aligning is atomically resumed by a subsequent worker without burning attempt_count.
    4. Handed-off job at generating_recipe can be atomically claimed once generating_recipe is resumable.
    5. Crashed worker holding an active lease at generating_recipe IS recovered after stale timeout and reuses alignment.json.
    """
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.5, 5.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
        WORKER_MAX_ATTEMPTS=2,
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("handoff.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    runner1 = build_worker_runner(
        settings,
        worker_id="wrk_handoff_1",
        abandoned_timeout=30.0,
        recipe_generation_service=None,
    )
    # 1. run_until_idle processes the job once and exits cleanly without spinning
    assert runner1.run_until_idle(max_iterations=10) == 1

    db_job = container.job_repo.get_by_id(jid)
    assert db_job is not None
    assert db_job.status == JobStatus.PROCESSING
    assert db_job.stage == JobStage.GENERATING_RECIPE
    assert db_job.progress == 92
    assert db_job.recipe_id is None
    assert db_job.worker_id is None
    assert db_job.heartbeat_at is None
    assert db_job.attempt_count == 1

    # 2. Even 10 minutes later, recover_abandoned_jobs does NOT falsely fail or reset a cleanly handed-off job
    future = datetime.now(UTC) + timedelta(minutes=10)
    assert runner1.recover_abandoned_jobs(reference_time=future) == []
    still_parked = container.job_repo.get_by_id(jid)
    assert still_parked is not None
    assert still_parked.status == JobStatus.PROCESSING
    assert still_parked.stage == JobStage.GENERATING_RECIPE
    assert still_parked.progress == 92
    assert still_parked.attempt_count == 1

    # 3. Simulate a job handed off at stage='aligning' (e.g. from a Task 08 worker before restart) ->
    #    subsequent Task 09 worker atomically resumes it without burning extra attempts
    container.storage.delete(alignment_key(vid))
    container.job_repo.advance_stage_and_release_lease(
        jid,
        worker_id=None,
        next_stage=JobStage.ALIGNING,
        progress=85,
    )
    runner2 = build_worker_runner(
        settings,
        worker_id="wrk_handoff_2",
        abandoned_timeout=30.0,
        recipe_generation_service=None,
    )
    resumed = runner2.run_once()
    assert resumed is not None and resumed.outcome == "stage_advanced"
    after_resume = container.job_repo.get_by_id(jid)
    assert after_resume is not None
    assert after_resume.stage == JobStage.GENERATING_RECIPE
    assert after_resume.progress == 92
    assert after_resume.worker_id is None
    assert after_resume.heartbeat_at is None
    assert after_resume.attempt_count == 1

    # 4. Subsequent worker supporting JobStage.GENERATING_RECIPE can atomically claim the parked job (never stuck indefinitely)
    claimed_downstream = container.job_repo.claim_next_queued_job(
        worker_id="wrk_crashed_at_gen",
        max_attempts=2,
        now_iso=(datetime.now(UTC) - timedelta(seconds=60)).isoformat(),
        resumable_stages=(JobStage.GENERATING_RECIPE,),
    )
    assert claimed_downstream is not None
    assert claimed_downstream.job_id == jid
    assert claimed_downstream.stage == JobStage.GENERATING_RECIPE
    assert claimed_downstream.worker_id == "wrk_crashed_at_gen"
    assert claimed_downstream.heartbeat_at is not None

    # 5. If that worker crashes while holding the lease at generating_recipe, recover_abandoned_jobs recovers it
    #    without excessive delay, and the restarted worker reuses alignment.json with 0 duplicate alignment calls!
    class _ExplodingAlignmentService:
        def align(self, **_kwargs: Any) -> AlignmentDocument:
            raise AssertionError("Restart after crash at generating_recipe must reuse alignment.json")

    runner3 = build_worker_runner(
        settings,
        worker_id="wrk_handoff_3",
        abandoned_timeout=30.0,
        alignment_service=_ExplodingAlignmentService(),  # type: ignore[arg-type]
        recipe_generation_service=None,
    )
    recovered_run = runner3.run_once()
    assert recovered_run is not None and recovered_run.outcome == "stage_advanced"
    final_job = container.job_repo.get_by_id(jid)
    assert final_job is not None
    assert final_job.status == JobStatus.PROCESSING
    assert final_job.stage == JobStage.GENERATING_RECIPE
    assert final_job.progress == 92
    assert final_job.recipe_id is None
    assert final_job.worker_id is None
