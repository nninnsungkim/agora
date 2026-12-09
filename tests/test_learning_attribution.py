"""Attribution chronology and idempotence; authored outputs, not AI ratings."""
from copy import deepcopy
import unittest

from src.ede.contracts import validate_guidance
from tests.test_coaching_preparation import event
from tests.test_durable_guidance import FIRST, guide, ready
from tests.test_learning_feedback import review


class LearningAttributionTests(unittest.TestCase):
    def displayed_plan(self):
        engine = ready()
        engine.reference_delivery = engine.reasoner.reference_delivery = True
        self.addCleanup(engine.close)
        issued = engine.decide(200)
        self.assertTrue(issued.get('issued'), issued)
        engine.acknowledge_render(issued['display_id'], 250)
        return engine, issued['display_id']

    @staticmethod
    def review(snapshot, parent=(), child=(), observation='An authored observation of this exchange.'):
        output = review(snapshot, parent, child, observation)
        output['schema_version'] = 'guidance.v1.5'
        output['attention'] = dict(child_working_turn_ids=[], reflection_exchange_id=None)
        return output

    @staticmethod
    def push(engine, turn_id, text, *, role='CHILD', start=300, end=None, kind='TRANSCRIPT_FINAL'):
        value = event(turn_id, text, role=role, start=start, kind=kind)
        if end is not None:
            value['end_ms'] = end
        engine.push(value)

    def reversed_exchange(self):
        engine, display_id = self.displayed_plan()
        self.push(engine, 'child-before', 'The ends stayed there. The middle bent.', start=300)
        self.push(engine, 'later-parent', 'Is it sliding or bending?', role='PARENT', start=500)
        return engine, display_id

    def test_child_speech_before_every_cited_parent_move_cannot_be_parent_guidance_uptake(self):
        engine, _ = self.reversed_exchange()
        snapshot = engine.state.snapshot(700)
        value = self.review(snapshot, ['later-parent'], ['child-before'])
        with self.assertRaisesRegex(ValueError, '^LEARNING_RESPONSE_PRECEDES_PARENT_USE$'):
            validate_guidance(value, snapshot)

    def test_overlap_is_valid_when_child_begins_after_parent_started(self):
        engine, _ = self.displayed_plan()
        self.push(engine, 'parent', 'Is it sliding, or is the middle bending?',
                  role='PARENT', start=300, end=900)
        self.push(engine, 'child', 'Bending. The ends stayed there.', start=600, end=750)
        engine.reasoner.build = lambda s: self.review(s, ['parent'], ['child'],
            'The child distinguishes the two possibilities before the parent finishes speaking.')
        result = engine.decide(1000)
        self.assertEqual(result['decision'], 'WAIT')
        self.assertIsNone(result.get('error'))
        outcome = engine.state.learning_history[0]['reviews'][0]
        self.assertEqual(outcome['parent_uptake'], 'EVIDENCE_OF_USE')
        self.assertEqual(outcome['child_response'], 'OBSERVED')
        self.assertEqual(outcome['causal_effect'], 'NOT_ESTABLISHED')

    def test_multiple_parent_moves_use_first_start_and_any_earlier_child_invalidates_link(self):
        engine, _ = self.displayed_plan()
        self.push(engine, 'parent-1', 'What is changing?', role='PARENT', start=300)
        self.push(engine, 'child-between', 'The ends are not moving.', start=500)
        self.push(engine, 'parent-2', 'What about the middle?', role='PARENT', start=700)
        snapshot = engine.state.snapshot(1000)
        validate_guidance(self.review(snapshot, ['parent-2', 'parent-1'], ['child-between']), snapshot)
        self.push(engine, 'child-earlier', 'I can see the middle.', start=260, end=290)
        snapshot = engine.state.snapshot(1100)
        with self.assertRaisesRegex(ValueError, '^LEARNING_RESPONSE_PRECEDES_PARENT_USE$'):
            validate_guidance(self.review(snapshot, ['parent-1', 'parent-2'],
                                          ['child-between', 'child-earlier']), snapshot)

    def test_independent_child_progress_can_be_observed_without_a_parent_uptake_link(self):
        engine, display_id = self.reversed_exchange()
        engine.reasoner.build = lambda s: self.review(s, child=['child-before'],
            observation='The child independently distinguished bending from slipping.')
        result = engine.decide(700)
        self.assertEqual(result['decision'], 'WAIT')
        self.assertIsNone(result.get('error'))
        observation = engine.state.learning_history[0]['reviews'][0]
        self.assertEqual(observation['parent_use_turn_ids'], [])
        self.assertEqual(observation['parent_uptake'], 'UNKNOWN')
        self.assertEqual(observation['child_response'], 'OBSERVED')
        self.assertEqual(observation['causal_effect'], 'NOT_ESTABLISHED')
        self.assertEqual(engine.state.active_card['display_id'], display_id)

    def test_bad_attribution_annotation_is_discarded_without_losing_valid_new_guidance(self):
        engine, display_id = self.reversed_exchange()
        message = 'Compare two shapes made from the same amount of paper before choosing your next fold.'

        def next_card(snapshot):
            output = guide(snapshot, message, replace=True)
            output['learning_update']['review'] = self.review(
                snapshot, ['later-parent'], ['child-before'])['learning_update']['review']
            return output

        engine.reasoner.build = next_card
        result = engine.decide(700)
        self.assertTrue(result.get('issued'), result)
        self.assertNotEqual(result['display_id'], display_id)
        self.assertEqual(result['guidance']['message'], message)
        self.assertEqual(result['metadata_issues'], [dict(field='learning_update.review',
            reason='LEARNING_RESPONSE_PRECEDES_PARENT_USE', action='DISCARDED_NOT_COMMITTED')])
        self.assertEqual(engine.state.learning_history[0]['reviews'], [])
        self.assertEqual(len(engine.state.learning_history), 2)
        self.assertEqual(len(engine.reasoner.snapshots), 2)
        self.assertIsNotNone(result.get('original_reasoning'))

    def test_bad_review_only_preserves_current_card_and_does_not_create_a_learning_outcome(self):
        engine, display_id = self.reversed_exchange()
        revision = engine.state.learning_revision
        engine.reasoner.build = lambda s: self.review(s, ['later-parent'], ['child-before'])
        result = engine.decide(700)
        self.assertEqual(result['decision'], 'WAIT')
        self.assertIsNone(result.get('error'))
        self.assertEqual(result['guidance_retained'], display_id)
        self.assertEqual(engine.state.active_card['guidance']['message'], FIRST)
        self.assertEqual(engine.state.learning_history[0]['reviews'], [])
        self.assertEqual(engine.state.learning_revision, revision)
        self.assertEqual(len(engine.reasoner.snapshots), 2)
        self.assertEqual(result['metadata_issues'][0]['reason'], 'LEARNING_RESPONSE_PRECEDES_PARENT_USE')

    def test_rephrasing_and_reordering_same_evidence_does_not_duplicate_observations_or_revision(self):
        engine, _ = self.displayed_plan()
        self.push(engine, 'parent-1', 'What is moving?', role='PARENT', start=300)
        self.push(engine, 'parent-2', 'What would you change?', role='PARENT', start=500)
        self.push(engine, 'child-1', 'Only the middle bent.', start=700)
        self.push(engine, 'child-2', 'I will try a fold.', start=900)
        first = 'The child identified bending and proposed folding.'
        engine.reasoner.build = lambda s: self.review(s, ['parent-1', 'parent-2'],
                                                      ['child-1', 'child-2'], first)
        self.assertEqual(engine.decide(1100)['decision'], 'WAIT')
        revision = engine.state.learning_revision
        original = deepcopy(engine.state.learning_history[0]['reviews'][0])
        for offset, (parents, children, wording) in enumerate([
            (['parent-1', 'parent-2'], ['child-1', 'child-2'], 'A different wording of the same observed exchange.'),
            (['parent-2', 'parent-1'], ['child-2', 'child-1'], 'The same evidence in another order.'),
        ]):
            engine.reasoner.build = lambda s, p=parents, c=children, w=wording: self.review(s, p, c, w)
            result = engine.decide(1200 + offset * 100)
            self.assertEqual(result['decision'], 'WAIT')
            self.assertIsNone(result.get('error'))
            self.assertEqual(engine.state.learning_revision, revision)
            self.assertEqual(engine.state.learning_history[0]['reviews'], [original])

    def test_new_child_evidence_can_extend_parent_only_review_and_then_extend_again(self):
        engine, _ = self.displayed_plan()
        self.push(engine, 'parent', 'What is moving?', role='PARENT', start=300)
        engine.reasoner.build = lambda s: self.review(s, ['parent'], [], 'The parent used the offered distinction.')
        engine.decide(500)
        revision = engine.state.learning_revision
        self.assertEqual(engine.state.learning_history[0]['reviews'][0]['child_response'], 'UNKNOWN')
        self.push(engine, 'child-1', 'Only the middle bent.', start=600)
        engine.reasoner.build = lambda s: self.review(s, ['parent'], ['child-1'],
                                                      'The child distinguished the middle from the ends.')
        engine.decide(800)
        self.assertEqual(engine.state.learning_revision, revision + 1)
        self.assertEqual(len(engine.state.learning_history[0]['reviews']), 2)
        self.push(engine, 'child-2', 'The fold will be the only change.', start=900)
        engine.reasoner.build = lambda s: self.review(s, ['parent'], ['child-1', 'child-2'],
                                                      'The child also specified what to keep unchanged.')
        engine.decide(1100)
        self.assertEqual(engine.state.learning_revision, revision + 2)
        observations = engine.state.learning_history[0]['reviews']
        self.assertEqual(len(observations), 3)
        self.assertTrue(all(row['causal_effect'] == 'NOT_ESTABLISHED' for row in observations))

    def test_duplicate_turn_ids_remain_invalid_instead_of_being_normalized_to_a_set(self):
        engine, _ = self.displayed_plan()
        self.push(engine, 'parent', 'What is moving?', role='PARENT', start=300)
        self.push(engine, 'child', 'Only the middle.', start=500)
        snapshot = engine.state.snapshot(700)
        for parents, children in [(['parent', 'parent'], ['child']), (['parent'], ['child', 'child'])]:
            with self.subTest(parent=parents, child=children), self.assertRaisesRegex(
                    ValueError, '^INVALID_LEARNING_EVIDENCE$'):
                validate_guidance(self.review(snapshot, parents, children), snapshot)

    def test_correction_reassignment_and_deletion_invalidate_existing_and_pending_attribution(self):
        for kind in ('TRANSCRIPT_CORRECTED', 'SPEAKER_REASSIGNED', 'TRANSCRIPT_RETRACTED'):
            with self.subTest(kind=kind):
                engine, _ = self.displayed_plan()
                self.push(engine, 'parent', 'What is moving?', role='PARENT', start=300)
                self.push(engine, 'child', 'Only the middle.', start=500)
                engine.reasoner.build = lambda s: self.review(s, ['parent'], ['child'])
                engine.decide(700)
                self.assertEqual(len(engine.state.learning_history[0]['reviews']), 1)
                pending = engine.prepare(750)
                self.push(engine, 'child', 'Actually the ends slipped.', role='PARENT', start=500, kind=kind)
                self.assertEqual(engine.state.snapshot(800)['learning_history'], [])
                self.assertTrue(engine.state.learning_history[0]['invalidated'])
                result = engine.commit(pending, 850)
                self.assertFalse(result.get('issued'))
                self.assertIsNotNone(result.get('error'))
                self.assertIsNone(engine.state.active_card)
                self.assertEqual(len(engine.state.learning_history[0]['reviews']), 1)


if __name__ == '__main__':
    unittest.main()
