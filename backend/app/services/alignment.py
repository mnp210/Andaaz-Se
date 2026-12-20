"""Deterministic speech-to-visual alignment engine and VideoStorage persistence."""

from dataclasses import dataclass
from datetime import UTC, datetime
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Protocol

from pydantic import ValidationError

from app.config import Settings
from app.errors import StorageError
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
from app.schemas.transcript import TranscriptDocument, TranscriptSegment
from app.schemas.visual_analysis import VisualAnalysisDocument, VisualObservation
from app.services.storage import VideoStorage
from app.services.storage_keys import (
    InvalidStorageKeyError,
    alignment_key,
    transcript_key,
    visual_analysis_key,
)

logger = logging.getLogger(__name__)

ALIGNMENT_ALGORITHM_VERSION = "1.0"

_TOKEN_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F]+")

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "of",
        "on",
        "or",
        "the",
        "to",
        "with",
        # Common Hindi/Hinglish function words
        "ab",
        "aur",
        "bhi",
        "ek",
        "hai",
        "hain",
        "hum",
        "is",
        "isme",
        "ka",
        "ke",
        "ki",
        "ko",
        "me",
        "mein",
        "par",
        "pe",
        "phir",
        "se",
        "thoda",
        "thodi",
        "to",
        "ye",
        "yeh",
    }
)

# Transparent, deterministic Hinglish/Hindi <-> English cooking term expansion map.
# Never translates or alters transcript text; only enriches token matching for alignment scoring.
_COOKING_LEXICON: dict[str, tuple[str, ...]] = {
    "aloo": ("potato", "potatoes", "aloo"),
    "alu": ("potato", "potatoes", "aloo"),
    "आलू": ("potato", "potatoes", "aloo"),
    "jeera": ("cumin", "jeera"),
    "जीरा": ("cumin", "jeera"),
    "haldi": ("turmeric", "yellow", "spice", "haldi"),
    "हल्दी": ("turmeric", "yellow", "spice", "haldi"),
    "kadhai": ("kadhai", "kadai", "pan", "wok"),
    "kadai": ("kadhai", "kadai", "pan", "wok"),
    "कढ़ाई": ("kadhai", "kadai", "pan", "wok"),
    "कड़ाही": ("kadhai", "kadai", "pan", "wok"),
    "ghee": ("ghee", "oil"),
    "घी": ("ghee", "oil"),
    "tel": ("oil", "ghee"),
    "तेल": ("oil", "ghee"),
    "namak": ("salt", "namak"),
    "नमक": ("salt", "namak"),
    "mirch": ("chili", "chilli", "pepper", "spice"),
    "मिर्च": ("chili", "chilli", "pepper", "spice"),
    "dhaniya": ("coriander", "cilantro", "herbs", "leaves"),
    "धनिया": ("coriander", "cilantro", "herbs", "leaves"),
    "masala": ("spice", "spices", "masala"),
    "मसाला": ("spice", "spices", "masala"),
    "pyaz": ("onion", "onions"),
    "pyaaz": ("onion", "onions"),
    "प्याज": ("onion", "onions"),
    "tamatar": ("tomato", "tomatoes"),
    "टमाटर": ("tomato", "tomatoes"),
    "adrak": ("ginger",),
    "अदरक": ("ginger",),
    "lahsun": ("garlic",),
    "लहसुन": ("garlic",),
    "dal": ("lentil", "lentils", "dal"),
    "दाल": ("lentil", "lentils", "dal"),
    "chammach": ("spoon", "spatula"),
    "चम्मच": ("spoon", "spatula"),
    "chaku": ("knife",),
    "tawa": ("pan", "tawa", "griddle"),
    "kaat": ("chop", "chopping", "dice", "diced"),
    "kaato": ("chop", "chopping", "dice", "diced"),
    "काट": ("chop", "chopping", "dice", "diced"),
    "daal": ("add", "adding"),
    "dalo": ("add", "adding"),
    "daalo": ("add", "adding"),
    "डाल": ("add", "adding"),
    "डालो": ("add", "adding"),
    "chala": ("stir", "stirring", "mix", "mixing"),
    "chalao": ("stir", "stirring", "mix", "mixing"),
    "chalate": ("stir", "stirring", "mix", "mixing"),
    "hilao": ("stir", "stirring", "mix", "mixing"),
    "चला": ("stir", "stirring", "mix", "mixing"),
    "चलाओ": ("stir", "stirring", "mix", "mixing"),
    "bhoon": ("fry", "frying", "roast", "saute"),
    "bhun": ("fry", "frying", "roast", "saute"),
    "tal": ("fry", "frying"),
    "talo": ("fry", "frying"),
    "भून": ("fry", "frying", "roast", "saute"),
    "paka": ("cook", "cooking", "simmer"),
    "pakao": ("cook", "cooking", "simmer"),
    "पका": ("cook", "cooking", "simmer"),
    "पकाओ": ("cook", "cooking", "simmer"),
    "garam": ("heat", "heating", "warm", "hot"),
    "गरम": ("heat", "heating", "warm", "hot"),
    "ubal": ("boil", "boiled", "boiling"),
    "उबाल": ("boil", "boiled", "boiling"),
}


