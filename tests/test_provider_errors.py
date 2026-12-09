"""Provider failure diagnostics; no network requests or real model outputs."""
from io import BytesIO
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from src.ede.state import ConversationState


@patch.dict(os.environ, {'OPENAI_API_KEY': 'fixture-key-not-sent'})
class ProviderErrorTests(unittest.TestCase):
    def fail_with(self, body, headers=None):
        provider = GuidedReasoner(allow_paid_api=True, feedback_enabled=False).provider
        error = HTTPError('https://api.openai.com/v1/responses', 429, 'Too Many Requests',
                          headers or {}, BytesIO(body))
        with patch('src.ede.reasoner.urlopen', side_effect=error):
            with self.assertRaisesRegex(ProviderError, 'PROVIDER_HTTP_429'):
                provider.reason(ConversationState('provider-error-fixture').snapshot(0))
        self.assertTrue(error.fp.closed)
        return provider.telemetry[0]

    def test_quota_cause_is_visible_without_logging_sensitive_message(self):
        record = self.fail_with(json.dumps({'error': {'type': 'insufficient_quota',
            'code': 'insufficient_quota', 'message': 'private-conversation-and-secret'}}).encode())
        self.assertEqual(record['provider_error_code'], 'insufficient_quota')
        self.assertEqual(record['provider_error_type'], 'insufficient_quota')
        self.assertNotIn('private-conversation-and-secret', json.dumps(record))
        self.assertIsNone(record['estimated_cost_usd'])

    def test_temporary_rate_limit_and_retry_after_are_distinct_from_quota(self):
        record = self.fail_with(json.dumps({'error': {'type': 'rate_limit_error',
            'code': 'rate_limit_exceeded'}}).encode(), {'Retry-After': '2.5'})
        self.assertEqual(record['provider_error_code'], 'rate_limit_exceeded')
        self.assertEqual(record['retry_after_seconds'], 2.5)

    def test_invalid_oversized_or_unstructured_body_cannot_replace_http_error(self):
        for body in (b'not json', b'[]', b'x' * 16385,
                     json.dumps({'error': {'type': 'sk-secret-value', 'code': {'nested': 'private'}}}).encode()):
            with self.subTest(body_length=len(body)):
                record = self.fail_with(body)
                self.assertNotIn('provider_error_type', record)
                self.assertNotIn('provider_error_code', record)
                self.assertEqual(record['error'], 'PROVIDER_HTTP_429')
