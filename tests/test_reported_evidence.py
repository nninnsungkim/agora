"""Authored controls at the actual generation/parser/Engine/Governor boundary."""
from copy import deepcopy
from unittest import TestCase, skipUnless
from unittest.mock import patch

from evaluations.coaching_loop.lunch_grounding import ARCHIVE
from evaluations.coaching_loop.planned_session_trace import check_archived_grounding
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from tests.test_coaching_preparation import event, proposal
from tests.test_knowledge_guidance import source_context


class EvidenceTests(TestCase):
    def checkpoint(self, message, *, quote=None, requires=False, sources=(), review=None,
                   evidence=('c1',), opportunity=None):
        with patch.dict('os.environ', {'OPENAI_API_KEY':'unused-offline'}):
            coach = GuidedReasoner(allow_paid_api=True, enable_search=False)
        state = ConversationState('grounding-control')
        engine = Engine(state, coach, stack_enabled=True)
        engine.controls(consent_active=True)
        state.knowledge_context = source_context()
        engine.push(event('p1', 'Maybe a neighbor shared their supplies.', role='PARENT'))
        engine.push(event('c1', "If I had a string, I could pull it. I didn't pull it.", start=320))
        if review:
            state.learning_history.append(dict(opportunity_id='old', created_at_ms=0,
                _seen_turn_ids=[], plan=None, reviews=[], invalidated=False, display_id=None))
        snapshot = state.snapshot(1000)
        snapshot['delivery_policy'] = dict(cadence_is_target=True, fresh_contribution_required=True,
                                           due_at_ms=1000, interval_ms=20000, slot_id=1)
        result = proposal(snapshot)
        result.pop('retire_display_id')
        result.update(speaker_assignments=[], stack_updates=[])
        result['guidance'].update(message=message, reported_words=quote, evidence_turn_ids=list(evidence))
        result['safeguards'].update(requires_verified_knowledge=requires, knowledge_source_ids=list(sources))
        result['learning_update']['review'] = review
        if opportunity:
            result['learning_update']['plan'].update(opportunity=opportunity, evidence_turn_ids=list(evidence))
        with patch.object(coach.provider, 'request', return_value=deepcopy(result)) as provider:
            candidate = engine.prepare_snapshot(snapshot)
            decision = engine.commit(candidate, 1000)
            self.assertEqual(provider.call_count, 1)
        return decision, candidate, state

    @skipUnless(ARCHIVE.is_file(), 'Local public lunch transcript is optional.')
    def test_exact_archived_lunch_response_fails_on_the_unsupported_link(self):
        check = check_archived_grounding(ARCHIVE)
        self.assertEqual(check['validation_error'], 'UNSUPPORTED_REPORTED_EVENT')
        self.assertEqual(check['evidence_turn_ids'], ['t83','t86','t87'])

    def test_inference_hypothesis_and_stable_knowledge_can_each_display(self):
        for message in (
            'Could the string already be under tension? What would tell us?',
            'Suppose the neighbor lent you a string. In that case, how could you turn the pull sideways?',
            'A taut string transmits a pull along its length. Which way would yours pull?',
        ):
            with self.subTest(message=message):
                decision, _, _ = self.checkpoint(message)
                self.assertEqual(decision['decision'], 'SHOW')
                self.assertEqual(decision['guidance']['message'], message)

    def test_source_insertion_preserves_conditional_and_negation(self):
        for excerpt, sentence in [('I could pull it', 'If I had a string, I could pull it.'),
                                   ("didn't pull", "I didn't pull it.")]:
            decision, _, _ = self.checkpoint('Your child said [[said]] Which part could you try?',
                                              quote=dict(turn_id='c1',quote=excerpt))
            self.assertEqual(decision['decision'], 'SHOW')
            self.assertIn(sentence,decision['guidance']['message'])
            self.assertEqual(set(decision['guidance']), {'message','evidence_turn_ids','confidence'})

    def test_wrong_speaker_or_invented_quote_cannot_become_a_card(self):
        for message, quote in [('You said [[said]] What could we change?', dict(turn_id='c1',quote='string')),
                               ('Your child said [[said]] Would that work?', dict(turn_id='p1',quote='shared')),
                               ('Your child said [[said]] Was it different?',dict(turn_id='c1',quote='I pulled it.')),
                               ('Your child said [[said]] Which part?', dict(turn_id='c1',quote='pull it.'))]:
            with self.subTest(message=message,quote=quote):
                decision, candidate, _ = self.checkpoint(message,quote=quote)
                self.assertTrue(candidate['validation_error'])
                self.assertNotEqual(decision['decision'],'SHOW')

    def test_unused_reference_does_not_remove_an_independent_move(self):
        question = 'Suppose you could only pull from one side. Where would you stand?'
        decision, _, _ = self.checkpoint(question, quote=dict(turn_id='stale-id',quote='unrelated'))
        self.assertEqual(decision['guidance']['message'], question)
        decision, candidate, _ = self.checkpoint('Your child said “I pulled it.” Which way?',
                                                  quote=dict(turn_id='c1',quote='I pulled it.'))
        self.assertEqual(candidate['validation_error'], 'UNSUPPORTED_REPORTED_WORDS')
        self.assertNotEqual(decision['decision'], 'SHOW')

    def test_unknown_internal_state_is_not_promoted_to_child_observation(self):
        review=dict(opportunity_id='old',parent_use_turn_ids=[],child_response_turn_ids=['c1'],
                    observation='The child lost interest and gave up.')
        _, _, state = self.checkpoint('What could you try with the string?',review=review)
        observation = state.learning_history[0]['reviews'][0]
        self.assertIn("I didn't pull it.",observation['observation'])
        self.assertNotIn('lost interest',observation['observation'])
        self.assertEqual(observation['parent_uptake'],'UNKNOWN')
        self.assertEqual(observation['causal_effect'],'NOT_ESTABLISHED')

    def test_past_episode_does_not_borrow_another_speakers_words(self):
        message = 'The child’s example shows that maybe a neighbor shared their supplies.'
        decision, candidate, _ = self.checkpoint(message,evidence=('p1','c1'))
        self.assertNotEqual(decision['decision'],'SHOW')
        self.assertEqual(candidate['validation_error'],'UNSUPPORTED_REPORTED_EVENT')
        decision, _, state = self.checkpoint('Could the neighbor have supplied something?',
            evidence=('p1','c1'), opportunity='The child reports that a neighbor gave her a string.')
        self.assertEqual(decision['decision'],'SHOW')
        self.assertNotIn('gave her a string',state.learning_history[0]['plan']['opportunity'])

    def test_explicit_testimony_still_works_when_the_source_supports_it(self):
        decision, _, _ = self.checkpoint("The child’s example shows that if I had a string, I could pull it.")
        self.assertEqual(decision['decision'],'SHOW')
        decision, candidate, _ = self.checkpoint("That time, I could pull it.")
        self.assertEqual(candidate['validation_error'],'UNSUPPORTED_REPORTED_EVENT')
        self.assertNotEqual(decision['decision'],'SHOW')

    def test_verified_source_requirement_remains_independent(self):
        for sources, expected in [([], 'DEFER'),(['boe_bank_deposits'],'SHOW')]:
            decision, _, _ = self.checkpoint('A new bank loan creates a matching deposit.',
                                            requires=True,sources=sources)
            self.assertEqual(decision['decision'],expected)
