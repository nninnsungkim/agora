"""Inquiry context and card lifecycle with authored judgments, not AI quality.

Published tree turns identify the observed regression. Fixture relation labels
exercise transport and delivery only; they cannot establish semantic accuracy.
"""
from copy import deepcopy
import unittest
from unittest.mock import patch

from src.coaching_jobs import CoachingJobs
from src.ede.context import coaching_request_context
from src.ede.contracts import empty_attentive_guidance
from src.ede.discussion_scope import scope_packet
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from tests.test_coaching_preparation import event
from tests.test_coaching_relevance import Checker


ROOT_QUESTION = 'Where did the first tree come from?'
GENERATIONS = (
    'Trees grow from seeds, and trees can make seeds—but what about the first tree? '
    'Long before today’s trees, there were other kinds of plants, and plants changed '
    'over many generations. Could that help explain where the first tree came from?')
FLOWERS = (
    'Your child’s flower idea can apply to trees too: apple trees have blossoms, and '
    'apples develop from those flowers. How might the blossom and the seeds inside '
    'the apple be connected?')
EXTENSION = (
    'Compare two explanations: one tree growing from a seed, and a population changing '
    'across generations. Which explains a new tree, and which might explain a new kind?')
TREE_INTENT = dict(
    opportunity='How the first tree arose remains open; earlier plants changing over generations offers another explanation.',
    intended_child_action='Consider how a tree might have arisen from earlier plants and what questions that raises about seeds.',
    evidence_turn_ids=['t2', 't3'])
TREE_TURNS = (
    ('t1', 'Is that how trees normally grow, you need seeds?', 'PARENT'),
    ('t2', 'And where do seeds come from?', 'PARENT'),
    ('t3', 'The ground.', 'CHILD'),
    ('t4', "The seeds grow in the ground, don't they?", 'PARENT'),
    ('t5', 'Yeah.', 'CHILD'),
    ('t6', 'But before they get to the ground, what makes the seeds?', 'PARENT'),
    ('t7', 'Flowers.', 'CHILD'),
    ('t8', 'Think of the seed that would make a tree.', 'PARENT'),
    ('t9', 'xxx seed.', 'CHILD'),
)


