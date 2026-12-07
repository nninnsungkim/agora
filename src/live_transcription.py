"""Incremental PCM decoding into provider-neutral transcript revisions."""

from hashlib import sha256
from time import monotonic
from uuid import uuid4
import json

from .guided_events import SCHEMA_VERSION


SAMPLE_RATE = 16000
MAX_CHUNK_BYTES = SAMPLE_RATE * 2
MAX_STREAM_MS = 15 * 60_000
IDLE_SECONDS = 30


def transcribe_voice_note(provider, audio, *, seconds=60, language=None):
    from .xai_speech import _pcm
    from .speakers import SessionSpeakers
    pcm, duration = _pcm(audio)
    capture = None
    try:
        if duration > seconds:
            raise ValueError('The recording is too long for this note.')
        settings = {'language':language} if language else {}
        capture = provider.open_capture('note-'+uuid4().hex, uuid4().hex, 'PARENT', 0,
                                       SessionSpeakers(), duration_limit=duration, **settings)
        events = []
        for start in range(0,len(pcm),MAX_CHUNK_BYTES):
            chunk = pcm[start:start+MAX_CHUNK_BYTES]
            try:
                events.extend(capture.accept(chunk))
            finally:
                chunk[:] = b'\0'*len(chunk)
        events.extend(capture.finish())
        latest = {e['turn_id']:e for e in events if e['event_type'] in ('TRANSCRIPT_FINAL','TRANSCRIPT_CORRECTED')}
        return dict(text=' '.join(e['text'] for e in latest.values()),asr_confidence=None,source=provider.mode)
    finally:
        pcm[:] = b'\0'*len(pcm)
        if capture:
            capture.release()


