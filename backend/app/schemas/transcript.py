"""Pydantic v2 schemas for normalized speech transcripts and Amazon Transcribe parsing."""

from datetime import UTC, datetime
import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ConfidenceScore = Annotated[float, Field(ge=0.0, le=1.0)]
TimestampSeconds = Annotated[float, Field(ge=0.0)]


class TranscriptItem(BaseModel):
    """Single word (pronunciation) or punctuation token from a speech transcript.

    Punctuation items remain distinct from spoken words and keep timestamps/confidence null
    when not supplied by the provider. Confidence is never fabricated.
    """

    model_config = ConfigDict(extra="forbid")

    item_type: Literal["pronunciation", "punctuation"]
    content: str = Field(..., min_length=1)
    start_time: TimestampSeconds | None = None
    end_time: TimestampSeconds | None = None
    confidence: ConfidenceScore | None = None
    speaker_label: str | None = None

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Transcript item content must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_timestamps(self) -> "TranscriptItem":
        if (self.start_time is None) != (self.end_time is None):
            raise ValueError(
                "start_time and end_time must either both be present or both be null."
            )
        if (
            self.start_time is not None
            and self.end_time is not None
            and self.end_time < self.start_time
        ):
            raise ValueError("end_time must be greater than or equal to start_time.")
        if self.item_type == "punctuation" and (
            self.start_time is not None or self.end_time is not None
        ):
            raise ValueError("Punctuation items must not invent word-level timestamps.")
        return self


class TranscriptSegment(BaseModel):
    """Utterance or sentence-level transcript segment distinct from word-level items."""

    model_config = ConfigDict(extra="forbid")

    segment_index: Annotated[int, Field(ge=0)]
    text: str = Field(..., min_length=1)
    start_time: TimestampSeconds
    end_time: TimestampSeconds
    speaker_label: str | None = None
    item_start_index: Annotated[int, Field(ge=0)] | None = None
    item_end_index: Annotated[int, Field(ge=0)] | None = None

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Transcript segment text must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_segment_bounds(self) -> "TranscriptSegment":
        if self.end_time < self.start_time:
            raise ValueError("Segment end_time must be >= start_time.")
        if (
            self.item_start_index is not None
            and self.item_end_index is not None
            and self.item_end_index < self.item_start_index
        ):
            raise ValueError("item_end_index must be >= item_start_index.")
        return self


