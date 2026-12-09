"""Authored nudge reviews verify lifecycle and contracts, not educational quality."""
from copy import deepcopy
import io
import json
from threading import Event
import unittest
from unittest.mock import patch

from src.coaching_jobs import CoachingJobs
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.nudge import packet, validate_review
from src.ede.reasoner import ProviderError
from src.ede.state import ConversationState
from tests.test_coaching_preparation import Reasoner, event, proposal
from tests.test_knowledge_guidance import source_context


def authored_review(snapshot, record, verdict='KEEP'):
    response = deepcopy(record['_reasoning']) if verdict in ('KEEP', 'REFRAME') else None
    if response:
        response['state_version'] = snapshot['state_version']
        response['learning_update']['review'] = None
        if verdict == 'REFRAME':
            response['guidance']['message'] = (
                'If you return to those ramps later, let them choose what a fair comparison needs.')
            response['learning_update']['plan'] = dict(
                opportunity='An earlier comparison can become a child-designed investigation.',
                intended_child_action='Decide whether and how to revisit the comparison.',
                evidence_turn_ids=['c1'])
    return dict(state_version=snapshot['state_version'], verdict=verdict,
        interaction=dict(demonstrated=None, intended=None, unresolved=None),
        contribution=dict(already_available='The authored conversation supplies an unfinished comparison.',
            addition='An authored comparison strategy for lifecycle testing.' if response else None,
            message_excerpt=response['guidance']['message'] if response else None,
            child_work_remaining='The child chooses how to investigate.' if response else None),
        wait_basis='THINKING_SPACE' if verdict == 'WAIT' else None,
        evidence_turn_ids=[snapshot['latest_turn']['turn_id']],
        alternative='Let the child design a later comparison.' if verdict == 'REFRAME' else None,
        reason='Authored selection for lifecycle testing; no learning benefit is asserted.',
        response=response)


def compact_selection(review):
    """Authored/archived response projection, never a new model result."""
    from src.ede.contracts import empty_attentive_guidance
    result={k:deepcopy(v) for k,v in review.items() if k!='response'}
    response=review['response'] or empty_attentive_guidance({'state_version':review['state_version']})
    result.update(guidance=deepcopy(response['guidance']),
        intended_child_action=((response.get('learning_update') or {}).get('plan') or {}).get('intended_child_action'),
        safeguards=deepcopy(response['safeguards']),attention=deepcopy(response['attention']))
    return result


class DeepChecker(Reasoner):
    deep_nudges = True
    candidate_lifetime_ms = 30000

    def __init__(self):
        super().__init__()
        self.checks = []
        self.verdict = 'KEEP'
        self.checker = None

    def check_relevance(self, snapshot, record):
        self.checks.append((deepcopy(snapshot), deepcopy(record)))
        if self.checker:
            return self.checker(snapshot, record)
        return authored_review(snapshot, record, self.verdict)


def deep_engine():
    engine = Engine(ConversationState('deep-nudge-test'), DeepChecker(), require_render_ack=True)
    engine.controls(consent_active=True, context_consent_active=True)
    engine.push(event('c1', 'Both cars went on different ramps.'))
    return engine


def held_draft(engine=None):
    engine = engine or deep_engine()
    draft = engine.prepare(200)
    result = engine.commit(draft, 300)
    assert result['analysis_saved_as']
    return engine, draft


