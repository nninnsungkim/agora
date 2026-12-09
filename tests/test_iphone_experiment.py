from io import BytesIO
import json
from socket import create_connection
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import wave

from src.iphone_experiment import Rehearsal, SpeechUnavailable, create_server, wav_duration_ms
from tests.fixtures.english_rehearsal import EnglishRehearsalReasoner


def sample_wav(frames=4000):
    buffer = BytesIO()
    with wave.open(buffer, "wb") as recording:
        recording.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        recording.writeframes(b"\0\0" * frames)
    return buffer.getvalue()


class IphoneRehearsalTests(unittest.TestCase):
    def test_incomplete_http_connection_does_not_block_session_requests(self):
        with create_server('127.0.0.1', 0, 'test-key') as server:
            worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
            worker.start()
            try:
                with create_connection(('127.0.0.1', server.server_port), timeout=2) as idle:
                    idle.sendall(b'POST /session/view HTTP/1.0\r\n')
                    request = Request(f'http://127.0.0.1:{server.server_port}/start',
                                      data=b'{"adult_script_consent": true, "input_kind": "SYNTHETIC_TEXT"}',
                                      headers={'X-Agora-Key': 'test-key'})
                    with urlopen(request, timeout=2) as response:
                        self.assertTrue(json.load(response)['session_id'])
            finally:
                server.shutdown()
                worker.join(3)

    def test_http_audio_to_wait_show_correction_and_end_without_reflection(self):
        script = iter([
            ("What do you think would happen?", 0.91),
            ("I'm still thinking", 0.91),
            ("Can you give me a hint?", 0.92),
            ("Why would money lose value?", 0.94),
            ("Now I think it depends on the village", 0.22),
            ("TEST_RECOGNIZER_FAILURE", 0),
        ])

        def fake_transcribe(audio):
            self.assertEqual(wav_duration_ms(audio), 250)
            text, confidence = next(script)
            if text == "TEST_RECOGNIZER_FAILURE":
                raise SpeechUnavailable("Synthetic recognizer failure.")
            return dict(text=text, confidence=confidence, transcription_ms=1)

        app = Rehearsal(fake_transcribe, reasoner=EnglishRehearsalReasoner())
        server = create_server("127.0.0.1", 0, "test-key", app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def post(path, body, *, token="test-key", **headers):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            request = Request(f"http://127.0.0.1:{server.server_port}{path}", data=data,
                              headers={"X-Agora-Key": token, **headers})
            with urlopen(request, timeout=3) as response:
                return json.load(response)

        try:
            with self.assertRaises(HTTPError) as unauthenticated:
                post("/start", {"adult_script_consent": True}, token="wrong")
            self.assertEqual(unauthenticated.exception.code, 403)
            unauthenticated.exception.close()
            with self.assertRaises(HTTPError) as no_consent:
                post("/start", {"adult_script_consent": False})
            self.assertEqual(no_consent.exception.code, 400)
            no_consent.exception.close()

            session_id = post("/start", {"adult_script_consent": True})["session_id"]

            def audio(role):
                return post("/audio", sample_wav(), **{"X-Agora-Session": session_id, "X-Agora-Role": role})

            self.assertEqual(audio("PARENT")["decision"], "WAIT")
            self.assertEqual(audio("CHILD")["decision"], "WAIT")
            coach = audio("CHILD")
            self.assertEqual(coach["decision"], "SHOW")
            self.assertEqual(len(coach["proposals"]), 2)
            self.assertEqual(coach["turn"]["role_source"], "MANUAL_INPUT")
            self.assertEqual(coach["diagnostics"]["audio_operations"][-1]["request_buffer"], "CLEARED")
            corrected = post("/correct", {"session_id": session_id, "turn_id": coach["turn"]["id"],
                                          "speaker": "CHILD", "text": "I don't need a hint"})
            self.assertEqual(corrected["decision"], "WAIT")
            self.assertTrue(app.engine.state.display_history[0]["invalidated"])

            audio("CHILD")
            self.assertEqual(audio("CHILD")["decision"], "DEFER")
            with self.assertRaises(HTTPError) as failed_audio:
                audio("CHILD")
            self.assertEqual(failed_audio.exception.code, 503)
            self.assertEqual(json.load(failed_audio.exception)['code'],'ASR_UNAVAILABLE')
            failed_audio.exception.close()
            diagnostic = post("/diagnostics", {"session_id": session_id})
            failed_operation = diagnostic["audio_operations"][-1]
            self.assertEqual(failed_operation["state"], "PROCESSING_FAILED")
            self.assertEqual(failed_operation["request_buffer"], "CLEARED")
            self.assertEqual(failed_operation["physical_erasure"], "NOT_VERIFIED")
            post("/control", {"session_id": session_id, "action": "pause"})
            with self.assertRaises(HTTPError) as paused:
                audio("CHILD")
            self.assertEqual(paused.exception.code, 400)
            paused.exception.close()

            end = {"session_id": session_id, "action": "end"}
            expected = {"ended": True}
            self.assertEqual(post("/control", end), expected)
            self.assertEqual(post("/control", end), expected)
            self.assertIsNone(app.engine)
            post("/control", {"session_id": session_id, "action": "discard"})
            self.assertIsNone(app.completed)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_truncated_wav_is_rejected_before_transcription(self):
        with self.assertRaises(ValueError):
            wav_duration_ms(sample_wav()[:-8])

    def test_consecutive_uploads_preserve_the_reading_order(self):
        lines = iter(["Can you give me a hint?", "So you think there would be more coins. Did I get that right?",
                      "Yes, that's what I mean."])
        rehearsal = Rehearsal(lambda audio: dict(text=next(lines), confidence=1.0, transcription_ms=0),
                              reasoner=EnglishRehearsalReasoner())
        session_id = rehearsal.begin(True)["session_id"]
        rehearsal.now = lambda: 1500
        rehearsal.add_audio(session_id, "CHILD", sample_wav())
        rehearsal.now = lambda: 1600
        rehearsal.add_audio(session_id, "PARENT", sample_wav(32000))
        rehearsal.now = lambda: 1700
        confirmed = rehearsal.add_audio(session_id, "CHILD", sample_wav())
        self.assertEqual(confirmed["decision"], "SHOW")
        self.assertEqual(confirmed["proposals"][0]["intervention_type"], "POSITIVE_FEEDBACK")
