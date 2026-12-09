"""Controlled providers test concurrency/accounting, not search or AI accuracy."""
from copy import deepcopy
from threading import Event
from time import monotonic, sleep
import unittest

from src.ede.research import ResearchBroker


def response(label='fact'):
    return dict(review_status='PROVIDER_CITED_SOURCE', notes=[dict(source_id='source_1',
        publisher='Fixture Publisher', title='Fixture source', url='https://example.com/source',
        reviewed_on='2026-11-06', scope='Fixture only.', facts=[label])])


class Provider:
    def __init__(self, *, blocked=False, fail=False, raw=None):
        self.entered, self.release = Event(), Event()
        if not blocked:
            self.release.set()
        self.calls, self.fail, self.raw = [], fail, raw

    def search(self, question):
        self.calls.append(question)
        self.entered.set()
        self.release.wait(2)
        if self.fail:
            raise RuntimeError('A sensitive query must not appear in diagnostics.')
        return deepcopy(self.raw) if self.raw is not None else response(question)


def request(broker, question='why do leaves change color', now=0, version=1, **kwargs):
    return broker.request(question, state_version=version, evidence_turn_ids=[f't{version}'],
                          now_ms=now, **kwargs)


def completed(broker, now):
    deadline = monotonic()+2
    while monotonic()<deadline:
        value = broker.poll(now)
        if value is not None:
            return value
        sleep(.002)
    raise AssertionError('Search fixture did not complete.')


