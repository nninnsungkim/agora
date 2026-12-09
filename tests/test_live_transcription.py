import json
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.iphone_experiment import Rehearsal, create_server
from tests.fixtures.english_rehearsal import EnglishRehearsalReasoner
from src.live_transcription import IDLE_SECONDS
from src.live_transcription import LiveTranscription, MAX_STREAM_MS, SAMPLE_RATE


PCM = b"\0\0" * 8000


class FixtureDecoder:
    def __init__(self, outputs, final=None):
        self.outputs = iter(outputs)
        self.final = final or {"text": ""}
        self.current = None
        self.calls = 0

    def AcceptWaveform(self, audio):
        self.calls += 1
        final, self.current = next(self.outputs)
        return final

    def PartialResult(self):
        return json.dumps(self.current)

    def Result(self):
        return json.dumps(self.current)

    def FinalResult(self):
        return json.dumps(self.final)


class FixtureSpeech:
    def __init__(self, decoder):
        self.decoder = decoder

    def open_stream(self):
        return self.decoder


def hint():
    return {"text": "can you give me a hint", "result": [
        {"word": "can", "start": 0.1, "end": 0.3, "conf": 0.95},
        {"word": "you", "start": 0.3, "end": 0.5, "conf": 0.95},
        {"word": "give", "start": 0.5, "end": 0.7, "conf": 0.95},
        {"word": "me", "start": 0.7, "end": 0.8, "conf": 0.95},
        {"word": "a", "start": 0.8, "end": 0.9, "conf": 0.95},
        {"word": "hint", "start": 0.9, "end": 1.2, "conf": 0.95},
    ]}


