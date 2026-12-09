"""Evidence consistency under authored judgments; not a semantic quality test."""
from copy import deepcopy
import unittest

from src.ede.nudge import validate_review
from tests.test_coaching_preparation import event
from tests.test_deep_nudges import authored_review, held_draft


def claim(statement, tid, quote):
    return dict(statement=statement, evidence=[dict(turn_id=tid, quote=quote)])


class NudgeEvidenceTests(unittest.TestCase):
    def situation(self, words, *, role='CHILD'):
        engine, _ = held_draft()
        engine.push(event('c2', words, role=role, start=400))
        return engine, engine.state.snapshot(600), engine.preparation.records[0]

    def test_intended_only_cannot_support_demonstrated_progress_wait(self):
        words = "I'm leaving them loose until I know what I want to compare."
        engine, snapshot, record = self.situation(words)
        value = authored_review(snapshot, record, 'WAIT')
        value['interaction']['intended'] = claim('The child intends to choose a comparison.', 'c2', words)
        value['interaction']['unresolved'] = claim('The comparison is still undecided.', 'c2', words)
        value['wait_basis'] = 'DEMONSTRATED_PROGRESS'
        with self.assertRaisesRegex(ValueError, 'PROGRESS_WAIT_REQUIRES_DEMONSTRATION'):
            validate_review(value, snapshot, record)
        # Lack of visible progress does not require an interruption.
        value['wait_basis'] = 'THINKING_SPACE'
        validate_review(value, snapshot, record)
        engine.reasoner.checker = lambda *_: deepcopy(value)
        result = engine.decide(600)
        self.assertEqual(result['reason_codes'], ['RELEVANCE_WAIT'])
        self.assertFalse(result.get('issued', False))
        self.assertEqual(engine.state.display_history, [])
        self.assertEqual(len(engine.preparation.records), 1)

    def test_concrete_design_can_ground_wait_without_claiming_a_completed_trial(self):
        words = "I'll compare foil and cardboard at the seats, keeping the rest alike."
        engine, snapshot, record = self.situation(words)
        value = authored_review(snapshot, record, 'WAIT')
        value['interaction']['demonstrated'] = claim(
            'The child has specified the comparison and the controlled conditions.', 'c2', words)
        value['interaction']['intended'] = claim('The test is planned, not yet completed.', 'c2', words)
        value['wait_basis'] = 'DEMONSTRATED_PROGRESS'
        validate_review(value, snapshot, record)
        engine.reasoner.checker = lambda *_: deepcopy(value)
        result = engine.decide(600)
        self.assertEqual(result['reason_codes'], ['RELEVANCE_WAIT'])
        self.assertEqual(engine.state.display_history, [])
        self.assertEqual(engine.state.learning_history, [])

    def test_parent_question_can_protect_thinking_space_without_demonstrated_progress(self):
        words = 'What would you need to hold the same to make that test fair?'
        engine, snapshot, record = self.situation(words, role='PARENT')
        value = authored_review(snapshot, record, 'WAIT')
        value['interaction']['unresolved'] = claim('A parent question is awaiting the child.', 'c2', words)
        value['reason'] = 'Authored choice to leave room after the question, not a claim of progress.'
        validate_review(value, snapshot, record)
        engine.reasoner.checker = lambda *_: deepcopy(value)
        result = engine.decide(600)
        self.assertEqual(result['reason_codes'], ['RELEVANCE_WAIT'])
        self.assertFalse(result.get('issued', False))

    def test_claims_require_exact_reliable_source_quotes_and_child_progress(self):
        words = 'I will use the same block to keep both magnets at the same height.'
        _, snapshot, record = self.situation(words)
        for kind in ('demonstrated', 'intended', 'unresolved'):
            for quote, tid in [('invented words', 'c2'), (words, 'missing'), ('   ', 'c2')]:
                with self.subTest(kind=kind, quote=quote, tid=tid):
                    value = authored_review(snapshot, record, 'WAIT')
                    value['interaction'][kind] = claim('Authored claim.', tid, quote)
                    with self.assertRaisesRegex(ValueError, 'INVALID_INTERACTION_QUOTE'):
                        validate_review(value, snapshot, record)
        parent_snapshot = deepcopy(snapshot)
        parent_snapshot['session_evidence'][-1]['speaker'] = 'PARENT'
        value = authored_review(parent_snapshot, record, 'WAIT')
        value['interaction']['demonstrated'] = claim('The child designed a control.', 'c2', words)
        with self.assertRaisesRegex(ValueError, 'PROGRESS_REQUIRES_CHILD_EVIDENCE'):
            validate_review(value, parent_snapshot, record)
        unreliable = deepcopy(snapshot)
        unreliable['session_evidence'][0]['asr_confidence'] = 0.1
        value = authored_review(unreliable, record, 'WAIT')
        value['interaction']['intended'] = claim('An earlier comparison.', 'c1',
            unreliable['session_evidence'][0]['text'])
        with self.assertRaisesRegex(ValueError, 'INVALID_INTERACTION_QUOTE'):
            validate_review(value, unreliable, record)

    def test_recap_without_an_identified_addition_cannot_be_approved(self):
        engine, snapshot, record = self.situation('Fair could mean everyone gets to help.')
        for empty in (None, '', '   '):
            with self.subTest(addition=empty):
                value = authored_review(snapshot, record)
                value['contribution']['addition'] = empty
                with self.assertRaisesRegex(ValueError, 'APPROVAL_REQUIRES_ADDED_VALUE'):
                    validate_review(value, snapshot, record)
        value['contribution']['addition'] = None
        engine.reasoner.checker = lambda *_: deepcopy(value)
        result = engine.decide(600)
        self.assertEqual(result['error'], 'INVALID_RELEVANCE_CHECK')
        self.assertFalse(result.get('issued', False))
        self.assertEqual(engine.state.learning_history, [])

    def test_insight_only_in_review_rationale_cannot_justify_display(self):
        _, snapshot, record = self.situation('Fair could mean everyone gets to help.')
        value = authored_review(snapshot, record)
        value['contribution']['addition'] = 'A method for testing a rule against its purpose.'
        value['contribution']['message_excerpt'] = 'test the rule against what it is meant to achieve'
        value['reason'] = 'The parent could learn a reusable method from this explanation.'
        with self.assertRaisesRegex(ValueError, 'ADDED_VALUE_MUST_BE_IN_MESSAGE'):
            validate_review(value, snapshot, record)

    def test_valid_message_evidence_still_cannot_survive_source_correction(self):
        words = 'I will keep the same car and compare just the ramps.'
        engine, snapshot, record = self.situation(words)
        value = authored_review(snapshot, record)
        value['interaction']['demonstrated'] = claim('A controlled comparison was designed.', 'c2', words)
        validate_review(value, snapshot, record)
        engine.reasoner.checker = lambda *_: deepcopy(value)
        candidate = engine.prepare(600)
        engine.push(event('c2', 'Actually I changed both the car and the ramp.', start=400,
            kind='TRANSCRIPT_CORRECTED'))
        result = engine.commit(candidate, 800)
        self.assertFalse(result.get('issued', False))
        self.assertEqual(engine.state.display_history, [])
        self.assertEqual(engine.preparation.records, [])
        changed = engine.state.snapshot(900)
        value['state_version'] = changed['state_version']
        with self.assertRaisesRegex(ValueError, 'INVALID_INTERACTION_QUOTE'):
            validate_review(value, changed, record)

    def test_wait_basis_is_consistent_without_forcing_a_card(self):
        _, snapshot, record = self.situation('I am still deciding.')
        for basis in ('THINKING_SPACE', 'UNCERTAIN'):
            value = authored_review(snapshot, record, 'WAIT')
            value['wait_basis'] = basis
            validate_review(value, snapshot, record)
        value['wait_basis'] = None
        with self.assertRaisesRegex(ValueError, 'WAIT_REQUIRES_BASIS'):
            validate_review(value, snapshot, record)
        value = authored_review(snapshot, record, 'DROP')
        value['wait_basis'] = 'THINKING_SPACE'
        with self.assertRaisesRegex(ValueError, 'WAIT_BASIS_WITHOUT_WAIT'):
            validate_review(value, snapshot, record)


if __name__ == '__main__':
    unittest.main()
