"""One-factor, offline checks for the archived experiment."""
import unittest
from copy import deepcopy

from evaluations.coaching_loop.family_inquiry_candidate import anchor_provider
from src.ede.contracts import validate_guidance
from tests import test_stack_reasoner as fixtures
from tests.test_coaching_preparation import event


class FamilyInquiryCandidateTests(unittest.TestCase):
    setUp = fixtures.StackReasonerTests.setUp
    run_response = fixtures.StackReasonerTests.run_response
    empty = staticmethod(fixtures.StackReasonerTests.empty)

    def test_family_inquiry_experiment_changes_one_wire_field_and_leaves_wait_intact(self):
        snapshot = self.engine.state.snapshot(400)
        snapshot['guidance_stack'] = []
        baseline = self.run_response(snapshot, self.empty)
        anchor_provider(self.reasoner.provider)
        candidate = self.run_response(snapshot, lambda p: self.empty(p, family_inquiry_anchor=None))
        baseline_schema, baseline_packet = self.sent[0]
        candidate_schema, candidate_packet = self.sent[1]
        self.assertEqual(candidate_packet, baseline_packet)
        self.assertEqual(candidate, baseline)
        self.assertIsNone(candidate['guidance'])
        self.assertEqual(len(self.sent), 2)
        comparison = deepcopy(candidate_schema)
        fields = list(comparison['properties'])
        self.assertLess(fields.index('family_inquiry_anchor'), fields.index('context_update'))
        comparison['properties'].pop('family_inquiry_anchor')
        comparison['required'].remove('family_inquiry_anchor')
        self.assertEqual(comparison, baseline_schema)

    def test_anchor_never_becomes_family_history_or_fixes_the_next_inquiry(self):
        anchor_provider(self.reasoner.provider)
        first = self.engine.state.snapshot(400)
        first['guidance_stack'] = []
        self.run_response(first, lambda p: self.empty(p, family_inquiry_anchor=dict(
            turn_id='c1', quote='It bends in the middle.')))
        self.assertIsNone(self.reasoner.inquiry_update)
        self.engine.push(event('c2', 'Forget the bridge. Why do the boats float?', start=500))
        second = self.engine.state.snapshot(900)
        second['guidance_stack'] = []
        next_output = self.run_response(second, lambda p: self.empty(p, family_inquiry_anchor=dict(
            turn_id='c2', quote='Why do the boats float?')))
        self.assertNotIn('family_inquiry_anchor', self.sent[1][1])
        self.assertEqual(self.sent[1][1]['latest_turn_id'], 'c2')
        self.assertIsNone(self.sent[1][1]['interaction_context'])
        self.assertNotIn('family_inquiry_anchor', next_output)
        validate_guidance(next_output, second)

    def test_exact_family_anchor_cannot_authorize_guidance_citing_an_absent_turn(self):
        anchor_provider(self.reasoner.provider)
        snapshot = self.engine.state.snapshot(400)
        snapshot['guidance_stack'] = []
        output = self.run_response(snapshot, lambda p: self.empty(p,
            family_inquiry_anchor=dict(turn_id='c1', quote='It bends in the middle.'),
            guidance=dict(message='Which change will you try?', evidence_turn_ids=['missing'],
                          confidence='HIGH'),
            learning_update=dict(plan=dict(opportunity='Compare two designs.',
                intended_child_action='Choose a change.', evidence_turn_ids=['c1']), review=None)))
        with self.assertRaisesRegex(ValueError, 'INVALID_GUIDANCE_EVIDENCE'):
            validate_guidance(output, snapshot)

    def test_non_coaching_and_non_stack_requests_are_untouched(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from src.ede.guided_reasoner import PACED_GUIDED_SCHEMA, STACK_GUIDED_SCHEMA

        before = Mock(return_value={'sentinel': True})
        provider = SimpleNamespace(request=before)
        anchor_provider(provider)
        for task, schema in [('DISCUSSION_SCOPE', STACK_GUIDED_SCHEMA), ('COACHING', PACED_GUIDED_SCHEMA)]:
            with self.subTest(task=task):
                self.assertIs(provider.request({}, task=task, output_schema=schema), before.return_value)
                before.assert_called_with({}, task=task, output_schema=schema)