class LiveTranscriptionTests(unittest.TestCase):
    def test_capture_supports_a_full_rehearsal_and_retains_a_finite_limit(self):
        live = LiveTranscription(None, 's', 'c', 'PARENT', 0)
        live.frames = SAMPLE_RATE * 5 * 60
        self.assertFalse(live.validate_chunk(0, PCM)[0])
        live.frames = SAMPLE_RATE * MAX_STREAM_MS // 1000
        with self.assertRaises(ValueError):
            live.validate_chunk(0, PCM)

    def app(self, decoder):
        app = Rehearsal(FixtureSpeech(decoder), reasoner=EnglishRehearsalReasoner())
        sid = app.begin(True)["session_id"]
        self.clock = 0
        app.now = lambda: self.clock
        app.start_stream(sid, "capture-1", "CHILD")
        return app, sid

    def chunk(self, app, sid, sequence, audio=PCM):
        self.clock += len(audio) * 1000 // 32000
        return app.stream_chunk(sid, "capture-1", sequence, audio)

    def test_partial_revisions_finalize_one_turn_and_stream_continues(self):
        decoder = FixtureDecoder([(False, {"partial": "can"}), (False, {"partial": "can you"}),
                                  (True, hint()), (False, {"partial": "why"})])
        app, sid = self.app(decoder)
        first = self.chunk(app, sid, 0)["updates"][0]
        second = self.chunk(app, sid, 1)["updates"][0]
        final = self.chunk(app, sid, 2)["updates"][0]
        self.assertEqual(first["decision"], "DEFER")
        self.assertEqual(first["turn"]["id"], second["turn"]["id"])
        self.assertEqual(first["turn"]["id"], final["turn"]["id"])
        self.assertEqual(final["turn"]["transcript_version"], 3)
        self.assertEqual(final["turn"]["transcript_status"], "FINAL")
        self.assertEqual(final["decision"], "SHOW")
        self.assertEqual(final["turn"]["timing_source"], "STREAM_SAMPLE_CLOCK")
        following = self.chunk(app, sid, 3)["updates"][0]
        self.assertNotEqual(following["turn"]["id"], final["turn"]["id"])
        self.assertEqual(len(app.engine.state.turns), 2)

    def test_duplicate_and_out_of_order_chunks_do_not_decode_twice(self):
        decoder = FixtureDecoder([(False, {"partial": "can"})])
        app, sid = self.app(decoder)
        self.chunk(app, sid, 0)
        version = app.engine.state.version
        self.assertTrue(app.stream_chunk(sid, "capture-1", 0, PCM)["duplicate_chunk"])
        self.assertEqual(decoder.calls, 1)
        self.assertEqual(app.engine.state.version, version)
        for sequence, audio in ((2, PCM), (0, b"\1\0" * 8000), (1, b"\0")):
            with self.assertRaises(ValueError):
                app.stream_chunk(sid, "capture-1", sequence, audio)
        self.assertEqual(decoder.calls, 1)

    def test_explicit_finish_is_idempotent_and_keeps_the_final_card_current(self):
        decoder = FixtureDecoder([(False, {"partial": "can you"})], hint())
        app, sid = self.app(decoder)
        self.chunk(app, sid, 0)
        self.clock = 1500
        live = app.live
        finished = app.finish_stream(sid, "capture-1")
        shown = finished["updates"][0]
        self.assertEqual(shown["decision"], "SHOW")
        self.assertIsNotNone(app.engine.state.active_card)
        self.assertEqual(app.engine.state.active_card["state_version"], app.engine.state.version)
        version = app.engine.state.version
        self.assertTrue(app.finish_stream(sid, "capture-1")["duplicate_finish"])
        self.assertEqual(app.engine.state.version, version)
        self.assertEqual(len(app.engine.state.display_history), 1)
        self.assertIsNone(app.live)
        self.assertIsNone(live.decoder)

    def test_cancel_pause_and_idle_expiry_withdraw_unfinished_text(self):
        for action in ("cancel", "pause", "expire"):
            with self.subTest(action=action):
                app, sid = self.app(FixtureDecoder([(False, {"partial": "can"})]))
                self.chunk(app, sid, 0)
                live = app.live
                if action == "cancel":
                    app.cancel_stream(sid, "capture-1")
                elif action == "pause":
                    app.control(sid, "pause")
                else:
                    app.live.last_activity -= IDLE_SECONDS + 1
                    app.expire_stream()
                self.assertIsNone(app.live)
                self.assertIsNone(live.decoder)
                self.assertEqual(next(iter(app.engine.state.turns.values()))["transcript_status"], "RETRACTED")
                self.assertEqual(app.engine.state.snapshot(self.clock)["session_evidence"], [])

    def test_empty_final_does_not_promote_a_partial_guess(self):
        app, sid = self.app(FixtureDecoder([(False, {"partial": "maybe"})]))
        self.chunk(app, sid, 0)
        result = app.finish_stream(sid, "capture-1")
        self.assertEqual(result["updates"][0]["turn"]["transcript_status"], "RETRACTED")
        self.assertEqual(result["updates"][0]["decision"], "DEFER")

    def test_pcm_http_route_is_authenticated_ordered_and_clears_its_buffer(self):
        for compact in (False, True):
            with self.subTest(compact=compact):
                self.check_pcm_http_route(compact)

    def check_pcm_http_route(self, compact):
        decoder = FixtureDecoder([(False, {"partial": "can"})])
        app = Rehearsal(FixtureSpeech(decoder))
        server = create_server("127.0.0.1", 0, "test-key", app)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"

        def post(path, body, **headers):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            request = Request(base + path, data=data, headers={"X-Agora-Key": "test-key", **headers})
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        try:
            sid = post("/start", {"adult_script_consent": True})["session_id"]
            start = dict(session_id=sid, stream_id="http-capture", speaker="PARENT")
            if compact:
                start['compact_response'] = True
            post("/stream/start", start)
            headers = {"X-Agora-Session": sid, "X-Agora-Stream": "http-capture", "X-Agora-Sequence": "0"}
            result = post("/stream/chunk", PCM, **headers)
            if compact:
                self.assertEqual(set(result), {'stream', 'transcription_ms'})
                view = post("/session/view", dict(session_id=sid, include_turns=True))
                self.assertEqual(view['turns'][0]['transcript_status'], 'PARTIAL')
                self.assertEqual(view['turns'][0]['text'], 'can')
                diagnostics = post("/diagnostics", dict(session_id=sid))
            else:
                self.assertEqual(result["updates"][0]["turn"]["transcript_status"], "PARTIAL")
                diagnostics = result['diagnostics']
            self.assertEqual(diagnostics["audio_operations"][-1]["request_buffer"], "CLEARED")
            self.assertTrue(post("/stream/chunk", PCM, **headers)["duplicate_chunk"])
            self.assertEqual(decoder.calls, 1)
            post("/control", dict(session_id=sid, action="end"))
            self.assertIsNone(app.live)
            with self.assertRaises(HTTPError) as late:
                post("/stream/chunk", PCM, **headers)
            self.assertEqual(late.exception.code, 400)
            late.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
