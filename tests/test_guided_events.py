from copy import deepcopy
from io import BytesIO
import json
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import wave

from src.guided_events import SCHEMA_VERSION
from src.iphone_experiment import Rehearsal, SpeechUnavailable, create_server
from tests.fixtures.english_rehearsal import EnglishRehearsalReasoner


def event(session_id, **updates):
    payload = dict(schema_version=SCHEMA_VERSION, session_id=session_id, event_id="event-1",
        event_type="TRANSCRIPT_PARTIAL", turn_id="turn-1", transcript_version=1, text="Can you give",
        speaker="UNKNOWN", speaker_id="speaker-1", role_source="UNASSIGNED", source="SYNTHETIC_TEXT",
        input_kind="SYNTHETIC_TEXT", timing_source="SYNTHETIC", start_ms=0, end_ms=0,
        asr_confidence=0.95, speaker_confidence=None, overlap_ms=None, word_timings=[])
    payload.update(updates)
    return payload


class GuidedEventTests(unittest.TestCase):
    def setUp(self):
        self.app = Rehearsal(reasoner=EnglishRehearsalReasoner())
        self.sid = self.app.begin(True, "SYNTHETIC_TEXT")["session_id"]

    def test_partial_final_role_correction_and_duplicate_reuse_one_turn(self):
        first = event(self.sid)
        self.assertEqual(self.app.ingest(self.sid, first)["decision"], "DEFER")
        final = event(self.sid, event_id="event-2", event_type="TRANSCRIPT_FINAL", transcript_version=2,
                      text="Can you give me a hint?")
        self.assertEqual(self.app.ingest(self.sid, final)["decision"], "DEFER")
        reassigned = event(self.sid, event_id="event-3", event_type="SPEAKER_REASSIGNED", transcript_version=3,
                           text=final["text"], speaker="CHILD", role_source="PARENT_CORRECTION")
        shown = self.app.ingest(self.sid, reassigned)
        self.assertEqual(shown["decision"], "SHOW")
        self.assertEqual(len(shown["proposals"]), 2)
        version = self.app.engine.state.version
        self.assertTrue(self.app.ingest(self.sid, reassigned)["duplicate_event"])
        self.assertEqual(self.app.engine.state.version, version)
        self.assertEqual(len(self.app.engine.state.turns), 1)
        self.assertEqual(len(self.app.engine.state.display_history), 1)
        corrected = event(self.sid, event_id="event-4", event_type="TRANSCRIPT_CORRECTED", transcript_version=4,
                          speaker="CHILD", role_source="PARENT_CORRECTION", text="I don't need a hint.")
        self.assertEqual(self.app.ingest(self.sid, corrected)["decision"], "WAIT")
        self.assertTrue(self.app.engine.state.display_history[0]["invalidated"])
        self.assertEqual(len([item for item in self.app.engine.state.events if item.get("event_id")]), 4)

    def test_low_confidence_final_keeps_its_status_and_manual_review_has_no_fake_asr_score(self):
        low = event(self.sid, event_type="TRANSCRIPT_FINAL", speaker="CHILD", role_source="MANUAL_INPUT",
                    text="Can you give me a hint?", asr_confidence=0.2)
        result = self.app.ingest(self.sid, low)
        self.assertEqual(result["decision"], "DEFER")
        self.assertEqual(result["turn"]["transcript_status"], "FINAL")
        self.assertEqual(result["diagnostics"]["context"]["eligible_evidence_turn_ids"], [])
        role_only = dict(low, event_id="role-only", transcript_version=2,
                         event_type="SPEAKER_REASSIGNED", speaker="PARENT", role_source="PARENT_CORRECTION")
        self.assertEqual(self.app.ingest(self.sid, role_only)["decision"], "DEFER")
        result = self.app.correct(self.sid, dict(turn_id="turn-1", speaker="CHILD", text=low["text"], transcript_version=2))
        self.assertEqual(result["decision"], "SHOW")
        self.assertIsNone(result["turn"]["asr_confidence"])
        self.assertTrue(result["turn"]["reliable"])

    def test_invalid_or_stale_updates_are_atomic(self):
        initial = event(self.sid)
        self.app.ingest(self.sid, initial)
        invalid = [
            dict(initial, transcript_version=2),
            dict(initial, event_id="other", transcript_version=4),
            dict(initial, event_id="other", transcript_version=2, session_id="another-session"),
            dict(initial, event_id="other", transcript_version=2, audio="forbidden"),
            dict(initial, event_id="other", transcript_version=2, asr_confidence=float("nan")),
            dict(initial, event_id="other", transcript_version=2, end_ms=-1),
            dict(initial, event_id="other", transcript_version=2, input_kind="ADULT_AUDIO"),
        ]
        for payload in invalid:
            with self.subTest(payload=payload):
                before = deepcopy(self.app.engine.state)
                with self.assertRaises(ValueError):
                    self.app.ingest(self.sid, payload)
                self.assertEqual(self.app.engine.state, before)

    def test_ended_session_clears_text_audio_metadata_and_rejects_late_events(self):
        self.app.ingest(self.sid, event(self.sid))
        self.assertEqual(self.app.control(self.sid, "end"), {"ended": True})
        self.assertIsNone(self.app.engine)
        self.assertEqual(self.app.audio_operations, [])
        self.assertNotIn("Can you give", repr(self.app.completed))
        with self.assertRaises(ValueError):
            self.app.ingest(self.sid, event(self.sid, event_id="late", transcript_version=2))

    def test_words_and_overlap_are_preserved_and_validated(self):
        payload = event(self.sid, start_ms=10, end_ms=500, overlap_ms=80,
                        word_timings=[dict(text="Can", start_ms=10, end_ms=100, confidence=0.9)])
        result = self.app.ingest(self.sid, payload)
        self.assertEqual(result["turn"]["word_timings"], payload["word_timings"])
        self.assertEqual(result["turn"]["overlap_ms"], 80)
        with self.assertRaises(ValueError):
            self.app.ingest(self.sid, dict(payload, event_id="bad-word", transcript_version=2,
                                           word_timings=[dict(text="Can", start_ms=0, end_ms=600, confidence=0.9)]))

    def test_model_errors_are_recorded_without_retaining_audio(self):
        def unavailable(audio):
            raise SpeechUnavailable("Test recognizer unavailable.")

        app = Rehearsal(unavailable)
        sid = app.begin(True)["session_id"]
        audio = BytesIO()
        with wave.open(audio, "wb") as recording:
            recording.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            recording.writeframes(b"\0\0" * 4000)
        with self.assertRaises(SpeechUnavailable):
            app.add_audio(sid, "UNKNOWN", audio.getvalue())
        operation = app.diagnostics(sid)["audio_operations"][0]
        self.assertEqual(operation["state"], "PROCESSING_FAILED")
        self.assertFalse(operation["raw_audio_retained_by_session"])
        self.assertEqual(operation["physical_erasure"], "NOT_VERIFIED")


