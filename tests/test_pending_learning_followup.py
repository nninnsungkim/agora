"""Bounded follow-up work is candidate evidence, never proof of coaching use."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from src.ede.context import coaching_request_context
from src.ede.contracts import ATTENTIVE_GUIDANCE_SCHEMA, empty_attentive_guidance, validate_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import (
    ATTENTIVE_GUIDED_SCHEMA, DURABLE_GUIDED_SCHEMA, PACED_GUIDED_SCHEMA,
    PREPARED_GUIDED_SCHEMA, GuidedReasoner,
)
from src.ede.state import ConversationState
from tests.test_coaching_preparation import Reasoner, event


class PendingLearningFollowupTests(unittest.TestCase):
    def engine(self, *, rendered=True):
        reasoner = Reasoner()

        def plan(snapshot):
            tid = snapshot['latest_turn']['turn_id']
            output = empty_attentive_guidance(snapshot)
            output['guidance'] = dict(message='Choose an observation that could distinguish the two explanations.',
                                      evidence_turn_ids=[tid], confidence='HIGH')
            output['learning_update'] = dict(plan=dict(
                opportunity='Two explanations remain possible.',
                intended_child_action='Choose a distinguishing observation.', evidence_turn_ids=[tid]), review=None)
            return output

        reasoner.build = plan
        engine = Engine(ConversationState('pending-followup'), reasoner, require_render_ack=True)
        self.addCleanup(engine.close)
        engine.controls(consent_active=True)
        engine.push(event('t1', 'The seeds are in the ground.', start=0))
        result = engine.decide(200)
        self.assertTrue(result.get('issued'), result)
        if rendered:
            engine.acknowledge_render(result['display_id'], 250)
        return engine

    def snapshot(self, *, rendered=True, parent=True):
        engine = self.engine(rendered=rendered)
        if parent:
            engine.push(event('p1', 'What might carry a seed?', role='PARENT', start=300))
        engine.push(event('c1', 'A bird might carry the seed somewhere else.', start=500))
        return engine, engine.state.snapshot(800)

    def work(self, snapshot):
        return coaching_request_context(snapshot).get('learning_followup_work')

    def test_rendered_plan_with_later_child_speech_exposes_only_candidate_ids(self):
        _, snapshot = self.snapshot()
        record = snapshot['learning_history'][0]
        self.assertEqual(self.work(snapshot), dict(
            opportunity_id=record['opportunity_id'], display_id=record['display_id'],
            rendered_at_ms=250, later_parent_turn_ids=['p1'], later_child_turn_ids=['c1'],
            candidate_evidence_only=True))

    def test_unrendered_invalidated_or_missing_display_has_no_pending_work(self):
        for problem in ('unrendered', 'invalidated-plan', 'invalidated-display', 'missing-display'):
            with self.subTest(problem=problem):
                _, snapshot = self.snapshot(rendered=problem != 'unrendered')
                if problem == 'invalidated-plan':
                    snapshot['learning_history'][0]['invalidated'] = True
                elif problem == 'invalidated-display':
                    snapshot['display_history'][0]['invalidated'] = True
                elif problem == 'missing-display':
                    snapshot['display_history'] = []
                packet = coaching_request_context(snapshot)
                self.assertNotIn('learning_followup_work', packet)

    def test_inactive_consent_pause_safety_and_participation_hide_pending_work(self):
        for control, value in [('consent_active', False), ('paused', True),
                                ('safety_event', True), ('child_wants_stop', True)]:
            with self.subTest(control=control):
                _, snapshot = self.snapshot()
                snapshot['controls'][control] = value
                self.assertIsNone(self.work(snapshot))

    def test_unreliable_uncertain_partial_seen_or_older_child_speech_has_no_work(self):
        for problem in ('low-asr', 'unknown', 'other', 'partial', 'retracted', 'seen', 'old-start', 'unmeasured-audio'):
            with self.subTest(problem=problem):
                _, snapshot = self.snapshot()
                child = next(turn for turn in snapshot['session_evidence'] if turn['turn_id']=='c1')
                if problem == 'low-asr':
                    child['asr_confidence'] = .1
                elif problem in ('unknown', 'other'):
                    child['speaker'] = problem.upper()
                elif problem in ('partial', 'retracted'):
                    child['transcript_status'] = problem.upper()
                elif problem == 'seen':
                    snapshot['learning_history'][0]['_seen_turn_ids'].append('c1')
                elif problem == 'old-start':
                    child['start_ms'] = 100
                else:
                    child.update(input_kind='ADULT_AUDIO', source='XAI_STT', asr_confidence=None,
                                 speaker_confidence=None)
                self.assertIsNone(self.work(snapshot))

    def test_independent_child_progress_is_available_without_inventing_parent_use(self):
        _, snapshot = self.snapshot(parent=False)
        work = self.work(snapshot)
        self.assertEqual(work['later_parent_turn_ids'], [])
        self.assertEqual(work['later_child_turn_ids'], ['c1'])
        self.assertTrue(work['candidate_evidence_only'])
        self.assertNotIn('parent_uptake', work)
        self.assertNotIn('causal_effect', work)

    def test_parent_candidates_must_follow_render_and_child_may_precede_later_parent(self):
        _, snapshot = self.snapshot()
        parent = next(turn for turn in snapshot['session_evidence'] if turn['turn_id']=='p1')
        child = next(turn for turn in snapshot['session_evidence'] if turn['turn_id']=='c1')
        parent['start_ms'] = 230  # After creation, but before the displayed card.
        self.assertEqual(self.work(snapshot)['later_parent_turn_ids'], [])
        parent['start_ms'] = 700  # This later question did not cause the earlier child idea.
        work = self.work(snapshot)
        self.assertEqual(work['later_parent_turn_ids'], ['p1'])
        self.assertEqual(work['later_child_turn_ids'], ['c1'])
        self.assertTrue(work['candidate_evidence_only'])
        child['start_ms'] = 200  # Exact plan-creation boundary is eligible independent evidence.
        self.assertEqual(self.work(snapshot)['later_child_turn_ids'], ['c1'])

    def test_parent_only_review_stays_pending_but_existing_child_response_review_completes_it(self):
        _, snapshot = self.snapshot()
        record = snapshot['learning_history'][0]
        record['reviews'] = [dict(parent_use_turn_ids=['p1'], child_response_turn_ids=[],
                                  observation='The parent asked a question.', causal_effect='NOT_ESTABLISHED')]
        self.assertIsNotNone(self.work(snapshot))
        record['reviews'][0]['child_response_turn_ids'] = ['c1']
        self.assertIsNone(self.work(snapshot))

    def test_oldest_pending_rendered_opportunity_wins_even_when_history_order_changes(self):
        engine, _ = self.snapshot()
        original = engine.reasoner.build

        def later_plan(snapshot):
            output = original(snapshot)
            output['guidance']['message'] = 'Choose a second comparison that could test your explanation in a different setting.'
            return output

        engine.reasoner.build = later_plan
        second = engine.decide(800)
        self.assertTrue(second.get('issued'), second)
        engine.acknowledge_render(second['display_id'], 850)
        engine.push(event('c2', 'There could be another way to move it.', start=1000))
        snapshot = engine.state.snapshot(1200)
        first_id = snapshot['learning_history'][0]['opportunity_id']
        second_id = snapshot['learning_history'][1]['opportunity_id']
        snapshot['learning_history'].reverse()
        self.assertEqual(self.work(snapshot)['opportunity_id'], first_id)
        old = next(row for row in snapshot['learning_history'] if row['opportunity_id']==first_id)
        old['reviews'] = [dict(parent_use_turn_ids=[], child_response_turn_ids=['c1'],
                              observation='An observed response.', causal_effect='NOT_ESTABLISHED')]
        self.assertEqual(self.work(snapshot)['opportunity_id'], second_id)

    def test_id_bounds_preserve_oldest_missing_child_and_latest_evidence_without_dropping_text(self):
        engine = self.engine()
        for index in range(1, 10):
            engine.push(event(f'p{index}', f'Parent question {index}', role='PARENT', start=300+index*400))
            engine.push(event(f'c{index}', f'Child observation {index}', start=500+index*400))
        snapshot = engine.state.snapshot(5000)
        before = deepcopy(snapshot)
        packet = coaching_request_context(snapshot)
        self.assertEqual(packet['learning_followup_work']['later_parent_turn_ids'], ['p1', 'p2', 'p8', 'p9'])
        self.assertEqual(packet['learning_followup_work']['later_child_turn_ids'], ['c1', 'c2', 'c8', 'c9'])
        self.assertEqual([turn['text'] for turn in packet['session_evidence']],
                         [turn['text'] for turn in snapshot['session_evidence']])
        self.assertEqual(snapshot, before)

    def test_projection_and_returned_work_do_not_mutate_evidence_or_turn_versions(self):
        _, snapshot = self.snapshot()
        before = deepcopy(snapshot)
        packet = coaching_request_context(snapshot)
        packet['learning_followup_work']['later_child_turn_ids'].append('invented')
        self.assertEqual(snapshot, before)
        self.assertEqual(self.work(snapshot)['later_child_turn_ids'], ['c1'])

    def test_review_before_plan_changes_property_order_without_changing_schema_constraints(self):
        def no_descriptions(value):
            if isinstance(value, dict):
                return {key:no_descriptions(item) for key,item in value.items() if key!='description'}
            if isinstance(value, list):
                return [no_descriptions(item) for item in value]
            return value

        original = ATTENTIVE_GUIDANCE_SCHEMA['properties']['learning_update']
        for schema in (ATTENTIVE_GUIDED_SCHEMA, DURABLE_GUIDED_SCHEMA, PACED_GUIDED_SCHEMA, PREPARED_GUIDED_SCHEMA):
            with self.subTest(schema=id(schema)):
                update = schema['properties']['learning_update']
                self.assertEqual(list(update['properties']), ['review', 'plan'])
                self.assertEqual(no_descriptions(update), no_descriptions(original))
                self.assertEqual(update['required'], original['required'])

    def test_candidate_work_does_not_force_a_review_or_guidance_output(self):
        _, snapshot = self.snapshot()
        self.assertIsNotNone(self.work(snapshot))
        output = empty_attentive_guidance(snapshot)
        validate_guidance(output, snapshot)
        with patch.dict('os.environ', {'OPENAI_API_KEY':'OFFLINE_NOT_A_KEY'}):
            reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False)
        response = dict(output, speaker_assignments=[], guidance_change=None)
        with patch.object(reasoner.provider, 'reason', return_value=response) as provider:
            parsed = reasoner.reason(snapshot)
        provider.assert_called_once()
        self.assertTrue(provider.call_args.args[0]['learning_followup_work']['candidate_evidence_only'])
        self.assertIsNone(parsed['guidance'])
        self.assertIsNone(parsed['learning_update'])


if __name__ == '__main__':
    unittest.main()
