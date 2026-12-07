"""Provider-neutral transcript events. Payloads contain text metadata, never audio."""

from copy import deepcopy
import math

from .ede.contracts import arr, obj, validate


SCHEMA_VERSION = "guided.turn.v1"


def parent_memory_command(turn):
    if turn.get('speaker') != 'PARENT' or turn.get('transcript_status') not in ('FINAL','CORRECTED'):
        return False
    words = ' '.join(turn.get('text','').casefold().strip().strip(' .!?').split())
    return words in {'remember that', '기억해', '기억해 줘', '기억해줘'}


IDENTIFIER = {"type": "string", "minLength": 1, "maxLength": 100}
TIME = {"type": "integer", "minimum": 0, "maximum": 86_400_000}
CONFIDENCE = {"type": ["number", "null"], "minimum": 0, "maximum": 1}
WORD = obj(text={"type": "string", "minLength": 1, "maxLength": 200},
           start_ms=TIME, end_ms=TIME, confidence=CONFIDENCE)
EVENT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Guided transcript event v1",
    **obj(
        schema_version={"const": SCHEMA_VERSION},
        session_id=IDENTIFIER,
        event_id=IDENTIFIER,
        event_type={"enum": ["TRANSCRIPT_PARTIAL", "TRANSCRIPT_FINAL", "TRANSCRIPT_CORRECTED", "SPEAKER_REASSIGNED", "TRANSCRIPT_RETRACTED"]},
        turn_id=IDENTIFIER,
        transcript_version={"type": "integer", "minimum": 1, "maximum": 10000},
        text={"type": "string", "minLength": 1, "maxLength": 4000},
        speaker={"enum": ["PARENT", "CHILD", "UNKNOWN", "OTHER"]},
        speaker_id={"type": ["string", "null"], "minLength": 1, "maxLength": 100},
        role_source={"enum": ["MANUAL_INPUT", "PROVIDER", "PARENT_CORRECTION", "UNASSIGNED"]},
        source=IDENTIFIER,
        input_kind={"enum": ["SYNTHETIC_TEXT", "ADULT_AUDIO"]},
        timing_source={"enum": ["CLIENT_AUDIO", "SERVER_ESTIMATE", "SYNTHETIC", "STREAM_SAMPLE_CLOCK"]},
        start_ms=TIME,
        end_ms=TIME,
        asr_confidence=CONFIDENCE,
        speaker_confidence=CONFIDENCE,
        overlap_ms={"type": ["integer", "null"], "minimum": 0, "maximum": 86_400_000},
        word_timings={**arr(WORD), "maxItems": 1000},
    ),
}


def validate_event(payload, session_id, previous=None):
    """Validate the full update before changing state, including revision transitions."""
    validate(payload, EVENT_SCHEMA)
    if payload["session_id"] != session_id:
        raise ValueError("The event belongs to another session.")
    if not payload["text"].strip() or payload["start_ms"] > payload["end_ms"]:
        raise ValueError("Provide text and an ordered audio time range.")
    for confidence in (payload["asr_confidence"], payload["speaker_confidence"]):
        if confidence is not None and not math.isfinite(confidence):
            raise ValueError("Confidence must be finite.")
    if payload["speaker"] != "UNKNOWN" and payload["role_source"] == "UNASSIGNED":
        raise ValueError("A known role needs an attribution source.")
    if payload["role_source"] == "PROVIDER" and payload["speaker"] != "UNKNOWN" and not payload["speaker_id"]:
        raise ValueError("Provider roles need a session-scoped speaker ID.")
    if payload["overlap_ms"] is not None and payload["overlap_ms"] > payload["end_ms"] - payload["start_ms"]:
        raise ValueError("Overlap cannot exceed the turn duration.")
    for word in payload["word_timings"]:
        if not payload["start_ms"] <= word["start_ms"] <= word["end_ms"] <= payload["end_ms"]:
            raise ValueError("Word times must be within the turn.")
        if word["confidence"] is not None and not math.isfinite(word["confidence"]):
            raise ValueError("Word confidence must be finite.")
    expected = previous["transcript_version"] + 1 if previous else 1
    if payload["transcript_version"] != expected:
        raise ValueError("The transcript revision is stale or skips a revision.")
    correction = payload["event_type"] in ("TRANSCRIPT_CORRECTED", "SPEAKER_REASSIGNED")
    if correction and not previous:
        raise ValueError("A correction needs an existing turn.")
    if payload["event_type"] == "TRANSCRIPT_RETRACTED" and (
            not previous or previous["transcript_status"] != "PARTIAL"):
        raise ValueError("Only an unfinished transcript can be withdrawn.")
    if previous and previous["transcript_status"] != "PARTIAL" and not correction:
        raise ValueError("A completed turn can only be changed by an explicit correction.")
    if payload["event_type"] == "SPEAKER_REASSIGNED" and (
            previous["transcript_status"] == "PARTIAL" or payload["text"] != previous["text"]):
        raise ValueError("Reassign a completed turn without changing its transcript.")
    return deepcopy(payload)


def event_from_turn(session_id, turn, **updates):
    """Build a versioned correction while preserving timing and uncertainty metadata."""
    event = {key: deepcopy(turn.get(key)) for key in EVENT_SCHEMA["properties"]}
    event.update(schema_version=SCHEMA_VERSION, session_id=session_id,
                 transcript_version=turn["transcript_version"] + 1)
    event.update(updates)
    return event