class GuidedHttpTests(unittest.TestCase):
    def test_diagnostics_page_schema_and_authenticated_event_updates(self):
        server = create_server("127.0.0.1", 0, "test-key", Rehearsal())
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"

        def post(path, payload, token="test-key"):
            request = Request(base + path, data=json.dumps(payload).encode(),
                              headers={"X-Agora-Key": token})
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        try:
            with urlopen(base + "/diagnostics", timeout=5) as response:
                self.assertIn(b"Synthetic transcript event", response.read())
                self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            with urlopen(base + "/event-schema", timeout=5) as response:
                self.assertEqual(json.load(response)["properties"]["schema_version"]["const"], SCHEMA_VERSION)
            with self.assertRaises(HTTPError) as denied:
                post("/diagnostics", {}, token="wrong")
            self.assertEqual(denied.exception.code, 403)
            denied.exception.close()
            session = post("/start", dict(adult_script_consent=True, input_kind="SYNTHETIC_TEXT"))
            sid = session["session_id"]
            self.assertEqual(session["diagnostics"]["stt_mode"], "NOT_USED_SYNTHETIC_TEXT")
            post("/events", event(sid))
            self.assertEqual(post("/diagnostics", {})["turns"][0]["transcript_status"], "PARTIAL")
            self.assertEqual(post("/control", dict(session_id=sid, action="end")), {"ended": True})
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
