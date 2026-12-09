"""Local fixtures for research preparation, never a coaching quality benchmark."""
import unittest

from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.state import ConversationState
from src.ede.web_search import cited_excerpt, shareable_family_question
from src.live_coach_context import verified_background, workspace_context
from tests.test_coaching_preparation import Reasoner, event, proposal
from tests.test_research import Provider, response


def lookup(snapshot):
    response = empty_attentive_guidance(snapshot)
    response['knowledge_request'] = dict(question='When do the museum loan terms expire?',
                                         evidence_turn_ids=['c1'], time_sensitive=True)
    return response


class GuidedLookupPreparationTests(unittest.TestCase):
    def setUp(self):
        reasoner = Reasoner()
        reasoner.supports_guidance_stack = reasoner.durable_guidance = reasoner.reference_delivery = True
        reasoner.delivery_interval_ms = 20000
        reasoner.search_provider = self.search = Provider(blocked=True)
        reasoner.build = lookup
        self.engine = Engine(ConversationState('guided-lookup'), reasoner, stack_enabled=True)
        self.addCleanup(self.engine.close)
        self.addCleanup(self.search.release.set)
        self.engine.controls(consent_active=True, context_consent_active=True)
        self.engine.push(event('c1', 'Would the museum have to return it?'))

    def prepare(self, now):
        snapshot = self.engine.state.snapshot(now)
        snapshot['delivery_policy'] = dict(cadence_is_target=True)
        return self.engine.prepare_snapshot(snapshot)

    def collect(self, now):
        self.search.release.set()
        self.engine.research._future.result(timeout=2)
        self.engine.refresh_knowledge(now)

    def test_parent_workspace_gets_one_current_fact_with_no_card_or_followup_generation(self):
        e = self.engine
        e.state.workspace_lookup_enabled = True
        fact = 'Loan duration is set by the agreement.'
        self.search.raw = response(fact)
        e.commit(self.prepare(200), 210)
        self.assertTrue(self.search.entered.wait(1))
        self.assertEqual(verified_background(e, 250), [])
        e.push(event('c2', 'Then who decides how long?', start=280))
        self.collect(310)
        self.assertEqual([row['text'] for row in workspace_context(e, [], 320)['lookup_sources']], [fact])
        self.assertEqual(e.state.display_history, [])
        self.assertEqual(len(e.reasoner.snapshots), 1)
        self.assertEqual(verified_background(e, 60_311), [])
        e.push(event('c1', 'It was a gift.', kind='TRANSCRIPT_CORRECTED'))
        self.assertEqual(verified_background(e, 400), [])

    def test_independent_question_displays_while_fact_lookup_runs(self):
        e = self.engine
        e.state.workspace_lookup_enabled = True
        def both(snap):
            return {**proposal(snap), 'knowledge_request':lookup(snap)['knowledge_request']}
        e.reasoner.build = both
        result = e.commit(self.prepare(200), 210)
        self.assertTrue(result.get('issued'), result['reason_codes'])
        self.assertEqual(result['research_status']['status'], 'PENDING')
        self.assertTrue(self.search.entered.wait(1))
        self.collect(310)
        self.assertEqual(len(verified_background(e, 320)), 1)
        self.assertEqual(e.state.display_history[0]['guidance']['message'], proposal(e.state.snapshot(320))['guidance']['message'])
        e.push(event('p2', 'Where do shadows come from?', role='PARENT', start=400))
        e.confirm_discussion_change('p2', 450)
        self.assertEqual(verified_background(e, 460), [])

    def test_session_permission_and_query_privacy_enforced_independently_of_model(self):
        e = self.engine
        e.state.workspace_lookup_enabled = False
        self.assertEqual(e.commit(self.prepare(200), 210)['reason_codes'], ['FAMILY_WEB_LOOKUP_DISABLED'])
        self.assertEqual(self.search.calls, [])
        e.state.workspace_lookup_enabled = True
        def private_query(snap):
            output = lookup(snap)
            output['knowledge_request']['question'] = 'Where should my daughter bring the documents?'
            return {**output, 'guidance':proposal(snap)['guidance'], 'learning_update':proposal(snap)['learning_update']}
        e.reasoner.build = private_query
        result = e.commit(self.prepare(220), 231)
        self.assertTrue(result.get('issued'), result['reason_codes'])
        self.assertEqual(result['research_status']['reason'], 'LOOKUP_NEEDS_PUBLIC_QUESTION')
        self.assertEqual(self.search.calls, [])
        self.assertFalse(shareable_family_question('What did jo see at the museum?', ['Jo'], []))
        self.assertFalse(shareable_family_question('Would the museum have to return it?', [], list(e.state.turns.values())))

    def test_citation_never_borrows_adjacent_fact_and_requires_indexed_source(self):
        first = 'There are two tracks. [rail]'
        text = first + ' Speed limits differ by gauge. [authority]'
        annotation = dict(start_index=text.index('[authority]'), end_index=len(text))
        self.assertEqual(cited_excerpt(text, annotation, len(first)), 'Speed limits differ by gauge.')
        self.assertEqual(cited_excerpt(text, {}), '')
        self.assertEqual(cited_excerpt(text, annotation), '')
        self.assertEqual(cited_excerpt('Fragment deep inside a sentence.', dict(start_index=9, end_index=22)), '')

    def test_appended_words_can_start_research_but_cannot_display_it(self):
        e = self.engine
        candidate = self.prepare(200)
        e.push(event('c2', 'Let me think', start=210, kind='TRANSCRIPT_PARTIAL'))
        e.controls(child_is_speaking=True, asr_reliability='INSUFFICIENT')
        result = e.commit(candidate, 320)
        self.assertEqual(result['reason_codes'], ['SEARCH_STARTED'])
        self.assertTrue(self.search.entered.wait(1))
        e.push(event('c2', 'Oh! The label has the date.', start=210))
        e.controls(child_is_speaking=False, asr_reliability='ADEQUATE')
        self.collect(350)
        self.assertEqual(e.state.knowledge_context['requested_for_turn_ids'], ['c1'])
        self.assertEqual(e.state.display_history, [])
        e.reasoner.build = empty_attentive_guidance
        self.assertEqual(e.commit(self.prepare(360), 370)['decision'], 'WAIT')
        self.assertEqual(e.reasoner.snapshots[-1]['latest_turn']['turn_id'], 'c2')
        self.assertEqual(e.state.display_history, [])
        e.push(event('c1', 'Actually that was a gift.', kind='TRANSCRIPT_CORRECTED'))
        self.assertEqual(e.state.knowledge_context['notes'], [])

    def test_duplicate_after_a_correction_cannot_launder_pending_source_revision(self):
        e = self.engine
        e.commit(self.prepare(200), 210)
        self.assertTrue(self.search.entered.wait(1))
        e.push(event('c1', 'Is the loan for five years?', kind='TRANSCRIPT_CORRECTED'))
        self.assertEqual(e.commit(self.prepare(300), 310)['reason_codes'], ['DUPLICATE_IN_FLIGHT'])
        self.collect(320)
        self.assertEqual(e.state.research_status['status'], 'RESULT_EVIDENCE_CHANGED')
        self.assertEqual(e.state.knowledge_context['notes'], [])
        self.assertEqual(len(self.search.calls), 1)

    def test_sourced_answer_can_be_shown_without_assigning_the_child_an_action(self):
        engine = self.engine
        self.search.raw = response('The loan agreement says the map returns in June.')
        engine.commit(self.prepare(200), 210)
        self.collect(320)
        def explain(snapshot):
            result = empty_attentive_guidance(snapshot)
            result['guidance'] = dict(message='The loan agreement says the map returns in June.',
                                      confidence='HIGH', evidence_turn_ids=['c1'])
            result['learning_update'] = dict(plan=dict(opportunity='The family wondered whether return was required.',
                evidence_turn_ids=['c1'], intended_child_action=None), review=None)
            result['safeguards'].update(requires_verified_knowledge=True, knowledge_source_ids=['source_1'])
            return result
        engine.reasoner.build = explain
        result = engine.commit(self.prepare(330), 340)
        self.assertTrue(result['issued'], result['reason_codes'])
        self.assertEqual(result['knowledge_sources'][0]['source_id'], 'source_1')

    def test_topic_change_cancels_pending_result_and_rejects_old_evidence_on_fresh_request(self):
        e = self.engine
        e.commit(self.prepare(200), 210)
        self.assertTrue(self.search.entered.wait(1))
        e.push(event('p2', "Let's change the subject. Where do shadows come from?", role='PARENT', start=300))
        self.collect(420)
        self.assertEqual(e.state.knowledge_context['notes'], [])
        result = e.commit(self.prepare(430), 440)
        self.assertEqual(result['reason_codes'], ['LOOKUP_OUTSIDE_CURRENT_INQUIRY'])
        self.assertEqual(len(self.search.calls), 1)

    def test_withdrawal_during_lookup_prevents_installation_after_resume(self):
        e = self.engine
        e.commit(self.prepare(200), 210)
        self.assertTrue(self.search.entered.wait(1))
        e.controls(consent_active=False)
        e.controls(consent_active=True)
        self.collect(320)
        self.assertEqual(e.state.knowledge_context['notes'], [])
        self.assertEqual(e.state.display_history, [])