class InquiryRetentionTests(unittest.TestCase):
    def tree_engine(self):
        reasoner = Checker()
        reasoner.durable_guidance = True
        reasoner.review_interval_ms = 15000
        reasoner.reference_delivery = True
        reasoner.replacement_enabled = True
        reasoner.guidance_change = None
        state = ConversationState('inquiry-retention', topic=ROOT_QUESTION)
        state.session_brief = dict(opening_question=ROOT_QUESTION,
                                   opening='A question about the origin of trees.')
        engine = Engine(state, reasoner, require_render_ack=True)
        engine.reference_delivery = True
        engine.replacement_enabled = True
        engine.max_candidate_age_ms = 30000
        engine.controls(consent_active=True, context_consent_active=True)
        self.addCleanup(engine.close)
        self.add_tree_turns(engine, 0, 3)

        def initial(snapshot):
            output = empty_attentive_guidance(snapshot)
            output['guidance'] = dict(message=GENERATIONS, evidence_turn_ids=['t2', 't3'], confidence='HIGH')
            output['learning_update'] = dict(plan=deepcopy(TREE_INTENT), review=None)
            return output

        reasoner.build = initial
        issued = engine.decide(500)
        self.assertTrue(issued.get('issued'), issued)
        engine.acknowledge_render(issued['display_id'], 550)
        return engine, issued['display_id']

    @staticmethod
    def add_tree_turns(engine, start, stop):
        for index in range(start, stop):
            turn_id, text, role = TREE_TURNS[index]
            engine.push(event(turn_id, text, role=role, start=index * 100))

    @staticmethod
    def paced_snapshot(engine, now=2000):
        snapshot = engine.state.snapshot(now)
        snapshot['delivery_policy'] = dict(mode='SCHEDULED_TALKING_POINT',
            fresh_contribution_required=True, interval_ms=20000, slot_id=2, due_at_ms=20500)
        return snapshot

    def prepare_relation(self, engine, relation, *, message=FLOWERS, evidence='t9'):
        def contribution(snapshot):
            engine.reasoner.guidance_change = dict(
                relation=relation, evidence_turn_ids=[evidence],
                contribution='Authored assessment of the still-open inquiry and the existing learning intent.',
                advantage=('A comparison between individual growth and change across populations.'
                           if relation == 'EXTENDS' else
                           'Links flowers with apples as another view of seed formation.'
                           if relation == 'ALTERNATIVE' else None))
            output = empty_attentive_guidance(snapshot)
            output['retire_display_id'] = snapshot['active_guidance']['display_id']
            if message is not None:
                output['guidance'] = dict(message=message, evidence_turn_ids=[evidence], confidence='HIGH')
                output['learning_update'] = dict(plan=dict(
                    opportunity='A fixture contribution beyond the current question.',
                    intended_child_action='Compare explanations for the remaining inquiry.',
                    evidence_turn_ids=[evidence]), review=None)
            return output

        def forbidden(*_):
            raise AssertionError('This lifecycle path must not add a review call')

        engine.reasoner.build = contribution
        engine.reasoner.check_relevance = forbidden
        engine.reasoner.check_discussion_scope = forbidden
        before = len(engine.reasoner.snapshots)
        candidate = engine.prepare_snapshot(self.paced_snapshot(engine))
        self.assertIsNone(candidate.get('error'), candidate)
        self.assertEqual(len(engine.reasoner.snapshots), before + 1)
        return candidate

    def test_generation_and_scope_receive_same_starting_inquiry_and_source_anchors(self):
        engine, _ = self.tree_engine()
        self.add_tree_turns(engine, 3, len(TREE_TURNS))
        snapshot = self.paced_snapshot(engine)
        generated = coaching_request_context(snapshot)
        scoped = scope_packet(snapshot, 't7', candidate_message=GENERATIONS,
                              active_message=GENERATIONS)
        self.assertEqual(generated['inquiry_context'], scoped['inquiry_context'])
        inquiry = generated['inquiry_context']
        self.assertEqual(inquiry['starting_material']['active_topic'], ROOT_QUESTION)
        self.assertEqual(inquiry['starting_material']['opening_question'], ROOT_QUESTION)
        self.assertEqual([turn['turn_id'] for turn in inquiry['anchor_turns']], ['t1', 't2', 't3'])
        self.assertEqual(generated['active_guidance']['learning_intent'], TREE_INTENT)
        self.assertEqual([turn['text'] for turn in generated['session_evidence']],
                         [turn[1] for turn in TREE_TURNS])

    def test_starting_inquiry_survives_recent_six_turn_cutoff_without_rewriting_speech(self):
        engine, _ = self.tree_engine()
        self.add_tree_turns(engine, 3, len(TREE_TURNS))
        engine.push(event('t10', 'xxx seed.', role='PARENT', start=900))
        engine.push(event('t11', 'What about one we would find in this country?',
                          role='PARENT', start=1000))
        snapshot = self.paced_snapshot(engine)
        before = deepcopy(snapshot)
        packet = scope_packet(snapshot, 't10', candidate_message=GENERATIONS)
        self.assertNotIn('t1', [turn['turn_id'] for turn in packet['previous_turns']])
        self.assertEqual(packet['inquiry_context']['anchor_turns'][0]['turn_id'], 't1')
        self.assertEqual(packet['inquiry_context']['starting_material']['active_topic'], ROOT_QUESTION)
        self.assertEqual(snapshot, before)

    def test_actual_worker_forwards_root_with_the_candidate_suffix_without_extra_reasoning(self):
        engine, _ = self.tree_engine()
        self.add_tree_turns(engine, 3, len(TREE_TURNS))
        candidate = self.prepare_relation(engine, 'EXTENDS', message=EXTENSION)
        engine.push(event('more', 'An acorn.', start=2100))
        jobs = CoachingJobs(engine)
        self.addCleanup(jobs.close)
        before = len(engine.reasoner.snapshots)
        packet = jobs._scope_packet(candidate)
        self.assertEqual(packet['inquiry_context']['starting_material']['active_topic'], ROOT_QUESTION)
        self.assertEqual([turn['turn_id'] for turn in packet['inquiry_context']['anchor_turns']],
                         ['t1', 't2', 't3'])
        self.assertEqual([turn['turn_id'] for turn in packet['new_turns']], ['more'])
        self.assertEqual(packet['candidate_message'], EXTENSION)
        self.assertEqual(len(engine.reasoner.snapshots), before)

    def test_added_root_does_not_force_a_same_verdict_or_add_another_provider_request(self):
        engine, _ = self.tree_engine()
        engine.push(event('new-task', 'The outside of this glass has water on it.',
                          role='PARENT', start=1000))
        packet = scope_packet(self.paced_snapshot(engine), 't3', candidate_message=GENERATIONS)
        changed = dict(state_version=packet['state_version'],
                       changed_at_turn_id='new-task', recap_turn_id=None)
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fixture-not-a-key'}, clear=True):
            reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False)
        with patch.object(reasoner.provider, 'request', return_value=changed) as request:
            result = reasoner.check_discussion_scope(packet)
        self.assertEqual(result, changed)
        request.assert_called_once()
        self.assertEqual(request.call_args.args[0], packet)

    def test_scope_root_anchors_cannot_read_beyond_the_actual_candidate_prefix(self):
        from src.ede.discussion_scope import inquiry_context
        engine, _ = self.tree_engine()
        self.add_tree_turns(engine, 3, len(TREE_TURNS))
        limited = inquiry_context(self.paced_snapshot(engine), through_turn_id='t2')
        self.assertEqual([turn['turn_id'] for turn in limited['anchor_turns']], ['t1', 't2'])
        self.assertNotIn('Flowers.', str(limited))
        self.assertNotIn('xxx seed.', str(limited))

    def test_true_boundary_resets_anchors_and_excludes_old_starting_material(self):
        engine, _ = self.tree_engine()
        engine.push(event('wet-glass', 'The outside of this glass is wet. Where did it come from?',
                          role='PARENT', start=1000))
        engine.push(event('explanation', 'Maybe the water went through the glass.', start=1200))
        engine.push(event('follow-up', 'How could we check that explanation?', role='PARENT', start=1400))
        engine.confirm_discussion_change('wet-glass', 1500)
        snapshot = self.paced_snapshot(engine)
        snapshot['discussion_boundary'] = dict(turn_id='wet-glass', kind='MODEL_CONFIRMED')
        generation = coaching_request_context(snapshot)['inquiry_context']
        packet = scope_packet(snapshot, 'explanation', boundary_turn_id='wet-glass')
        self.assertIsNone(generation['starting_material'])
        self.assertEqual(generation['boundary_turn_id'], 'wet-glass')
        self.assertEqual([turn['turn_id'] for turn in generation['anchor_turns']],
                         ['wet-glass', 'explanation', 'follow-up'])
        self.assertEqual([turn['turn_id'] for turn in packet['inquiry_context']['anchor_turns']],
                         ['wet-glass', 'explanation'])
        self.assertNotIn(ROOT_QUESTION, str(packet['inquiry_context']))

    def test_paced_alternative_does_not_evict_unresolved_generations_insight(self):
        engine, display_id = self.tree_engine()
        self.add_tree_turns(engine, 3, len(TREE_TURNS))
        candidate = self.prepare_relation(engine, 'ALTERNATIVE')
        engine.push(event('more', 'An acorn.', start=2100))
        result = engine.commit(candidate, 2300)
        self.assertFalse(result.get('issued'))
        self.assertEqual(engine.state.active_card['display_id'], display_id)
        self.assertEqual(engine.state.active_card['guidance']['message'], GENERATIONS)
        self.assertNotIn('retired_at_ms', engine.state.display_history[0])
        self.assertEqual(len(engine.state.display_history), 1)
        self.assertEqual(engine.reasoner.checks, [])

    def test_actual_extension_replaces_atomically_while_same_inquiry_continues(self):
        engine, display_id = self.tree_engine()
        self.add_tree_turns(engine, 3, len(TREE_TURNS))
        candidate = self.prepare_relation(engine, 'EXTENDS', message=EXTENSION)
        engine.push(event('more', 'An acorn.', start=2100))
        result = engine.commit(candidate, 2300)
        self.assertTrue(result.get('issued'), result)
        self.assertNotEqual(result['display_id'], display_id)
        self.assertEqual(engine.state.active_card['guidance']['message'], EXTENSION)
        self.assertEqual(engine.state.display_history[0]['retired_at_ms'], 2300)
        engine.acknowledge_render(result['display_id'], 2350)
        self.assertEqual(engine.state.display_history[-1]['rendered_at_ms'], 2350)
        self.assertEqual(engine.reasoner.checks, [])

    def test_outdated_task_removes_old_card_without_a_successor_or_extra_review(self):
        engine, _ = self.tree_engine()
        self.add_tree_turns(engine, 3, len(TREE_TURNS))
        engine.push(event('new-task', 'This glass has drops outside even though we did not spill anything.',
                          role='PARENT', start=1500))
        candidate = self.prepare_relation(engine, 'OUTDATED', message=None, evidence='new-task')
        engine.push(event('new-explanation', 'I think it came through the glass.', start=2100))
        result = engine.commit(candidate, 2300)
        self.assertFalse(result.get('issued'))
        self.assertTrue(result['replacement_decision']['retire'])
        self.assertIsNone(engine.state.active_card)
        self.assertEqual(engine.state.display_history[0]['retired_at_ms'], 2300)
        self.assertEqual(len(engine.state.display_history), 1)
        self.assertEqual(engine.reasoner.checks, [])

    def test_inquiry_context_never_overrides_correction_role_deletion_or_withdrawal(self):
        for change in ('TRANSCRIPT_CORRECTED', 'SPEAKER_REASSIGNED', 'TRANSCRIPT_RETRACTED', 'withdraw'):
            with self.subTest(change=change):
                engine, _ = self.tree_engine()
                self.add_tree_turns(engine, 3, len(TREE_TURNS))
                candidate = self.prepare_relation(engine, 'EXTENDS', message=EXTENSION)
                if change == 'withdraw':
                    engine.controls(consent_active=False)
                else:
                    engine.push(event('t3', 'I said a piece of another plant.', role='PARENT',
                                      start=200, kind=change))
                self.assertIsNone(engine.state.active_card)
                result = engine.commit(candidate, 2300)
                self.assertFalse(result.get('issued'))
                self.assertIsNone(result.get('replacement_decision'))
                self.assertEqual(len(engine.state.display_history), 1)

    def test_invalidated_active_intent_is_not_reintroduced_by_inquiry_context(self):
        engine, _ = self.tree_engine()
        snapshot = self.paced_snapshot(engine)
        snapshot['learning_history'][0]['invalidated'] = True
        packet = coaching_request_context(snapshot)
        self.assertNotIn('learning_intent', packet.get('active_guidance', {}))
        self.assertNotIn(TREE_INTENT['intended_child_action'], str(packet['inquiry_context']))


if __name__ == '__main__':
    unittest.main()