class AlignmentError(Exception):
    """Structured base error for speech-to-visual alignment failures."""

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


class AlignmentInputMissingError(AlignmentError):
    """Raised when required transcript or visual-analysis input artifacts are missing."""

    def __init__(
        self,
        public_message: str = "Required transcript or visual-analysis artifact is missing for alignment.",
    ) -> None:
        super().__init__(
            public_message,
            error_code="ALIGNMENT_INPUT_MISSING",
            retryable=False,
        )


class AlignmentMalformedOutputError(AlignmentError):
    """Raised when an alignment artifact fails schema, UTF-8, or source-reference validation."""

    def __init__(
        self,
        public_message: str = "Alignment artifact failed validation.",
    ) -> None:
        super().__init__(
            public_message,
            error_code="ALIGNMENT_MALFORMED_OUTPUT",
            retryable=False,
        )


class AlignmentUnavailableError(AlignmentError):
    """Raised for transient/recoverable failures during alignment processing."""

    def __init__(
        self,
        public_message: str = "Alignment stage encountered a temporary error.",
    ) -> None:
        super().__init__(
            public_message,
            error_code="ALIGNMENT_UNAVAILABLE",
            retryable=True,
        )


@dataclass(frozen=True, slots=True)
class AlignmentConfig:
    """Transparent, configurable scoring and threshold parameters for deterministic alignment."""

    proximity_window_seconds: float = 5.0
    temporal_weight: float = 0.70
    semantic_weight: float = 0.30
    min_alignment_score: float = 0.20
    uncertainty_threshold: float = 0.55
    max_matches_per_segment: int = 3
    tie_ambiguity_margin: float = 0.05

    def __post_init__(self) -> None:
        if self.proximity_window_seconds < 0.0:
            raise ValueError("proximity_window_seconds must be >= 0.0.")
        if not (0.0 <= self.temporal_weight <= 1.0 and 0.0 <= self.semantic_weight <= 1.0):
            raise ValueError("temporal_weight and semantic_weight must be between 0.0 and 1.0.")
        if abs((self.temporal_weight + self.semantic_weight) - 1.0) > 1e-6:
            raise ValueError("temporal_weight + semantic_weight must equal 1.0.")
        if not (0.0 <= self.min_alignment_score <= 1.0):
            raise ValueError("min_alignment_score must be between 0.0 and 1.0.")
        if not (0.0 <= self.uncertainty_threshold <= 1.0):
            raise ValueError("uncertainty_threshold must be between 0.0 and 1.0.")
        if self.max_matches_per_segment < 1:
            raise ValueError("max_matches_per_segment must be >= 1.")