class ResearchTests(unittest.TestCase):
    def test_same_inflight_request_is_deduplicated_and_context_is_nonblocking(self):
        provider = Provider(blocked=True)
        broker = ResearchBroker(provider)
        try:
            self.assertEqual(request(broker)['status'], 'PENDING')
            self.assertTrue(provider.entered.wait(1))
            self.assertEqual(request(broker, version=2)['status'], 'IN_FLIGHT')
            self.assertEqual(request(broker, 'a different question', version=3)['status'], 'BUSY')
            self.assertEqual(broker.context()['status'], 'PENDING')
            self.assertEqual(len(provider.calls), 1)
            provider.release.set()
            value = completed(broker, 10)
            self.assertEqual(value['based_on_version'], 1)
            self.assertEqual(value['evidence_turn_ids'], ['t1'])
            self.assertEqual(value['context']['retrieved_at_ms'], 10)
            self.assertEqual(value['context']['expires_at_ms'], 900010)
            self.assertIsNone(broker.poll(10))
            self.assertNotIn('why do leaves', str(broker.diagnostics()))
        finally:
            provider.release.set(); broker.close()

    def test_cache_rebinds_to_current_version_and_restores_another_question(self):
        provider = Provider()
        broker = ResearchBroker(provider, min_interval_ms=0)
        try:
            request(broker, 'question alpha'); completed(broker, 1)
            request(broker, 'question beta', now=2, version=2); completed(broker, 3)
            hit = request(broker, '  QUESTION   ALPHA ', now=4, version=3)
            self.assertEqual(hit['status'], 'CACHE_HIT')
            value = broker.poll(4)
            self.assertTrue(value['from_cache'])
            self.assertEqual(value['based_on_version'], 3)
            self.assertEqual(value['evidence_turn_ids'], ['t3'])
            self.assertEqual(value['context']['notes'][0]['facts'], ['question alpha'])
            self.assertIsNone(broker.poll(4))
            request(broker, 'question alpha', now=5, version=3)
            self.assertIsNone(broker.poll(5))
            self.assertEqual(len(provider.calls), 2)
            value['context']['notes'].clear()
            self.assertTrue(broker.context()['notes'])
        finally:
            broker.close()

    def test_ttl_and_time_sensitive_lookup_cannot_use_old_long_lived_cache(self):
        provider = Provider()
        broker = ResearchBroker(provider, min_interval_ms=0, ttl_ms=900000)
        try:
            request(broker); completed(broker, 1)
            self.assertEqual(request(broker, now=60000, version=2, time_sensitive=True)['status'], 'CACHE_HIT')
            self.assertEqual(broker.poll(60000)['context']['expires_at_ms'], 60001)
            self.assertEqual(request(broker, now=60001, version=3, time_sensitive=True)['status'], 'PENDING')
            completed(broker, 60002)
            self.assertEqual(request(broker, now=120002, version=4, time_sensitive=True)['status'], 'PENDING')
            completed(broker, 120003)
            self.assertEqual(len(provider.calls), 3)
        finally:
            broker.close()

    def test_failure_is_visible_negatively_cached_and_does_not_include_exception_text(self):
        provider = Provider(fail=True)
        broker = ResearchBroker(provider, min_interval_ms=0, failure_ttl_ms=30)
        try:
            request(broker)
            failed = completed(broker, 1)
            self.assertEqual(failed['status'], 'FAILED')
            self.assertEqual(failed['context']['notes'], [])
            self.assertEqual(request(broker, now=2, version=2)['status'], 'NEGATIVE_CACHE_HIT')
            self.assertEqual(broker.poll(2)['status'], 'FAILED')
            self.assertEqual(len(provider.calls), 1)
            self.assertNotIn('sensitive', str(broker.diagnostics()))
            self.assertEqual(request(broker, now=31, version=3)['status'], 'PENDING')
            completed(broker, 32)
            self.assertEqual(len(provider.calls), 2)
        finally:
            broker.close()

    def test_auto_budget_interval_and_manual_exception_share_single_worker(self):
        provider = Provider()
        broker = ResearchBroker(provider, max_auto_calls=2, min_interval_ms=30000)
        try:
            request(broker, 'question alpha'); completed(broker, 1)
            denied = request(broker, 'question beta', now=2, version=2)
            self.assertEqual(denied['reason'], 'AUTO_SEARCH_MIN_INTERVAL')
            self.assertEqual(request(broker, 'manual question', now=2, version=2, manual=True)['status'], 'PENDING')
            completed(broker, 3)
            self.assertEqual(request(broker, 'question beta', now=30000, version=3)['status'], 'PENDING')
            completed(broker, 30001)
            denied = request(broker, 'question gamma', now=60000, version=4)
            self.assertEqual(denied['reason'], 'AUTO_SEARCH_BUDGET_EXHAUSTED')
            self.assertEqual(broker.auto_calls, 2)
            self.assertEqual(broker.manual_calls, 1)
        finally:
            broker.close()

    def test_cancel_fences_late_result_and_reuse_does_not_run_concurrently(self):
        provider = Provider(blocked=True)
        broker = ResearchBroker(provider, min_interval_ms=0)
        try:
            request(broker)
            self.assertTrue(provider.entered.wait(1))
            broker.cancel()
            self.assertEqual(request(broker, 'next session question', now=1, version=2)['status'], 'BUSY')
            provider.release.set()
            deadline = monotonic()+2
            while broker.diagnostics()['pending'] and monotonic()<deadline:
                self.assertIsNone(broker.poll(2)); sleep(.002)
            self.assertEqual(broker.context()['notes'], [])
            self.assertEqual(request(broker, 'next session question', now=3, version=2)['status'], 'PENDING')
            self.assertEqual(completed(broker, 4)['based_on_version'], 2)
            broker.close()
            self.assertIsNone(broker.poll(5))
            self.assertEqual(request(broker, now=5)['status'], 'CLOSED')
        finally:
            provider.release.set(); broker.close()

    def test_malformed_results_fail_closed_and_traces_remain_bounded(self):
        for mutate in (lambda r:r.update(notes=r['notes']*4),
                       lambda r:r['notes'][0].update(url='http://localhost/private'),
                       lambda r:r['notes'][0].update(facts=['x'*3601]),
                       lambda r:r.update(status='FAILED')):
            raw = response(); mutate(raw)
            broker = ResearchBroker(Provider(raw=raw))
            try:
                request(broker)
                self.assertEqual(completed(broker, 1)['status'], 'FAILED')
                self.assertEqual(broker.context()['notes'], [])
            finally:
                broker.close()
        broker = ResearchBroker()
        try:
            for i in range(130):
                self.assertEqual(request(broker, now=i)['status'], 'NOT_CONFIGURED')
            self.assertLessEqual(len(broker.diagnostics()['events']), 100)
        finally:
            broker.close()

    def test_no_results_is_negatively_cached_but_distinct_from_provider_failure(self):
        provider = Provider(raw=dict(review_status='PROVIDER_CITED_SOURCE', notes=[]))
        broker = ResearchBroker(provider, min_interval_ms=0, failure_ttl_ms=30)
        try:
            request(broker)
            first = completed(broker, 1)
            self.assertEqual(first['status'], 'NO_RESULTS')
            self.assertNotIn('error', first['context'])
            hit = request(broker, now=2, version=2)
            self.assertEqual(hit['status'], 'NEGATIVE_CACHE_HIT')
            self.assertEqual(hit['reason'], 'NO_RESULTS')
            self.assertEqual(broker.poll(2)['context']['expires_at_ms'], 31)
            self.assertEqual(len(provider.calls), 1)
        finally:
            broker.close()