class LiveTranscription:
    clips_final_chunk = False

    def __init__(self, decoder, session_id, stream_id, speaker, start_ms, speakers=None):
        self.decoder = decoder
        self.session_id = session_id
        self.stream_id = stream_id
        self.speaker = speaker
        self.speakers = speakers
        self.start_ms = start_ms
        self.frames = 0
        self.segment_start_ms = start_ms
        self.turn_id = uuid4().hex
        self.revision = 0
        self.text = ""
        self.next_sequence = 0
        self.last_digest = None
        self.last_response = None
        self.last_activity = monotonic()

    def status(self):
        return dict(stream_id=self.stream_id, speaker=self.speaker,
                    audio_origin_ms=self.start_ms,
                    role_source="PROVIDER" if self.speaker == "AUTO" else "MANUAL_INPUT",
                    sample_rate=SAMPLE_RATE, audio_ms=self.frames * 1000 // SAMPLE_RATE,
                    next_sequence=self.next_sequence, current_turn_id=self.turn_id,
                    current_revision=self.revision, idle_timeout_seconds=IDLE_SECONDS,
                    capture_limit_ms=MAX_STREAM_MS)

    def validate_chunk(self, sequence, audio):
        if type(sequence) is not int or not 0 <= sequence <= 10000:
            raise ValueError("Provide a non-negative chunk sequence.")
        if not 0 < len(audio) <= MAX_CHUNK_BYTES or len(audio) % 2:
            raise ValueError("Send at most one second of mono 16-bit PCM per chunk.")
        digest = sha256(audio).digest()
        if sequence == self.next_sequence - 1:
            if digest != self.last_digest:
                raise ValueError("The repeated chunk contains different audio.")
            return True, digest
        if sequence != self.next_sequence:
            raise ValueError("Audio chunks must arrive in order.")
        if not self.clips_final_chunk and (self.frames + len(audio) // 2) * 1000 > SAMPLE_RATE * MAX_STREAM_MS:
            raise ValueError("The fifteen-minute development capture limit was reached. Finish this capture.")
        return False, digest

    def accept(self, audio):
        self.last_activity = monotonic()
        self.frames += len(audio) // 2
        final = bool(self.decoder.AcceptWaveform(bytes(audio)))
        result = json.loads(self.decoder.Result() if final else self.decoder.PartialResult())
        return self.to_event(result, final)

    def to_event(self, result, final):
        text = result.get("text" if final else "partial", "").strip()
        if not text:
            return self.retract() if final else None
        if not final and text == self.text:
            return None
        end_ms = self.start_ms + self.frames * 1000 // SAMPLE_RATE
        words = []
        for word in result.get("result" if final else "partial_result", []):
            start = self.start_ms + round(word["start"] * 1000)
            end = self.start_ms + round(word["end"] * 1000)
            words.append(dict(text=word["word"], start_ms=max(self.segment_start_ms, min(end_ms, start)),
                              end_ms=max(self.segment_start_ms, min(end_ms, end)), confidence=word.get("conf")))
        confidences = [word["confidence"] for word in words if word["confidence"] is not None]
        role, speaker_id = self.speaker, None
        if self.speaker == "AUTO":
            role = "UNKNOWN"
            if final:
                identity = self.speakers.identify(result.get("spk"), result.get("spk_frames"))
                role, speaker_id = identity["speaker"], identity["speaker_id"]
                self.speakers.record(self.turn_id, identity)
        role_source = "PROVIDER" if speaker_id else "UNASSIGNED" if role == "UNKNOWN" else "MANUAL_INPUT"
        self.revision += 1
        self.text = text
        event = dict(schema_version=SCHEMA_VERSION, session_id=self.session_id,
            event_id=f"{self.stream_id}:{self.turn_id}:{self.revision}",
            event_type="TRANSCRIPT_FINAL" if final else "TRANSCRIPT_PARTIAL",
            turn_id=self.turn_id, transcript_version=self.revision, text=text,
            speaker=role, speaker_id=speaker_id, role_source=role_source,
            source=result.get('source',getattr(self.decoder,'source','VOSK_LOCAL_STREAM_EN_US')),
            input_kind="ADULT_AUDIO", timing_source="STREAM_SAMPLE_CLOCK",
            start_ms=words[0]["start_ms"] if words else self.segment_start_ms,
            end_ms=words[-1]["end_ms"] if words else end_ms,
            asr_confidence=result.get('asr_confidence',sum(confidences) / len(confidences) if confidences else None),
            speaker_confidence=None, overlap_ms=None, word_timings=words)
        if final:
            self.next_turn(end_ms)
        return event

    def next_turn(self, start_ms):
        self.segment_start_ms = start_ms
        self.turn_id = uuid4().hex
        self.revision = 0
        self.text = ""

    def retract(self):
        if not self.revision:
            self.next_turn(self.start_ms + self.frames * 1000 // SAMPLE_RATE)
            return None
        event = dict(schema_version=SCHEMA_VERSION, session_id=self.session_id,
            event_id=f"{self.stream_id}:{self.turn_id}:withdrawn", event_type="TRANSCRIPT_RETRACTED",
            turn_id=self.turn_id, transcript_version=self.revision + 1, text=self.text,
            speaker="UNKNOWN" if self.speaker == "AUTO" else self.speaker, speaker_id=None,
            role_source="UNASSIGNED" if self.speaker in ("UNKNOWN", "AUTO") else "MANUAL_INPUT",
            source=getattr(self.decoder,'source','VOSK_LOCAL_STREAM_EN_US'), input_kind="ADULT_AUDIO", timing_source="STREAM_SAMPLE_CLOCK",
            start_ms=self.segment_start_ms, end_ms=self.start_ms + self.frames * 1000 // SAMPLE_RATE,
            asr_confidence=None, speaker_confidence=None, overlap_ms=None, word_timings=[])
        self.next_turn(event["end_ms"])
        return event

    def finish(self):
        return self.to_event(json.loads(self.decoder.FinalResult()), True)

    def release(self):
        if hasattr(self.decoder,'release'): self.decoder.release()
        self.decoder = None
        self.last_digest = None
        self.last_response = None
