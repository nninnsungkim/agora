"""A window may send its last microphone cancellation while the host shuts down."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from threading import Event, Thread
import unittest
from unittest.mock import patch

from src.iphone_experiment import Rehearsal, create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_soniox_live import Socket


class GuidedShutdownTests(unittest.TestCase):
    def test_server_drains_browser_cancellation_before_owner_releases_session(self):
        class ClosingSocket(Socket):
            def close(self):
                super().close()
                self.messages.put('{"finished":true}')

        speech = SonioxLiveSpeech(allow_paid_api=True, key='offline', audio_enabled=True,
                                  connector=lambda *args, **kwargs: ClosingSocket())
        speech.verified = True
        app = Rehearsal(transcribe=speech)
        sid = app.begin(True, coaching_enabled=False)['session_id']
        app.start_stream(sid, 'mic', 'AUTO', compact_response=True)
        started, resume, closing, owner_done = Event(), Event(), Event(), Event()
        release = app.live.release

        def slow_release():
            if not started.is_set():
                started.set()
                if not resume.wait(5):
                    raise TimeoutError('The simulated audio close was not released.')
            release()

        with patch.object(app.live, 'release', slow_release):
            with create_server('127.0.0.1', 0, 'local', app) as server:
                listener = Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
                listener.start()
                self.addCleanup(listener.join, 2)

                def cancel():
                    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    try:
                        connection.request('POST', '/stream/cancel', json.dumps(dict(session_id=sid, stream_id='mic')),
                                           headers={'X-Agora-Key': 'local', 'Content-Type': 'application/json'})
                        response = connection.getresponse()
                        return response.status, json.load(response)
                    finally:
                        connection.close()

                def close_owner():
                    server.shutdown()
                    closing.set()
                    server.server_close()
                    app.control(sid, 'end')
                    owner_done.set()

                with ThreadPoolExecutor(2) as workers:
                    request = workers.submit(cancel)
                    try:
                        self.assertTrue(started.wait(3))
                        shutdown = workers.submit(close_owner)
                        self.assertTrue(closing.wait(3))
                        self.assertFalse(owner_done.wait(.2), 'Session released during a microphone request')
                    finally:
                        resume.set()
                        server.shutdown()
                    status, result = request.result(timeout=3)
                    shutdown.result(timeout=3)
                self.assertEqual(status, 200)
                self.assertTrue(result['cancelled'])
                self.assertEqual(result['diagnostics']['audio_operations'][-1]['state'], 'CANCELLED')
                self.assertEqual(app.phase, 'ended')