def _normalize_token(raw: str) -> str:
    token = raw.lower().strip()
    if len(token) > 4 and token.endswith("ing"):
        return token[:-3]
    if len(token) > 3 and token.endswith("ed"):
        return token[:-2]
    if len(token) > 3 and token.endswith("es"):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _extract_tokens(text: str, *, expand_lexicon: bool = False) -> set[str]:
    tokens: set[str] = set()
    for match in _TOKEN_RE.findall(text.lower()):
        if match in _STOPWORDS or len(match) <= 1:
            continue
        tokens.add(match)
        stemmed = _normalize_token(match)
        if len(stemmed) > 1 and stemmed not in _STOPWORDS:
            tokens.add(stemmed)
        if expand_lexicon and match in _COOKING_LEXICON:
            for alias in _COOKING_LEXICON[match]:
                tokens.add(alias)
                tokens.add(_normalize_token(alias))
    return tokens


def _extract_visual_tokens(obs: VisualObservation) -> set[str]:
    parts = [
        obs.action.replace("_", " "),
        obs.description,
        *obs.visible_ingredients,
        *obs.visible_utensils,
    ]
    return _extract_tokens(" ".join(parts), expand_lexicon=True)


def _compute_segment_speech_confidence(
    segment: TranscriptSegment,
    transcript: TranscriptDocument,
) -> float | None:
    """Compute mean pronunciation confidence for a segment without inventing missing values."""
    confidences: list[float] = []
    items = transcript.items

    if (
        segment.item_start_index is not None
        and segment.item_end_index is not None
        and segment.item_start_index <= segment.item_end_index < len(items)
    ):
        candidates = items[segment.item_start_index : segment.item_end_index + 1]
    else:
        candidates = [
            item
            for item in items
            if item.item_type == "pronunciation"
            and item.start_time is not None
            and item.end_time is not None
            and item.start_time <= segment.end_time
            and item.end_time >= segment.start_time
        ]

    for item in candidates:
        if item.item_type == "pronunciation" and item.confidence is not None:
            confidences.append(item.confidence)

    if not confidences:
        return None
    return round(sum(confidences) / len(confidences), 4)


def _compute_temporal_relation(
    seg_start: float,
    seg_end: float,
    obs_start: float,
    obs_end: float,
    *,
    proximity_window_seconds: float,
) -> tuple[str, float, float, float] | None:
    """Return (match_type, overlap_seconds, temporal_gap_seconds, temporal_score) or None if out of range."""
    seg_len = max(0.0, seg_end - seg_start)
    obs_len = max(0.0, obs_end - obs_start)

    # Overlapping intervals (including exact boundary or single-frame point-in-interval)
    if seg_start <= obs_end and obs_start <= seg_end:
        overlap_seconds = round(max(0.0, min(seg_end, obs_end) - max(seg_start, obs_start)), 4)
        if seg_len == 0.0 or obs_len == 0.0:
            # Point observation (e.g., single frame timestamp) inside segment or exact point match
            return ("exact_overlap", overlap_seconds, 0.0, 1.0)

        union_len = max(seg_end, obs_end) - min(seg_start, obs_start)
        iou = overlap_seconds / union_len if union_len > 0.0 else 0.0
        containment = overlap_seconds / min(seg_len, obs_len)
        temporal_score = round(min(1.0, max(0.0, 0.5 * iou + 0.5 * containment)), 4)

        is_exact = (
            (seg_start <= obs_start and obs_end <= seg_end)
            or (obs_start <= seg_start and seg_end <= obs_end)
            or iou >= 0.8
        )
        match_type = "exact_overlap" if is_exact else "partial_overlap"
        return (match_type, overlap_seconds, 0.0, temporal_score)

    # Non-overlapping: check temporal proximity window
    gap_seconds = round(max(obs_start - seg_end, seg_start - obs_end), 4)
    if proximity_window_seconds <= 0.0 or gap_seconds > proximity_window_seconds:
        return None

    # Linear proximity decay capped at 0.60 so proximity never outranks strong temporal overlap
    proximity_ratio = max(0.0, 1.0 - (gap_seconds / proximity_window_seconds))
    temporal_score = round(0.60 * proximity_ratio, 4)
    return ("temporal_proximity", 0.0, gap_seconds, temporal_score)


def _compute_semantic_score(
    speech_tokens: set[str],
    visual_tokens: set[str],
) -> float:
    if not speech_tokens or not visual_tokens:
        return 0.0
    shared = speech_tokens.intersection(visual_tokens)
    if not shared:
        return 0.0
    denom = max(1, min(len(speech_tokens), len(visual_tokens)))
    return round(min(1.0, len(shared) / denom), 4)


