"""Single-call stack contract and transport. Fixture responses are authored."""
from copy import deepcopy
from io import BytesIO
import json
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance, validate_guidance
from src.ede.guided_reasoner import (
    GuidedReasoner, PACED_GUIDED_SCHEMA, PREPARED_STACK_GUIDED_SCHEMA, ROLE_SCHEMA, STACK_GUIDED_SCHEMA,
)
from tests.test_coaching_preparation import event
from tests.test_durable_guidance import ready
from tests.test_prepared_live_context import MATERIAL


class StackReasonerTests(unittest.TestCase):
    def setUp(self):
        self.engine = ready()
        self.addCleanup(self.engine.close)
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'OFFLINE_TEST', 'EDE_STREAM': '0'}):
            self.reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False)
        self.sent = []

    def run_response(self, snapshot, build):
        def transport(request, **options):
            wire = json.loads(request.data)
            packet = json.loads(wire['input'])
            self.sent.append((wire['text']['format']['schema'], packet))
            response = BytesIO(json.dumps(dict(status='completed', usage={}, output=[dict(content=[
                dict(type='output_text', text=json.dumps(build(packet)))])])).encode())
            response.headers = {'Content-Type': 'application/json'}
            return response

        with patch('src.ede.reasoner.urlopen', transport):
            return self.reasoner.reason(snapshot)

    @staticmethod
    def empty(packet, **fields):
        result = empty_attentive_guidance(packet)
        result.pop('retire_display_id')
        return dict(result, speaker_assignments=[], stack_updates=None, **fields)

    def test_one_request_restores_aliases_and_keeps_operations_out_of_the_governor_contract(self):
        turn_id = '0123456789abcdef0123456789abcdef'
        self.engine.push(event(turn_id, 'I could lend it instead.', start=250))
        snapshot = self.engine.state.snapshot(400)
        point = dict(display_id='point-1', guidance=dict(message='Could the museum borrow it?',
                     evidence_turn_ids=['c1'], confidence='HIGH'), reviewed_through_ms=100,
                     private_diagnostic='should not enter the packet')
        snapshot.update(guidance_stack=[point], active_guidance=point)
        original = deepcopy(snapshot)

        def addressed(packet):
            return {**self.empty(packet), 'stack_updates': [dict(display_id='point-1',
                    action='ADDRESSED', evidence_turn_ids=[packet['latest_turn_id']])]}

        output = self.run_response(snapshot, addressed)
        self.assertEqual(len(self.sent), 1)
        schema, packet = self.sent[0]
        self.assertEqual(schema, STACK_GUIDED_SCHEMA)
        self.assertEqual(schema['additionalProperties'], False)
        self.assertNotIn('guidance_change', schema['properties'])
        self.assertNotIn('retire_display_id', schema['properties'])
        self.assertNotEqual(packet['latest_turn_id'], turn_id)
        self.assertNotIn('private_diagnostic', packet['guidance_stack'][0])
        self.assertNotIn('active_guidance', packet)
        self.assertNotIn('active_display_id', packet)
        self.assertEqual(snapshot, original)
        self.assertEqual(self.reasoner.stack_updates, [dict(display_id='point-1',
                         action='ADDRESSED', evidence_turn_ids=[turn_id])])
        self.assertNotIn('stack_updates', output)
        self.assertIsNone(output['retire_display_id'])
        validate_guidance(output, snapshot)

    def test_prepared_session_and_empty_stack_use_same_call_and_dont_carry_pending_updates(self):
        self.engine.state.session_brief = dict(title='A choice', prepared_investigations=MATERIAL)
        snapshot = self.engine.state.snapshot(400)
        snapshot['guidance_stack'] = []
        self.reasoner.stack_updates = [dict(display_id='old')]
        output = self.run_response(snapshot, lambda p: self.empty(p, prepared_investigation_id=None))
        self.assertEqual(len(self.sent), 1)
        schema, packet = self.sent[0]
        self.assertEqual(schema, PREPARED_STACK_GUIDED_SCHEMA)
        self.assertEqual(packet['guidance_stack'], [])
        self.assertEqual(packet['prepared_investigations']['available'], MATERIAL)
        self.assertEqual(self.reasoner.stack_updates, [])
        validate_guidance(output, snapshot)

    def test_missing_stack_keeps_archived_single_card_schema(self):
        snapshot = self.engine.state.snapshot(400)
        self.run_response(snapshot, lambda p: dict(empty_attentive_guidance(p),
                          speaker_assignments=[], guidance_change=None))
        self.assertEqual(self.sent[0][0], PACED_GUIDED_SCHEMA)
        self.assertNotIn('guidance_stack', self.sent[0][1])

    def test_attribution_only_first_call_cannot_operate_on_stack(self):
        snapshot = self.engine.state.snapshot(400)
        snapshot['controls']['soniox_native_confidence_trial'] = True
        snapshot['guidance_stack'] = []
        for turn in snapshot['session_evidence']:
            turn.update(speaker='OTHER', role_source='PROVIDER')
        output = self.run_response(snapshot, lambda p: dict(state_version=p['state_version'],
                                                               speaker_assignments=[]))
        self.assertEqual(self.sent[0][0], ROLE_SCHEMA)
        self.assertNotIn('guidance_stack', self.sent[0][1])
        self.assertEqual(self.reasoner.stack_updates, [])
        validate_guidance(output, snapshot)
