"""Offline accounting for independent source turns in one continuing replay."""
import unittest

from evaluations.coaching_loop.lunch_full import ContinuousCapture
from evaluations.speech_pilot.investigation_generation import RequestTelemetry
from src.ede.reasoner import ProviderError


class Transport:
    def __init__(self):
        self.calls=0
        self.telemetry=RequestTelemetry([])
        self.failure=None

    def request(self, value, **options):
        self.calls+=1
        self.telemetry.append({'request':self.calls,'evidence':value['state_version']})
        if self.failure:raise ProviderError(self.failure)
        return {'received':value['state_version']}


class ContinuousReplayTests(unittest.TestCase):
    def setUp(self):
        self.transport=Transport()
        self.capture=ContinuousCapture(self.transport)
        self.capture.clock=lambda:1000
        self.capture.run={'requests':[]}
        self.capture.request_limit=3

    def send(self, turn):
        return self.capture.request({'state_version':turn,'latest_turn_id':f't{turn}'}, task='COACHING')

    def test_timeout_does_not_resend_and_later_evidence_can_run(self):
        self.transport.failure='PROVIDER_CONNECTION_ERROR'
        with self.assertRaisesRegex(ProviderError,'PROVIDER_CONNECTION_ERROR'):self.send(1)
        self.capture.check_run()
        self.transport.failure=None
        with self.assertRaisesRegex(ProviderError,'NO_RETRY'):self.send(1)
        self.assertEqual({'received':2},self.send(2))
        self.assertEqual(self.transport.calls,2)
        self.assertEqual(self.capture.run['requests'][1]['telemetry'],[{'request':2,'evidence':2}])

    def test_authentication_failure_ends_future_work(self):
        self.transport.failure='PROVIDER_HTTP_401'
        with self.assertRaisesRegex(ProviderError,'401'):self.send(1)
        with self.assertRaisesRegex(ProviderError,'401'):self.capture.check_run()
        with self.assertRaisesRegex(ProviderError,'401'):self.send(2)
        self.assertEqual(self.transport.calls,1)

    def test_exhaustion_is_observable_and_aborts_instead_of_pretending_wait(self):
        self.capture.request_limit=1
        self.send(1)
        with self.assertRaisesRegex(ProviderError,'CALL_BUDGET_EXHAUSTED'):self.send(2)
        self.assertEqual(self.transport.calls,1)
        self.assertEqual(self.capture.run['budget_blocks'],[dict(task='COACHING',at_ms=1000)])