class SpeechVisualAlignmentService(Protocol):
    """Interface for aligning a TranscriptDocument with a VisualAnalysisDocument."""

    def align(
        self,
        *,
        transcript: TranscriptDocument,
        visual_analysis: VisualAnalysisDocument,
    ) -> AlignmentDocument:
        """Return a validated AlignmentDocument preserving original video timestamps."""


class DeterministicAlignmentService:
    """Deterministic speech-to-visual alignment using temporal overlap, proximity, and semantic relevance."""

    def __init__(self, config: AlignmentConfig | None = None) -> None:
        self._config = config or AlignmentConfig()

    @classmethod
    def from_settings(cls, settings: Settings) -> "DeterministicAlignmentService":
        return cls(
            AlignmentConfig(
                proximity_window_seconds=settings.ALIGNMENT_PROXIMITY_WINDOW_SECONDS,
                temporal_weight=settings.ALIGNMENT_TEMPORAL_WEIGHT,
                semantic_weight=settings.ALIGNMENT_SEMANTIC_WEIGHT,
                min_alignment_score=settings.ALIGNMENT_MIN_SCORE,
                uncertainty_threshold=settings.ALIGNMENT_UNCERTAINTY_THRESHOLD,
                max_matches_per_segment=settings.ALIGNMENT_MAX_MATCHES_PER_SEGMENT,
            )
        )

    @property
    def config(self) -> AlignmentConfig:
        return self._config

    def align(
        self,
        *,
        transcript: TranscriptDocument,
        visual_analysis: VisualAnalysisDocument,
    ) -> AlignmentDocument:
        if transcript.video_id != visual_analysis.video_id:
            raise AlignmentMalformedOutputError(
                "Transcript and visual analysis belong to different videos."
            )

        video_id = transcript.video_id
        cfg = self._config
        warnings: list[str] = []

        ordered_segments = sorted(
            transcript.segments,
            key=lambda seg: (seg.start_time, seg.end_time, seg.segment_index),
        )
        ordered_observations = sorted(
            visual_analysis.observations,
            key=lambda obs: (obs.start_time, obs.end_time, obs.observation_id),
        )

        if not ordered_segments:
            warnings.append(
                "EMPTY_TRANSCRIPT: No transcript segments available for speech-to-visual alignment."
            )
        if not ordered_observations:
            warnings.append(
                "EMPTY_VISUAL_ANALYSIS: No visual observations available for speech-to-visual alignment."
            )

        visual_token_cache = {
            obs.observation_id: _extract_visual_tokens(obs)
            for obs in ordered_observations
        }

        aligned_segments: list[AlignedSegmentEntry] = []
        unmatched_segments: list[UnmatchedTranscriptSegment] = []
        matched_observation_ids: set[str] = set()

        for segment in ordered_segments:
            speech_conf = _compute_segment_speech_confidence(segment, transcript)
            speech_tokens = _extract_tokens(segment.text, expand_lexicon=True)

            scored_candidates: list[tuple[tuple[float, float, float, float, float, str], AlignedVisualMatch]] = []

            for obs in ordered_observations:
                temporal = _compute_temporal_relation(
                    segment.start_time,
                    segment.end_time,
                    obs.start_time,
                    obs.end_time,
                    proximity_window_seconds=cfg.proximity_window_seconds,
                )
                if temporal is None:
                    continue

                match_type, overlap_sec, gap_sec, temporal_score = temporal
                semantic_score = _compute_semantic_score(
                    speech_tokens,
                    visual_token_cache[obs.observation_id],
                )
                combined_score = round(
                    min(
                        1.0,
                        max(
                            0.0,
                            cfg.temporal_weight * temporal_score
                            + cfg.semantic_weight * semantic_score,
                        ),
                    ),
                    4,
                )

                if combined_score < cfg.min_alignment_score:
                    continue

                match_reasons: list[str] = []
                if combined_score < cfg.uncertainty_threshold:
                    match_reasons.append("LOW_ALIGNMENT_SCORE")
                if match_type == "temporal_proximity":
                    match_reasons.append("PROXIMITY_ONLY_NO_OVERLAP")
                if semantic_score == 0.0:
                    match_reasons.append("NO_SEMANTIC_OVERLAP")

                evidence = [
                    AlignmentEvidenceFrame(timestamp=ev.timestamp, frame_key=ev.frame_key)
                    for ev in sorted(
                        obs.evidence_frames,
                        key=lambda item: (item.timestamp, item.frame_key),
                    )
                ]

                match_obj = AlignedVisualMatch(
                    observation_id=obs.observation_id,
                    observation_start_time=obs.start_time,
                    observation_end_time=obs.end_time,
                    match_type=match_type,  # type: ignore[arg-type]
                    overlap_seconds=overlap_sec,
                    temporal_gap_seconds=gap_sec,
                    temporal_score=temporal_score,
                    semantic_score=semantic_score,
                    combined_score=combined_score,
                    visual_confidence=obs.visual_confidence,
                    evidence_frames=evidence,
                    is_uncertain=bool(match_reasons),
                    uncertainty_reasons=match_reasons,
                )

                # Deterministic ranking key (lower tuple sorts first)
                sort_key = (
                    -combined_score,
                    -temporal_score,
                    -semantic_score,
                    gap_sec,
                    obs.start_time,
                    obs.observation_id,
                )
                scored_candidates.append((sort_key, match_obj))

            scored_candidates.sort(key=lambda pair: pair[0])
            top_matches = [pair[1] for pair in scored_candidates[: cfg.max_matches_per_segment]]

            if not top_matches:
                reason = (
                    "NO_VISUAL_OBSERVATIONS_AVAILABLE"
                    if not ordered_observations
                    else "NO_VISUAL_OBSERVATION_WITHIN_WINDOW_OR_THRESHOLD"
                )
                unmatched_segments.append(
                    UnmatchedTranscriptSegment(
                        segment_index=segment.segment_index,
                        start_time=segment.start_time,
                        end_time=segment.end_time,
                        speech_confidence=speech_conf,
                        reason=reason,
                    )
                )
                continue

            for match in top_matches:
                matched_observation_ids.add(match.observation_id)

            primary = top_matches[0]
            seg_reasons = list(primary.uncertainty_reasons)
            if (
                len(top_matches) >= 2
                and (primary.combined_score - top_matches[1].combined_score)
                <= cfg.tie_ambiguity_margin
            ):
                if "AMBIGUOUS_CANDIDATE_TIE" not in seg_reasons:
                    seg_reasons.append("AMBIGUOUS_CANDIDATE_TIE")

            # Deduplicate evidence frames from matched observations on original video timeline
            unique_frames: dict[str, AlignmentEvidenceFrame] = {}
            for match in top_matches:
                for ev in match.evidence_frames:
                    unique_frames.setdefault(ev.frame_key, ev)
            ordered_evidence = sorted(
                unique_frames.values(),
                key=lambda item: (item.timestamp, item.frame_key),
            )

            aligned_segments.append(
                AlignedSegmentEntry(
                    alignment_id=f"aln_{len(aligned_segments) + 1:03d}",
                    segment_index=segment.segment_index,
                    start_time=segment.start_time,
                    end_time=segment.end_time,
                    alignment_score=primary.combined_score,
                    speech_confidence=speech_conf,
                    visual_confidence=primary.visual_confidence,
                    # Deterministic weighted heuristic is NOT a calibrated probability; leave null.
                    alignment_confidence=None,
                    matched_observations=top_matches,
                    evidence_frames=ordered_evidence,
                    is_uncertain=bool(seg_reasons),
                    uncertainty_reasons=seg_reasons,
                )
            )

        unmatched_observations: list[UnmatchedVisualObservation] = []
        for obs in ordered_observations:
            if obs.observation_id in matched_observation_ids:
                continue
            reason = (
                "NO_TRANSCRIPT_SEGMENTS_AVAILABLE"
                if not ordered_segments
                else "NO_MATCHING_TRANSCRIPT_SEGMENT"
            )
            unmatched_observations.append(
                UnmatchedVisualObservation(
                    observation_id=obs.observation_id,
                    start_time=obs.start_time,
                    end_time=obs.end_time,
                    visual_confidence=obs.visual_confidence,
                    evidence_frames=[
                        AlignmentEvidenceFrame(timestamp=ev.timestamp, frame_key=ev.frame_key)
                        for ev in sorted(
                            obs.evidence_frames,
                            key=lambda item: (item.timestamp, item.frame_key),
                        )
                    ],
                    reason=reason,
                )
            )

        if unmatched_segments:
            warnings.append(
                f"UNMATCHED_TRANSCRIPT_SEGMENTS: {len(unmatched_segments)} transcript segment(s) had no confident visual match."
            )
        if unmatched_observations:
            warnings.append(
                f"UNMATCHED_VISUAL_OBSERVATIONS: {len(unmatched_observations)} visual observation(s) were not matched to speech."
            )

        metadata = AlignmentMetadata(
            algorithm_version=ALIGNMENT_ALGORITHM_VERSION,
            proximity_window_seconds=cfg.proximity_window_seconds,
            temporal_weight=cfg.temporal_weight,
            semantic_weight=cfg.semantic_weight,
            min_alignment_score=cfg.min_alignment_score,
            uncertainty_threshold=cfg.uncertainty_threshold,
            max_matches_per_segment=cfg.max_matches_per_segment,
            transcript_segment_count=len(ordered_segments),
            visual_observation_count=len(ordered_observations),
            matched_segment_count=len(aligned_segments),
            unmatched_segment_count=len(unmatched_segments),
            unmatched_observation_count=len(unmatched_observations),
        )

        document = AlignmentDocument(
            video_id=video_id,
            transcript_key=transcript_key(video_id),
            visual_analysis_key=visual_analysis_key(video_id),
            created_at=datetime.now(UTC).isoformat(),
            metadata=metadata,
            aligned_segments=aligned_segments,
            unmatched_transcript_segments=unmatched_segments,
            unmatched_visual_observations=unmatched_observations,
            warnings=warnings,
        )
        return validate_alignment_against_sources(document, transcript, visual_analysis)


