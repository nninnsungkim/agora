"""Normal stack generation over long conversations with authored provider responses."""
from copy import deepcopy
import os
import unittest
from unittest.mock import patch

from src.ede import context
from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.references import referenced_turn_ids
from src.ede.state import ConversationState
from tests.test_coaching_preparation import event


class GenerationEvidenceWindowTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-only'}):
            self.reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False)
        self.state = ConversationState('pilot-evidence', 'Which explanation fits?')
        self.engine = Engine(self.state, self.reasoner, stack_enabled=True)
        self.addCleanup(self.engine.close)
        self.engine.controls(consent_active=True, context_consent_active=True)
        for i in range(76):
            self.engine.push(event(f't{i}', f'Observation number {i}.', start=i * 200,
                                   role='CHILD' if i % 2 else 'PARENT'))
        self.state.session_brief = {'parent_request':'Why does the same bell sound different outside?'}
        self.policy = {'cadence_is_target':True, 'fresh_contribution_required':True}

    def snapshot(self):
        return dict(self.state.snapshot(15500), delivery_policy=self.policy)

    def prepare(self, snapshot, **changes):
        self.packet = None
        def response(packet, **options):
            self.packet = packet
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id')
            return dict(result, speaker_assignments=[], stack_updates=None, context_update=None, **changes)
        with patch.object(self.reasoner.provider,'request',side_effect=response) as send:
            result = self.engine.prepare_snapshot(snapshot)
        self.assertEqual(send.call_count, 1)
        return result

    def test_long_wire_keeps_verbatim_sources_and_logs_discontinuities(self):
        snapshot = self.snapshot()
        snapshot['interaction_context'] = dict(
            open_question=dict(question='Could a wall account for it?', evidence_turn_ids=['t32']),
            child_idea_turn_ids=['t7'], parent_contribution_turn_ids=['t4'], steps=[],
            reviewed_through_turn_id='t51')
        snapshot['guidance_stack'] = [dict(display_id='kept',guidance=dict(
            message='Which comparison would isolate the wall?',evidence_turn_ids=['t18']))]
        snapshot['session_evidence'][-1]['overlap_with_turn_id'] = 't41'
        snapshot['session_evidence'][41]['overlap_with_turn_id'] = 't19'
        full = self.reasoner.build_context(snapshot)
        before = deepcopy(snapshot)
        draft = self.prepare(snapshot)
        self.assertIsNone(draft['error'])
        sent, all_turns = self.packet['session_evidence'], full['session_evidence']
        retained = {turn['turn_id'] for turn in sent}
        pinned = {tid for key,item in full.items() if key != 'session_evidence'
                  for tid in referenced_turn_ids(item, key)}
        self.assertTrue(retained.issuperset(pinned & {turn['turn_id'] for turn in all_turns}))
        self.assertTrue(retained.issuperset({'t4','t7','t18','t19','t32','t41','t51'}))
        self.assertEqual(sent, [t for t in all_turns if t['turn_id'] in retained])
        self.assertEqual(sent[-24:], all_turns[-24:])
        self.assertGreater(len(all_turns), len(sent))
        self.assertEqual(self.packet['current_inquiry_evidence']['working_note_status'],
                         'MODEL_INTERPRETATION_OF_CITED_TURNS')
        self.assertEqual(self.packet['inquiry_context']['starting_material']['active_topic'],
                         self.state.session_brief['parent_request'])
        spans = self.packet['evidence_window']['continuous_spans']
        positions = {t['turn_id']: i for i,t in enumerate(all_turns)}
        self.assertEqual([t for span in spans for t in all_turns[
            positions[span['first_turn_id']]:positions[span['last_turn_id']]+1]], sent)
        self.assertEqual(before,snapshot)
        self.assertEqual(len(self.state.turns), 76)

    def test_new_activity_does_not_highlight_previous_facilitation(self):
        self.engine.push(event('pivot','다른 이야기를 하고 싶어. 왜 달은 따라오는 것 같지?', start=15400))
        self.engine.confirm_discussion_change('pivot',15500)
        draft = self.prepare({**self.snapshot(),'discussion_boundary':self.engine.discussion_boundary})
        self.assertIsNone(draft['error'])
        self.assertEqual(self.packet['facilitation_exchanges'], [])
        self.assertEqual(self.packet['evidence_window']['current_scope_start_turn_id'],'pivot')
        self.assertEqual([t['turn_id'] for t in self.packet['inquiry_context']['anchor_turns']], ['pivot'])
        self.assertIn('pivot',[t['turn_id'] for t in self.packet['session_evidence']])

    def test_role_attribution_and_small_snapshots_use_full_evidence(self):
        packet = self.reasoner.build_context(self.snapshot())
        for turn in packet['session_evidence']:
            turn.update(speaker=None, role_source='UNASSIGNED')
        self.assertIs(context.generation_evidence_window(packet),packet)
        snapshot = self.snapshot()
        snapshot['session_evidence'] = snapshot['session_evidence'][:12]
        snapshot['latest_turn'] = snapshot['session_evidence'][-1]
        packet = self.reasoner.build_context(snapshot)
        self.assertIs(context.generation_evidence_window(packet),packet)

    def test_historical_evidence_needs_a_current_connection_after_a_confirmed_pivot(self):
        self.engine.push(event('pivot', 'Could we compare the two ideas?', start=15400))
        self.engine.confirm_discussion_change('pivot',15500)
        snapshot = {**self.snapshot(), 'discussion_boundary':self.engine.discussion_boundary}
        # Retain an independent, earlier opportunity for its bookkeeping.
        snapshot['parent_voice'] = {'examples':[{'turn_id':'t4','text':'Observation number 4.'}]}
        def propose(ids):
            return self.prepare(snapshot, guidance=dict(message='Which detail would let us compare them?',
                confidence='HIGH', evidence_turn_ids=ids), learning_update=dict(plan=dict(
                opportunity='Compare the explanations.',intended_child_action='Choose a useful detail.',
                evidence_turn_ids=ids),review=None))
        stale = propose(['t4'])
        self.assertIn('t4',[t['turn_id'] for t in self.packet['session_evidence']])
        self.assertEqual(stale['validation_error'],'GUIDANCE_HAS_NO_CURRENT_INQUIRY_EVIDENCE')
        self.assertIsNone(propose(['t4','pivot'])['error'])

    def test_unassigned_interjection_is_a_cursor_and_does_not_become_an_inquiry_source(self):
        snapshot = self.snapshot()
        snapshot['session_evidence'][66].update(speaker='UNKNOWN',text='Mm.')
        snapshot['interaction_context'] = dict(reviewed_through_turn_id='t66',
            open_question=dict(question='Which explanation fits?', evidence_turn_ids=['t64']),
            child_idea_turn_ids=['t65'], parent_contribution_turn_ids=['t64'])
        focus = self.reasoner.build_context(snapshot)['current_inquiry_evidence']
        self.assertEqual(focus['working_note_reviewed_through_turn_id'],'t66')
        self.assertEqual(focus['open_question_evidence_turn_ids'], ['t64'])
        self.assertEqual(focus['confirmed_since_working_note_turn_ids'], [f't{i}' for i in range(70,76)])
        self.assertNotIn('t66', focus['recent_parent_turn_ids'])

    def test_guessing_a_real_but_unsupplied_turn_cannot_authorize_a_card(self):
        snapshot = self.snapshot()
        before = self.reasoner.build_context(snapshot)
        sent = context.generation_evidence_window(before)['session_evidence']
        tid = next(t['turn_id'] for t in before['session_evidence'] if t not in sent)
        result = self.prepare(snapshot, guidance=dict(message='Which detail matters?', confidence='HIGH',
            evidence_turn_ids=[tid]), learning_update=dict(plan=dict(opportunity='Choose a relevant detail.',
            intended_child_action='Choose one detail.', evidence_turn_ids=[tid]), review=None))
        self.assertEqual(result['error'],'INVALID_REASONER_OUTPUT')
        self.assertFalse(self.engine.commit(result,16000)['displayed'])
