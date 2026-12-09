"""Offline loopback checks. No service credentials or model requests."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from socket import IPPROTO_TCP, TCP_NODELAY
from threading import Event, Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from src.ede.guided_reasoner import GuidedReasoner
from src.ede.provider_transport import ProviderConnections
from src.ede.streaming import completed_response
from src.ede.usage_cost import estimate


class _Server(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def setup(self):
        super().setup()
        self.connection.setsockopt(IPPROTO_TCP, TCP_NODELAY, 1)

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError):
            pass  # A deliberately abandoned response closes its client socket.

    def do_HEAD(self):
        self.send_response(401)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        self.server.posts.append(self.path)
        if self.path == '/dropped':
            self.close_connection = True
            return
        if self.path == '/hold':
            self.server.entered.set()
            self.server.release.wait(2)
        sse = self.path == '/sse'
        body = (b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
                b'data: [DONE]\n\n') if sse else b'{"status":"ok"}'
        status = 307 if self.path == '/redirect' else 200
        self.send_response(status)
        if status == 307:
            self.send_header('Location', 'https://example.invalid')
        self.send_header('Content-Type', 'text/event-stream' if sse else 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class ProviderConnectionsTests(unittest.TestCase):
    def setUp(self):
        server = self.server = ThreadingHTTPServer(('127.0.0.1', 0), _Server)
        server.posts = []
        server.entered = Event()
        server.release = Event()
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.release.set)
        self.created = []
        def connect(host, *, timeout):
            self.assertEqual(host, 'api.openai.com')
            self.created.append(host)
            return http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=timeout)
        self.pool = ProviderConnections(connect)
        self.addCleanup(self.pool.close)
        direct = patch('src.ede.provider_transport.getproxies', return_value={})
        direct.start()
        self.addCleanup(direct.stop)

    def open(self, suffix):
        return self.pool.open(Request('https://api.openai.com' + suffix, data=b'{}'), timeout=2)

    def read(self, suffix):
        with self.open(suffix) as reply:
            self.assertEqual(json.load(reply), {'status': 'ok'})
            return reply.agora_connection_reused

    def test_reuses_a_connection_after_json_and_a_completed_stream_with_a_trailer(self):
        self.assertFalse(self.read('/json'))
        with self.open('/sse') as reply:
            self.assertTrue(reply.agora_connection_reused)
            self.assertEqual(completed_response(reply, {}, 0), {'status': 'completed'})
        self.assertTrue(self.read('/json'))
        self.assertEqual(len(self.created), 1)

    def test_pending_requests_have_distinct_connections_without_serializing_their_work(self):
        results = []
        worker = Thread(target=lambda: results.append(self.read('/hold')))
        worker.start()
        try:
            self.assertTrue(self.server.entered.wait(1))
            self.assertFalse(self.read('/json'))
        finally:
            self.server.release.set()
            worker.join(2)
        self.assertEqual(results, [False])
        self.assertEqual(len(self.created), 2)

    def test_abandoned_response_and_terminal_stream_failure_return_no_idle_socket(self):
        with self.open('/json') as reply:
            reply.read(1)
        self.assertFalse(self.read('/json'))
        with self.assertRaisesRegex(ValueError, 'invalid event'):
            with self.open('/sse'):
                raise ValueError('invalid event')
        self.assertFalse(self.read('/json'))
        self.assertEqual(len(self.created), 3)

    def test_no_retry_on_peer_disconnect_no_redirect_or_reuse_after_http_error(self):
        with self.assertRaises((URLError, OSError)):
            with self.open('/dropped'):
                self.fail('dropped request returned a response')
        with self.assertRaises(HTTPError) as raised:
            with self.open('/redirect'):
                self.fail('redirect followed')
        with raised.exception:
            self.assertEqual(raised.exception.code, 307)
            self.assertIn(b'status', raised.exception.read())
        self.assertFalse(self.read('/json'))
        self.assertEqual(self.server.posts, ['/dropped', '/redirect', '/json'])

    def test_honors_https_proxy_and_rejects_other_origins(self):
        with (patch('src.ede.provider_transport.getproxies', return_value={'https': 'http://proxy.invalid'}),
              patch('src.ede.provider_transport.proxy_bypass', return_value=False),
              patch('src.ede.provider_transport.build_opener') as build):
            with self.open('/json'):
                pass
            build.return_value.open.assert_called_once()
        with self.assertRaises(URLError):
            with self.pool.open(Request('https://api.openai.com.example.invalid/v1/responses'), timeout=2):
                pass
        self.assertEqual(self.created, [])

    def test_fast_effort_can_be_compared_without_changing_other_tasks(self):
        with patch.dict(os.environ, {'EDE_FAST_CARD_REASONING_EFFORT': 'none',
                                     'OPENAI_API_KEY': 'fixture-key', 'EDE_MODEL': 'test-main',
                                     'EDE_REASONING_EFFORT': 'low'}):
            instance = GuidedReasoner(allow_paid_api=True, fast_live=True)
        self.assertEqual(instance.fast_reasoning_effort, 'none')
        self.assertEqual(instance.provider.reasoning_effort, 'low')

    def test_key_free_reachability_can_warm_the_first_paid_request(self):
        with self.assertRaises(HTTPError) as raised:
            with self.pool.open(Request('https://api.openai.com/v1/models', method='HEAD'), timeout=2):
                self.fail('Expected an authentication response to HEAD')
        raised.exception.close()
        self.assertTrue(self.read('/json'))
        self.assertEqual(len(self.created), 1)


class PriceTests(unittest.TestCase):
    @staticmethod
    def record(model='gpt-6.1-terra'):
        return dict(requested_model=model, model=model, task='LIVE_CARD',
                    usage=dict(input_tokens=100, output_tokens=12, input_tokens_details=dict(
                        cached_tokens=20, cache_write_tokens=30,
                        cache_write_tokens_details=dict(ttl_30m_tokens=10, ttl_12h_tokens=20))))

    @patch.dict(os.environ, {}, clear=True)
    def test_standard_rates_consider_cache_writes_and_actual_tier(self):
        record = self.record()
        self.assertEqual(estimate(record, record['model'])['estimated_cost_usd'], (50+1+12.5+50+60)/1e6)
        self.assertIsNone(estimate(dict(record, service_tier='priority'), record['model'])['estimated_cost_usd'])
        self.assertIsNone(estimate(dict(record, model='unknown'), record['model'])['estimated_cost_usd'])
        record['usage']['input_tokens_details']['cache_write_tokens_details'] = {}
        self.assertIsNone(estimate(record, record['model'])['estimated_cost_usd'])

    @patch.dict(os.environ, {'EDE_INPUT_USD_PER_MILLION':'20','EDE_OUTPUT_USD_PER_MILLION':'30'}, clear=True)
    def test_configured_flat_rates_do_not_leak_to_the_smaller_model(self):
        main = 'gpt-6.1-terra'
        self.assertEqual(estimate(self.record(), main)['estimated_cost_usd'], (2000+360)/1e6)
        mini = self.record('gpt-5.4-mini')
        mini['model'] += '-2026-03-17'
        self.assertEqual(estimate(mini, main)['estimated_cost_usd'], (80*.75+20*.075+12*4.5)/1e6)
        with patch.dict(os.environ, {'EDE_FAST_CARD_INPUT_USD_PER_MILLION':'invalid'}):
            self.assertIsNone(estimate(mini, main)['estimated_cost_usd'])

    @patch.dict(os.environ, {}, clear=True)
    def test_luna_prices_cache_reads_and_both_write_lifetimes(self):
        record = self.record('gpt-6-luna')
        expected = (50*.1 + 20*.01 + 10*.125 + 20*.25 + 12*.5) / 1_000_000
        self.assertAlmostEqual(estimate(record, 'gpt-6-luna')['estimated_cost_usd'], expected)