class TranscriptDocument(BaseModel):
    """Normalized internal transcript stored at videos/{video_id}/transcript.json."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    video_id: str = Field(..., min_length=1)
    language_code: str = Field(..., min_length=2)
    transcript_text: str = ""
    is_silent: bool = False
    items: list[TranscriptItem] = Field(default_factory=list)
    segments: list[TranscriptSegment] = Field(default_factory=list)
    provider: Literal["aws_transcribe", "local_whisper", "mock", "none"]
    transcription_job_name: str | None = None
    completed_at: str = Field(..., min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("video_id", "language_code", "completed_at")
    @classmethod
    def strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Required transcript field must not be blank.")
        return stripped


def _parse_optional_timestamp(raw: Any, *, field_name: str) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        val = float(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f"Invalid numeric {field_name} in provider transcript.") from exc
    if not math.isfinite(val) or val < 0.0:
        raise ValueError(f"Out-of-range {field_name} in provider transcript.")
    return round(val, 3)


def _parse_optional_confidence(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        val = float(str(raw).strip())
    except ValueError as exc:
        raise ValueError("Invalid confidence value in provider transcript.") from exc
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        raise ValueError("Confidence value must be between 0.0 and 1.0.")
    return round(val, 4)


def _build_speaker_lookup(results: dict[str, Any]) -> dict[tuple[float, float], str]:
    """Extract (start_time, end_time) -> speaker_label from Amazon Transcribe speaker_labels."""
    lookup: dict[tuple[float, float], str] = {}
    speaker_block = results.get("speaker_labels")
    if not isinstance(speaker_block, dict):
        return lookup
    segments = speaker_block.get("segments")
    if not isinstance(segments, list):
        return lookup

    for seg in segments:
        if not isinstance(seg, dict):
            continue
        seg_speaker = seg.get("speaker_label")
        seg_items = seg.get("items")
        if not isinstance(seg_items, list):
            continue
        for entry in seg_items:
            if not isinstance(entry, dict):
                continue
            label = entry.get("speaker_label") or seg_speaker
            if not label:
                continue
            st = _parse_optional_timestamp(entry.get("start_time"), field_name="start_time")
            et = _parse_optional_timestamp(entry.get("end_time"), field_name="end_time")
            if st is not None and et is not None:
                lookup[(st, et)] = str(label)
    return lookup


def _normalize_audio_segments(
    results: dict[str, Any],
    items: list[TranscriptItem],
) -> list[TranscriptSegment]:
    """Normalize provider audio_segments or group timed items on sentence punctuation."""
    raw_segments = results.get("audio_segments")
    if isinstance(raw_segments, list) and raw_segments:
        normalized: list[TranscriptSegment] = []
        for idx, seg in enumerate(raw_segments):
            if not isinstance(seg, dict):
                raise ValueError("Malformed audio_segments entry in provider transcript.")
            text = str(seg.get("transcript") or "").strip()
            st = _parse_optional_timestamp(seg.get("start_time"), field_name="start_time")
            et = _parse_optional_timestamp(seg.get("end_time"), field_name="end_time")
            if not text or st is None or et is None:
                raise ValueError("Missing text or timestamps in audio_segments entry.")
            item_indices = seg.get("items")
            item_start: int | None = None
            item_end: int | None = None
            speaker = seg.get("speaker_label")
            if isinstance(item_indices, list) and item_indices:
                int_indices = [int(i) for i in item_indices]
                item_start = min(int_indices)
                item_end = max(int_indices)
                if speaker is None and 0 <= item_start < len(items):
                    speaker = items[item_start].speaker_label
            normalized.append(
                TranscriptSegment(
                    segment_index=idx,
                    text=text,
                    start_time=st,
                    end_time=et,
                    speaker_label=str(speaker) if speaker is not None else None,
                    item_start_index=item_start,
                    item_end_index=item_end,
                )
            )
        return normalized

    # Fallback: group consecutive timed items split on sentence punctuation without inventing timestamps.
    sentence_endings = {".", "।", "?", "!"}
    grouped: list[TranscriptSegment] = []
    buf_tokens: list[str] = []
    seg_start_t: float | None = None
    seg_end_t: float | None = None
    seg_speaker: str | None = None
    seg_item_start: int | None = None
    seg_item_end: int | None = None

    def _flush() -> None:
        nonlocal buf_tokens, seg_start_t, seg_end_t, seg_speaker, seg_item_start, seg_item_end
        if buf_tokens and seg_start_t is not None and seg_end_t is not None:
            grouped.append(
                TranscriptSegment(
                    segment_index=len(grouped),
                    text="".join(buf_tokens).strip(),
                    start_time=seg_start_t,
                    end_time=seg_end_t,
                    speaker_label=seg_speaker,
                    item_start_index=seg_item_start,
                    item_end_index=seg_item_end,
                )
            )
        buf_tokens = []
        seg_start_t = None
        seg_end_t = None
        seg_speaker = None
        seg_item_start = None
        seg_item_end = None

    for idx, item in enumerate(items):
        if item.item_type == "punctuation":
            if buf_tokens:
                buf_tokens.append(item.content)
                seg_item_end = idx
            if item.content in sentence_endings:
                _flush()
            continue

        if item.start_time is None or item.end_time is None:
            continue
        if seg_start_t is None:
            seg_start_t = item.start_time
            seg_item_start = idx
            seg_speaker = item.speaker_label
        seg_end_t = item.end_time
        seg_item_end = idx
        if buf_tokens:
            buf_tokens.append(" ")
        buf_tokens.append(item.content)

    _flush()
    return grouped


def normalize_aws_transcribe_output(
    raw_payload: dict[str, Any],
    *,
    video_id: str,
    language_code: str,
    transcription_job_name: str,
    completed_at: str | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> TranscriptDocument:
    """Normalize raw Amazon Transcribe JSON output into a validated TranscriptDocument.

    Preserves original Hindi/Hinglish wording, word-level timestamps, punctuation distinction,
    and provider-supplied speaker labels without inventing missing timestamps or confidences.
    """
    if not isinstance(raw_payload, dict):
        raise ValueError("Amazon Transcribe output must be a JSON object.")

    results = raw_payload.get("results")
    if not isinstance(results, dict):
        raise ValueError("Amazon Transcribe output is missing 'results' object.")

    transcripts_list = results.get("transcripts")
    if not isinstance(transcripts_list, list):
        raise ValueError("Amazon Transcribe output is missing 'results.transcripts' list.")

    transcript_parts: list[str] = []
    for entry in transcripts_list:
        if not isinstance(entry, dict) or "transcript" not in entry:
            raise ValueError("Malformed transcript entry in Amazon Transcribe output.")
        transcript_parts.append(str(entry["transcript"]).strip())
    transcript_text = " ".join(part for part in transcript_parts if part)

    raw_items = results.get("items")
    if raw_items is None:
        raw_items = []
    if not isinstance(raw_items, list):
        raise ValueError("Amazon Transcribe 'results.items' must be a list.")

    speaker_lookup = _build_speaker_lookup(results)
    items: list[TranscriptItem] = []

    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            raise ValueError("Malformed item in Amazon Transcribe 'results.items'.")

        item_type = str(raw_item.get("type") or "").strip().lower()
        if item_type not in {"pronunciation", "punctuation"}:
            raise ValueError(f"Unsupported Amazon Transcribe item type: {item_type!r}")

        alternatives = raw_item.get("alternatives")
        if not isinstance(alternatives, list) or not alternatives or not isinstance(alternatives[0], dict):
            raise ValueError("Amazon Transcribe item is missing primary alternative.")

        primary_alt = alternatives[0]
        content = str(primary_alt.get("content") or "").strip()
        if not content:
            raise ValueError("Amazon Transcribe item has empty content.")

        if item_type == "punctuation":
            items.append(
                TranscriptItem(
                    item_type="punctuation",
                    content=content,
                    start_time=None,
                    end_time=None,
                    confidence=None,
                    speaker_label=None,
                )
            )
            continue

        start_time = _parse_optional_timestamp(
            raw_item.get("start_time"), field_name="start_time"
        )
        end_time = _parse_optional_timestamp(
            raw_item.get("end_time"), field_name="end_time"
        )
        confidence = _parse_optional_confidence(primary_alt.get("confidence"))

        speaker_raw = raw_item.get("speaker_label")
        speaker_label: str | None = str(speaker_raw) if speaker_raw else None
        if speaker_label is None and start_time is not None and end_time is not None:
            speaker_label = speaker_lookup.get((start_time, end_time))

        items.append(
            TranscriptItem(
                item_type="pronunciation",
                content=content,
                start_time=start_time,
                end_time=end_time,
                confidence=confidence,
                speaker_label=speaker_label,
            )
        )

    segments = _normalize_audio_segments(results, items)
    meta: dict[str, Any] = {
        "provider_status": str(raw_payload.get("status") or "COMPLETED"),
    }
    if extra_metadata:
        meta.update(extra_metadata)

    return TranscriptDocument(
        video_id=video_id,
        language_code=language_code,
        transcript_text=transcript_text,
        is_silent=False,
        items=items,
        segments=segments,
        provider="aws_transcribe",
        transcription_job_name=transcription_job_name,
        completed_at=completed_at or datetime.now(UTC).isoformat(),
        metadata=meta,
    )