class DeepNudgeTests(unittest.TestCase):
    def test_first_draft_is_unshown_then_one_fresh_review_can_render(self):
        engine = deep_engine()
        jobs = CoachingJobs(engine)
        try:
            jobs.submit(200)
            jobs.future.result(timeout=2)
            jobs.pump(300)
            first = engine.state.decisions[0]
            self.assertEqual(first['reason_codes'], ['NUDGE_REVIEW_REQUIRED'])
            self.assertFalse(first.get('issued', False))
            self.assertEqual(engine.state.display_history, [])
            self.assertEqual(engine.state.learning_history, [])
            self.assertIsNotNone(jobs.future)
            jobs.future.result(timeout=2)
            jobs.pump(400)
            result = engine.state.decisions[-1]
            self.assertTrue(result['issued'])
            self.assertFalse(result['displayed'])
            self.assertEqual(len(engine.reasoner.snapshots), 1)
            self.assertEqual(len(engine.reasoner.checks), 1)
            self.assertEqual(engine.reasoner.checks[0][0]['now_ms'], 300)
            self.assertEqual(result['guidance'], first['reasoning']['guidance'])
            self.assertTrue(engine.acknowledge_render(result['display_id'], 450)['acknowledged'])
            self.assertEqual(len(engine.state.learning_history), 1)
            self.assertEqual(engine.state.learning_history[0]['reviews'], [])
            self.assertEqual(engine.preparation.records, [])
            self.assertIsNone(jobs.future)
        finally:
            jobs.close()

    def test_review_uses_new_state_and_original_draft_remains_immutable(self):
        engine, draft = held_draft()
        original = deepcopy(draft)
        engine.push(event('c2', 'We are setting the cars aside for now.', start=400))
        engine.reasoner.verdict = 'REFRAME'
        review = engine.prepare(600)
        result = engine.commit(review, 700)
        self.assertTrue(result['issued'])
        self.assertEqual(draft, original)
        self.assertNotEqual(result['guidance']['message'], draft['reasoning']['guidance']['message'])
        trace = result['relevance_check']
        self.assertEqual(trace['original_state_version'], draft['snapshot_version'])
        self.assertEqual(trace['checked_state_version'], engine.state.version)
        self.assertEqual(trace['result']['evidence_turn_ids'], ['c2'])
        self.assertEqual(result['guidance']['evidence_turn_ids'], ['c1'])
        self.assertEqual(engine.state.learning_history[0]['plan'], review['reasoning']['learning_update']['plan'])

    def test_holding_new_plan_preserves_valid_review_of_earlier_rendered_guidance(self):
        engine, _ = held_draft()
        delivered = engine.decide(400)
        engine.acknowledge_render(delivered['display_id'], 450)
        earlier = engine.state.learning_history[0]
        prior_revision = engine.state.learning_revision
        engine.push(event('p1', 'Let us use one car and change only the ramp.', role='PARENT', start=500))
        engine.push(event('c2', 'Then we can compare just the ramps.', start=700))
        def draft_with_review(snapshot):
            result = proposal(snapshot)
            result['guidance']['message'] = 'Which result would make you change your explanation?'
            result['learning_update']['plan'] = dict(opportunity='A new prediction could make the test informative.',
                intended_child_action='Choose a result that would challenge the explanation.', evidence_turn_ids=['c2'])
            result['learning_update']['review'] = dict(opportunity_id=earlier['opportunity_id'],
                parent_use_turn_ids=['p1'], child_response_turn_ids=['c2'],
                observation='The parent proposed keeping the car constant; the child named the ramp comparison.')
            return result
        engine.reasoner.build = draft_with_review
        candidate = engine.prepare(900)
        result = engine.commit(candidate, 1000)
        self.assertEqual(result['reason_codes'], ['NUDGE_REVIEW_REQUIRED'])
        self.assertFalse(result.get('issued', False))
        self.assertEqual(len(engine.state.learning_history), 1)
        self.assertEqual(len(earlier['reviews']), 1)
        self.assertEqual(earlier['reviews'][0]['parent_use_turn_ids'], ['p1'])
        self.assertEqual(earlier['reviews'][0]['child_response_turn_ids'], ['c2'])
        self.assertEqual(earlier['reviews'][0]['causal_effect'], 'NOT_ESTABLISHED')
        self.assertGreater(engine.state.learning_revision, prior_revision)
        self.assertEqual(engine.preparation.records[0]['hypothesis'], candidate['reasoning']['learning_update']['plan'])
        reviewed = engine.decide(1100)
        self.assertTrue(reviewed['issued'])
        self.assertEqual(len(engine.state.learning_history), 2)
        self.assertEqual(len(earlier['reviews']), 1)
        self.assertEqual(engine.state.learning_history[-1]['plan'], candidate['reasoning']['learning_update']['plan'])

    def test_wait_and_drop_do_not_start_timer_or_same_version_loops(self):
        for verdict in ('WAIT', 'DROP'):
            with self.subTest(verdict=verdict):
                engine = deep_engine()
                engine.reasoner.verdict = verdict
                jobs = CoachingJobs(engine)
                try:
                    jobs.submit(200)
                    jobs.future.result(timeout=2)
                    jobs.pump(300)
                    jobs.future.result(timeout=2)
                    jobs.pump(400)
                    for now in (500, 1000, 10000):
                        jobs.submit(now)
                        jobs.pump(now)
                    self.assertIsNone(jobs.future)
                    self.assertIsNone(jobs.pending)
                    self.assertEqual(len(engine.reasoner.snapshots), 1)
                    self.assertEqual(len(engine.reasoner.checks), 1)
                    self.assertEqual(engine.state.display_history, [])
                    self.assertEqual(engine.state.learning_history, [])
                    self.assertEqual(len(engine.preparation.records), 1 if verdict == 'WAIT' else 0)
                finally:
                    jobs.close()

    def test_plan_only_wait_does_not_schedule_another_generation(self):
        engine = deep_engine()
        def plan_only(snapshot):
            result = proposal(snapshot)
            result['guidance'] = None
            return result
        engine.reasoner.build = plan_only
        jobs = CoachingJobs(engine)
        try:
            jobs.submit(200)
            jobs.future.result(timeout=2)
            jobs.pump(300)
            self.assertIsNone(jobs.future)
            self.assertIsNone(jobs.pending)
            self.assertEqual(len(engine.reasoner.snapshots), 1)
            self.assertEqual(engine.reasoner.checks, [])
        finally:
            jobs.close()

    def test_new_speech_overtakes_review_then_pending_fresh_review_can_issue(self):
        engine, _ = held_draft()
        original_created = engine.preparation.records[0]['created_at_ms']
        entered, release = Event(), Event()
        def slow(snapshot, record):
            entered.set()
            self.assertTrue(release.wait(2))
            return authored_review(snapshot, record, 'REFRAME')
        engine.reasoner.checker = slow
        jobs = CoachingJobs(engine)
        try:
            jobs.submit(400)
            self.assertTrue(entered.wait(1))
            engine.push(event('c2', 'I want to talk about my drawing now.', start=500))
            jobs.submit(700)
            engine.reasoner.checker = None
            release.set()
            jobs.future.result(timeout=2)
            jobs.pump(800)
            self.assertEqual(engine.state.decisions[-1]['reason_codes'], ['STALE_STATE_INVALIDATED'])
            self.assertEqual(engine.state.display_history, [])
            self.assertEqual(engine.preparation.records[0]['created_at_ms'], original_created)
            jobs.future.result(timeout=2)
            jobs.pump(900)
            self.assertTrue(engine.state.decisions[-1]['issued'])
            self.assertEqual(len(engine.reasoner.snapshots), 1)
            self.assertEqual(len(engine.reasoner.checks), 2)
            self.assertEqual(engine.reasoner.checks[-1][0]['latest_turn']['turn_id'], 'c2')
        finally:
            release.set()
            jobs.close()

    def test_invalidated_sources_cannot_revive_late_review(self):
        for change in ('consent', 'context_consent', 'correction', 'speaker', 'retraction', 'history', 'close'):
            with self.subTest(change=change):
                engine, _ = held_draft()
                review = engine.prepare(400)
                if change in ('consent', 'context_consent'):
                    key = 'consent_active' if change == 'consent' else 'context_consent_active'
                    engine.controls(**{key:False})
                    engine.controls(**{key:True})
                elif change == 'history':
                    engine.set_family_context(dict(version='changed', records=[], source_manifest=[], evidence=[]))
                elif change == 'close':
                    engine.close()
                else:
                    kind = {'correction':'TRANSCRIPT_CORRECTED', 'speaker':'SPEAKER_REASSIGNED',
                            'retraction':'TRANSCRIPT_RETRACTED'}[change]
                    engine.push(event('c1', 'The earlier words changed.', kind=kind, role='PARENT'))
                result = engine.commit(review, 500)
                self.assertFalse(result.get('issued', False))
                self.assertEqual(engine.preparation.records, [])
                self.assertEqual(engine.state.display_history, [])

    def test_withdrawal_between_stages_prevents_second_dispatch(self):
        engine = deep_engine()
        jobs = CoachingJobs(engine)
        try:
            jobs.submit(200)
            jobs.future.result(timeout=2)
            engine.controls(consent_active=False)
            jobs.pump(300)
            self.assertEqual(engine.reasoner.checks, [])
            self.assertIsNone(jobs.future)
            self.assertEqual(engine.preparation.records, [])
            self.assertEqual(engine.state.display_history, [])
        finally:
            jobs.close()

    def test_queued_old_snapshot_cannot_dispatch_review(self):
        engine, _ = held_draft()
        snapshot = engine.state.snapshot(400)
        engine.push(event('c2', 'A new idea arrived.', start=500))
        result = engine.prepare_snapshot(snapshot)
        self.assertEqual(result['error'], 'SNAPSHOT_CHANGED_BEFORE_DISPATCH')
        self.assertEqual(engine.reasoner.checks, [])

    def test_reframe_requires_valid_fresh_response_plan_and_sources(self):
        mutations = {
            'wrong_nested_version':lambda r: r['response'].update(state_version=0),
            'missing_plan':lambda r: r['response'].update(learning_update=None),
            'foreign_guidance_evidence':lambda r: r['response']['guidance'].update(evidence_turn_ids=['foreign']),
            'foreign_plan_evidence':lambda r: r['response']['learning_update']['plan'].update(evidence_turn_ids=['foreign']),
            'invented_knowledge':lambda r: r['response']['safeguards'].update(
                requires_verified_knowledge=True, knowledge_source_ids=['invented']),
            'invented_history':lambda r: r['response']['safeguards'].update(context_source_ids=['invented']),
            'unsupported_attention':lambda r: r['response']['attention'].update(child_working_turn_ids=['foreign']),
            'retirement':lambda r: r['response'].update(retire_display_id='some_card'),
            'lookup':lambda r: r['response'].update(knowledge_request=dict(
                question='What creates friction?', evidence_turn_ids=['c1'], time_sensitive=False)),
            'invented_uptake':lambda r: r['response']['learning_update'].update(review=dict(
                opportunity_id='not_delivered', parent_use_turn_ids=[], child_response_turn_ids=['c1'],
                observation='An unshown draft was allegedly used.')),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                engine, _ = held_draft()
                def invalid(snapshot, record):
                    result = authored_review(snapshot, record, 'REFRAME')
                    mutate(result)
                    return result
                engine.reasoner.checker = invalid
                result = engine.decide(500)
                self.assertEqual(result['error'], 'INVALID_RELEVANCE_CHECK')
                self.assertFalse(result.get('issued', False))
                self.assertEqual(engine.state.learning_history, [])
                self.assertEqual(len(engine.reasoner.snapshots), 1)

    def test_keep_cannot_rewrite_or_miss_latest_and_wait_cannot_carry_response(self):
        engine, _ = held_draft()
        engine.push(event('c2', 'The situation has changed.', start=400))
        snapshot = engine.state.snapshot(600)
        record = engine.preparation.records[0]
        value = authored_review(snapshot, record)
        value['response']['guidance']['message'] = 'Different advice.'
        value['contribution']['message_excerpt'] = 'Different advice.'
        with self.assertRaisesRegex(ValueError, 'KEEP_MUST_PRESERVE_DRAFT'):
            validate_review(value, snapshot, record)
        value = authored_review(snapshot, record)
        value['evidence_turn_ids'] = ['c1']
        with self.assertRaisesRegex(ValueError, 'NUDGE_REVIEW_MUST_COVER_LATEST_TURN'):
            validate_review(value, snapshot, record)
        value = authored_review(snapshot, record)
        value['verdict'] = 'WAIT'
        value['wait_basis'] = 'THINKING_SPACE'
        with self.assertRaisesRegex(ValueError, 'WITHHELD_NUDGE_HAS_RESPONSE'):
            validate_review(value, snapshot, record)

    def test_valid_sourced_reframe_keeps_server_citations_and_changed_source_blocks_it(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                engine = deep_engine()
                engine.state.knowledge_context = source_context()
                engine, _ = held_draft(engine)
                def sourced(snapshot, record):
                    value = authored_review(snapshot, record, 'REFRAME')
                    value['response']['safeguards'].update(
                        requires_verified_knowledge=True, knowledge_source_ids=['boe_bank_deposits'])
                    return value
                engine.reasoner.checker = sourced
                candidate = engine.prepare(400)
                if changed:
                    engine.state.knowledge_context['notes'][0]['title'] = 'Changed source revision'
                result = engine.commit(candidate, 500)
                if changed:
                    self.assertEqual(result['error'], 'INSIGHT_EVIDENCE_CHANGED')
                    self.assertFalse(result.get('issued', False))
                else:
                    self.assertTrue(result['issued'])
                    self.assertEqual(result['knowledge_sources'][0]['source_id'], 'boe_bank_deposits')

    def test_current_attention_and_governor_can_still_hold_reviewed_words(self):
        for blocker in ('attention', 'floor', 'rate'):
            with self.subTest(blocker=blocker):
                engine, _ = held_draft()
                if blocker == 'floor':
                    engine.controls(child_is_speaking=True)
                elif blocker == 'rate':
                    engine.state.display_history = [dict(issued_at_ms=350, displayed_at_ms=350,
                        rendered_at_ms=350, automatic=True, invalidated=False, display_id=f'old{i}',
                        delivery_status='RENDER_CONFIRMED') for i in range(10)]
                else:
                    def working(snapshot, record):
                        value = authored_review(snapshot, record)
                        value['response']['attention']['child_working_turn_ids'] = ['c1']
                        return value
                    engine.reasoner.checker = working
                result = engine.decide(500)
                expected = {'attention':'CHILD_PURSUING_NEXT_STEP', 'floor':'CHILD_HAS_FLOOR',
                            'rate':'RATE_LIMIT_10_SETS_60S'}[blocker]
                self.assertEqual(result['reason_codes'], [expected])
                self.assertFalse(result.get('issued', False))
                self.assertEqual(len(engine.preparation.records), 1)

    def test_candidate_expiry_and_original_opportunity_expiry_are_distinct(self):
        engine = deep_engine()
        self.assertEqual(engine.max_candidate_age_ms, 30000)
        draft = engine.prepare(200)
        engine.commit(draft, 12000)
        self.assertEqual(engine.preparation.records[0]['created_at_ms'], 200)
        engine.reasoner.verdict = 'WAIT'
        candidate = engine.prepare(13000)
        self.assertEqual(engine.commit(candidate, 43001)['error'], 'CANDIDATE_EXPIRED')
        self.assertEqual(engine.preparation.records[0]['created_at_ms'], 200)
        review = engine.prepare(120100)
        result = engine.commit(review, 120201)
        self.assertEqual(result['error'], 'INSIGHT_EVIDENCE_CHANGED')
        self.assertEqual(engine.preparation.records, [])
        self.assertEqual(engine.state.display_history, [])
        bounded = Engine(ConversationState('explicit-bound'), DeepChecker(), max_candidate_age_ms=5000)
        self.assertEqual(bounded.max_candidate_age_ms, 5000)

    def test_packet_contains_full_completed_words_and_original_identity(self):
        engine, draft = held_draft()
        words = 'A different topic can still make the earlier comparison worth revisiting.'
        engine.push(event('c2', words, start=400))
        snapshot = engine.state.snapshot(600)
        record = engine.preparation.records[0]
        request = packet(snapshot, record)
        self.assertEqual(request['original_state_version'], draft['snapshot_version'])
        self.assertEqual(request['original_draft'], draft['reasoning'])
        self.assertEqual(request['opportunity_age_ms'], 400)
        self.assertEqual(request['previously_seen_turn_ids'], ['c1'])
        self.assertEqual(request['current_context']['session_evidence'][-1]['text'], words)
        self.assertEqual(request['current_context']['latest_turn_id'], 'c2')
        self.assertIn('facilitation_exchanges', request['current_context'])
        self.assertIn('learning_history', request['current_context'])
        request['original_draft']['guidance']['message'] = 'Client mutation.'
        self.assertEqual(record['_reasoning'], draft['reasoning'])

    def test_provider_generation_and_review_share_budget_and_store_false(self):
        bodies = []
        def fake_provider(request, **kwargs):
            body = json.loads(request.data)
            bodies.append(body)
            sent = json.loads(body['input'])
            if len(bodies) == 1:
                value = proposal(sent)
                value['speaker_assignments'] = []
            else:
                snapshot = dict(sent['current_context'])
                snapshot['latest_turn'] = next(t for t in snapshot['session_evidence']
                    if t['turn_id'] == snapshot['latest_turn_id'])
                value = compact_selection(authored_review(snapshot, {'_reasoning':sent['original_draft']}))
            payload = dict(status='completed', output=[dict(content=[dict(type='output_text', text=json.dumps(value))])])
            return io.BytesIO(json.dumps(payload).encode())
        with patch.dict('os.environ', {'OPENAI_API_KEY':'synthetic-not-a-key', 'EDE_STREAM':'0'}):
            reasoner = GuidedReasoner(allow_paid_api=True, model='fixture-model', enable_search=False,
                                      max_calls=2, deep_nudges=True, evidence_review=True)
        engine = Engine(ConversationState('budget-fixture'), reasoner)
        engine.controls(consent_active=True)
        engine.push(event('c1'))
        with patch('src.ede.reasoner.urlopen', side_effect=fake_provider):
            engine.commit(engine.prepare(200), 300)
            record = deepcopy(engine.preparation.records[0])
            result = engine.commit(engine.prepare(400), 500)
            self.assertTrue(result['issued'])
            with self.assertRaisesRegex(ProviderError, 'CALL_BUDGET_EXHAUSTED'):
                reasoner.check_relevance(engine.state.snapshot(600), record)
        self.assertEqual(reasoner.provider.calls, 2)
        self.assertEqual([row['task'] for row in reasoner.provider.telemetry], ['COACHING', 'NUDGE_REVIEW'])
        self.assertTrue(all(body['store'] is False for body in bodies))
        self.assertEqual([body['max_output_tokens'] for body in bodies], [2000, 1200])
        self.assertEqual(reasoner.provider.max_output_tokens, 2000)
        from src.ede.nudge import PROMPT
        self.assertEqual(bodies[1]['instructions'], PROMPT)

    def test_default_keeps_legacy_review_and_experiment_requires_explicit_opt_in(self):
        from src.ede import nudge, nudge_legacy
        with patch.dict('os.environ', {'OPENAI_API_KEY':'synthetic-not-a-key'}, clear=True):
            reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False, deep_nudges=True)
        self.assertFalse(reasoner.evidence_review)
        self.assertIs(reasoner.nudge_review_contract, nudge_legacy)
        engine = Engine(ConversationState('default-legacy-review'), reasoner)
        engine.controls(consent_active=True)
        engine.push(event('c1'))
        def generation(snapshot):
            return {**proposal(snapshot), 'speaker_assignments':[]}
        def legacy_review(value, **options):
            snapshot = dict(value['current_context'])
            snapshot['latest_turn'] = snapshot['session_evidence'][-1]
            result = authored_review(snapshot, {'_reasoning':value['original_draft']})
            for key in ('interaction', 'contribution', 'wait_basis'):
                result.pop(key)
            self.assertEqual(options['prompt'], reasoner.provider.prompt+'\n\n'+nudge_legacy.PROMPT)
            self.assertEqual(options['output_schema'], nudge_legacy.SCHEMA)
            return result
        with patch.object(reasoner.provider, 'reason', side_effect=generation), \
             patch.object(reasoner.provider, 'request', side_effect=legacy_review):
            draft = engine.commit(engine.prepare(200), 300)
            self.assertEqual(draft['reason_codes'], ['NUDGE_REVIEW_REQUIRED'])
            self.assertTrue(engine.commit(engine.prepare(400), 500)['issued'])
        with patch.dict('os.environ', {'EDE_EVIDENCE_REVIEW':'1', 'OPENAI_API_KEY':'synthetic-not-a-key'}):
            opted_in = GuidedReasoner(allow_paid_api=True, enable_search=False, deep_nudges=True)
            explicit_off = GuidedReasoner(allow_paid_api=True, enable_search=False, deep_nudges=True, evidence_review=False)
        self.assertTrue(opted_in.evidence_review)
        self.assertIs(opted_in.nudge_review_contract, nudge)
        self.assertFalse(explicit_off.evidence_review)
        self.assertIs(explicit_off.nudge_review_contract, nudge_legacy)


if __name__ == '__main__':
    unittest.main()