def load_alignment(
    storage: VideoStorage,
    video_id: str,
) -> AlignmentDocument | None:
    """Read and validate videos/{video_id}/alignment.json through VideoStorage, if present."""
    try:
        key = alignment_key(video_id)
    except InvalidStorageKeyError:
        return None
    if not storage.exists(key):
        return None
    try:
        with storage.local_copy(key) as local_path:
            raw_text = local_path.read_text(encoding="utf-8")
        return AlignmentDocument.model_validate_json(raw_text)
    except (ValidationError, UnicodeDecodeError) as exc:
        raise AlignmentMalformedOutputError(
            "Stored alignment artifact failed schema validation."
        ) from exc


def store_and_verify_alignment(
    storage: VideoStorage,
    document: AlignmentDocument,
    *,
    temp_dir: str | Path | None = None,
) -> str:
    """Persist a validated AlignmentDocument via VideoStorage and verify readback."""
    validated = AlignmentDocument.model_validate(document.model_dump(mode="python"))
    target_key = alignment_key(validated.video_id)

    fd, tmp_name = tempfile.mkstemp(
        prefix="andaaz_alignment_",
        suffix=".json",
        dir=str(temp_dir) if temp_dir else None,
    )
    tmp_path = Path(tmp_name)
    uploaded = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(validated.model_dump_json(indent=2))

        storage.put_file(target_key, tmp_path, content_type="application/json")
        uploaded = True

        verified = load_alignment(storage, validated.video_id)
        if verified is None or verified.video_id != validated.video_id:
            raise AlignmentMalformedOutputError(
                "Persisted alignment artifact could not be verified after upload."
            )
        return target_key
    except Exception:
        if uploaded:
            try:
                storage.delete(target_key)
            except StorageError:
                logger.warning("Best-effort cleanup of unverified alignment artifact failed.")
        raise
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Failed to remove temporary alignment staging file.")
