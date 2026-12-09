"""Archived restoration and asynchronous authored replay; never model quality."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import sleep
import unittest
from unittest.mock import patch

from evaluations.coaching_loop.feedback_continuations import CASES, CHECKPOINTS
from evaluations.coaching_loop.feedback_continuing import (
    ARCHIVE, ContinuingJournal, FixtureProvider, prepare, read, restore, run, select_cases, word_schedule,
)
from src.ede.engine import Engine
from src.ede.reasoner import ProviderError
from tests.archive_fixtures import requires_archive


requires_saved_feedback = requires_archive('reports/feedback-loop-20261121/independent-child-idea-2-candidate.json')


class FeedbackContinuingHarnessTests(unittest.TestCase):
    def test_case_selection_rejects_empty_unknown_duplicate_or_modified_dialogue(self):
        self.assertEqual(select_cases(), CASES)
        self.assertEqual(select_cases(CASES[0]['id']), [CASES[0]])
        self.assertEqual(select_cases([deepcopy(CASES[0])]), [CASES[0]])
        modified = deepcopy(CASES[0])
        modified['turns'] = modified['turns'][:-1]
        for invalid in ([], ['missing'], [CASES[0]['id']]*2, [modified]):
            with self.subTest(invalid=str(invalid)[:80]), self.assertRaises(ValueError):
                select_cases(invalid)

    @requires_saved_feedback
    def test_single_case_fixture_has_exactly_four_calls_and_no_unselected_case_artifacts(self):
        chosen = CASES[0]
        with TemporaryDirectory() as temporary, patch('src.ede.reasoner.urlopen') as network:
            out = Path(temporary)
            result = run(out, fixture=True, stage='fixed', time_scale=.03,
                         selected_cases=[chosen['id']])
            ledger = read(out/'request-budget.json')
            protocol = read(out/'continuation-protocol.json')
            self.assertEqual(result['status'], 'COMPLETED')
            self.assertEqual(result['selected_case_ids'], [chosen['id']])
            self.assertEqual(result['expected_checkpoint_count'], 4)
            self.assertEqual(result['max_requests'], 4)
            self.assertEqual(result['fixture_requests'], 4)
            self.assertEqual(result['paid_requests'], 0)
            self.assertEqual([case['case_id'] for case in result['rows']], [chosen['id']])
            self.assertEqual(protocol['selected_case_ids'], [chosen['id']])
            self.assertEqual(protocol['max_stage_requests'], 4)
            self.assertEqual(len(protocol['cases']), 1)
            self.assertEqual(ledger['approved_limit'], 4)
            self.assertEqual(len(ledger['attempts']), 4)
            self.assertEqual({row['case_id'] for row in ledger['attempts']}, {chosen['id']})
            self.assertFalse((out/CASES[1]['id']).exists())
            self.assertFalse((out/(CASES[1]['id']+'-restored-initial-state.json')).exists())
            network.assert_not_called()

    @requires_archive('reports/session-preparation-20261121/preview-cases/tree-origins-parent-child.json')
    def test_restore_commits_archived_initial_decision_exactly_without_new_requests(self):
        with patch('src.ede.reasoner.urlopen') as network:
            for case in CASES:
                engine, provenance = restore(case)
                try:
                    prefix = f"{case['id']}-{case['saved_repetition']}"
                    archived = read(ARCHIVE/(prefix+'-decision.json'))
                    self.assertEqual(engine.state.decisions[-1], archived)
                    self.assertEqual(provenance['provenance'], 'ARCHIVED_INITIAL_COMMIT_NOT_NEW_AI')
                    self.assertEqual(engine.state.learning_history[0]['reviews'], [])
                finally:
                    engine.close()
            network.assert_not_called()

    def test_literal_wordstream_preserves_final_versions_and_orders_same_time_final_before_checkpoint(self):
        for case in CASES:
            schedule = word_schedule(case)
            finals = [(at, payload) for at, kind, payload in schedule
                      if kind==0 and payload['event_type']=='TRANSCRIPT_FINAL']
            self.assertEqual(len(finals), 16)
            self.assertNotIn('c1', [value['turn_id'] for _, value in finals])
            for (tid, role, start, end, text), (at, value) in zip(case['turns'], finals):
                self.assertEqual((value['turn_id'], value['speaker'], value['start_ms'], at, value['text']),
                                 (tid, role, start, end, text))
                versions = [payload for _, kind, payload in schedule
                            if kind==0 and payload['turn_id']==tid]
                self.assertEqual([value['transcript_version'] for value in versions],
                                 list(range(1, len(versions)+1)))
                self.assertTrue(all(text.startswith(value['text']) for value in versions))
            for checkpoint in CHECKPOINTS:
                same_time = [(kind, payload) for at, kind, payload in schedule if at==checkpoint]
                self.assertEqual([kind for kind, _ in same_time], [0, 1])

    @requires_saved_feedback
    def test_prepare_is_zero_network_and_preserves_unrelated_existing_files(self):
        with TemporaryDirectory() as temporary, patch('src.ede.reasoner.urlopen') as network:
            out = Path(temporary)
            (out/'plan.json').write_text('User-owned plan stays unchanged.', encoding='utf-8')
            prepare(out, stage='baseline')
            before = {path.name:path.read_bytes() for path in out.glob('*.json')}
            prepare(out, stage='baseline')
            self.assertEqual({path.name:path.read_bytes() for path in out.glob('*.json')}, before)
            self.assertEqual((out/'plan.json').read_text(encoding='utf-8'), 'User-owned plan stays unchanged.')
            network.assert_not_called()

    @requires_saved_feedback
    def test_accelerated_fixture_dispatches_eight_new_calls_while_words_continue(self):
        with TemporaryDirectory() as temporary, patch('src.ede.reasoner.urlopen') as network:
            out = Path(temporary)
            result = run(out, fixture=True, time_scale=.03)
            ledger = read(out/'request-budget.json')
            network.assert_not_called()
            self.assertEqual(result['status'], 'COMPLETED',
                [(case['case_id'], [(row['checkpoint_ms'], row['status'], row.get('candidate_error'))
                                   for row in case['rows']]) for case in result['rows']])
            self.assertEqual(result['paid_requests'], 0)
            self.assertEqual(result['fixture_requests'], 8)
            self.assertTrue(result['protected_unchanged'])
            self.assertTrue(result['configuration']['prompt_sha256'])
            self.assertTrue(result['configuration']['output_schema_sha256'])
            self.assertEqual([record['task'] for record in ledger['attempts']], ['COACHING']*8)
            self.assertTrue(all(record['status']=='COMPLETED' for record in ledger['attempts']))
            for case in result['rows']:
                self.assertEqual([row['checkpoint_ms'] for row in case['rows']], list(CHECKPOINTS))
                self.assertEqual(len(case['final_transcript']), 16)
                self.assertTrue(case['target_any_review'])
                self.assertTrue(case['original_c1_recorded'])
                self.assertEqual(len(case['target_reviews']), 1)  # Repeated fixture review is idempotent.
                for row in case['rows']:
                    self.assertEqual(row['status'], 'COMPLETED')
                    self.assertEqual(row['model_requests'], 1)
                    self.assertEqual(row['future_evidence_count'], 0)
                    self.assertEqual(row['actual_input_future_evidence_count'], 0)
                    self.assertTrue(row['actual_input_target_present'])
                    self.assertTrue(row['new_finals_during_request'])
                    self.assertNotIn(row['latest_turn_id'], row['new_finals_during_request'])
                    raw = read(out/f"request-{row['request_numbers'][0]}-output.json")
                    self.assertEqual(row['raw_review'], raw['learning_update']['review'])
                # The only ACK is the old seed's documented controlled render.
                self.assertEqual([row['rendered_at_ms'] for row in case['final_display_history']
                                  if row.get('rendered_at_ms') is not None], [14500])
                self.assertTrue(all(row.get('delivery_status')!='ISSUED' for row in case['final_display_history']))
            with self.assertRaisesRegex(RuntimeError, 'EXISTING_RUN'):
                run(out, fixture=True, time_scale=.03)

    @requires_saved_feedback
    def test_busy_checkpoint_is_explicitly_unevaluated_instead_of_queued_or_called_wait(self):
        original = FixtureProvider.request

        def slow(provider, packet, **options):
            provider.delay(20)
            return original(provider, packet, **options)

        with TemporaryDirectory() as temporary, patch('src.ede.reasoner.urlopen') as network, \
                patch.object(FixtureProvider, 'request', slow):
            result = run(Path(temporary), fixture=True, time_scale=.015)
            network.assert_not_called()
        self.assertEqual(result['status'], 'INCOMPLETE_OR_FAILED_EVALUATION')
        self.assertLess(result['fixture_requests'], 8)
        self.assertTrue(any(row['status']=='NOT_EVALUATED_PREVIOUS_REQUEST_BUSY'
                            for case in result['rows'] for row in case['rows']))
        self.assertTrue(all(row.get('decision') is None for case in result['rows'] for row in case['rows']
                            if row['status']=='NOT_EVALUATED_PREVIOUS_REQUEST_BUSY'))

    @requires_saved_feedback
    def test_budget_shortfall_is_explicit_and_paid_acceleration_is_rejected_before_network(self):
        with TemporaryDirectory() as temporary, patch('src.ede.reasoner.urlopen') as network:
            result = run(Path(temporary)/'fixture', fixture=True, time_scale=.01, max_requests=1)
            self.assertEqual(result['fixture_requests'], 1)
            self.assertEqual(result['status'], 'INCOMPLETE_OR_FAILED_EVALUATION')
            self.assertEqual(sum(row['status']=='NOT_EVALUATED_REQUEST_BUDGET'
                                 for case in result['rows'] for row in case['rows']), 7)
            with self.assertRaisesRegex(ValueError, 'real-time'):
                run(Path(temporary)/'paid', paid=True, time_scale=.5)
            with self.assertRaisesRegex(ValueError, 'at most eight'):
                run(Path(temporary)/'over-budget', fixture=True, max_requests=9)
            network.assert_not_called()

    @requires_saved_feedback
    def test_transport_failure_stops_later_calls_but_keeps_streaming_all_authored_words(self):
        with TemporaryDirectory() as temporary, patch('src.ede.reasoner.urlopen') as network, \
                patch.object(FixtureProvider, 'request', side_effect=ProviderError('PROVIDER_CONNECTION_ERROR')) as provider:
            out = Path(temporary)
            result = run(out, fixture=True, time_scale=.01)
            ledger = read(out/'request-budget.json')
            provider.assert_called_once()
            network.assert_not_called()
        self.assertEqual(result['fixture_requests'], 1)
        self.assertEqual(result['stop_reason'], 'PROVIDER_REQUEST_FAILED_NO_RETRY')
        self.assertEqual(ledger['remaining'], 7)
        self.assertEqual(ledger['attempts'][0]['status'], 'FAILED_NO_RETRY')
        self.assertEqual(sum(row['status']=='NOT_EVALUATED_AFTER_STOP'
                             for case in result['rows'] for row in case['rows']), 7)
        self.assertTrue(all(len(case['final_transcript'])==16 for case in result['rows']))

    def test_unexpected_review_task_is_blocked_and_recorded_without_reserving_paid_attempt(self):
        from unittest.mock import Mock
        provider = Mock()
        with TemporaryDirectory() as temporary:
            journal = ContinuingJournal(provider, Path(temporary), 8, fixture=True)
            journal.context = dict(case_id=CASES[0]['id'], checkpoint_ms=45000,
                                   target_opportunity_id='feedback-case_learning_1')
            with self.assertRaisesRegex(ProviderError, 'UNEXPECTED_CONTINUATION_MODEL_TASK'):
                journal.request(dict(state_version=7), task='RELEVANCE_CHECK')
            provider.request.assert_not_called()
            self.assertEqual(journal.ledger['attempts'], [])
            self.assertEqual(journal.ledger['remaining'], 8)
            self.assertEqual(journal.ledger['blocked_before_send'][0]['task'], 'RELEVANCE_CHECK')
            self.assertEqual(journal.stop_reason, 'UNEXPECTED_MODEL_TASK_BLOCKED_BEFORE_SEND')

    @requires_saved_feedback
    def test_changed_snapshot_before_dispatch_is_unevaluated_without_refresh_or_model_calls(self):
        original = Engine.prepare_snapshot
        original_push = Engine.push
        waiting = {}

        def observe_arrival(engine, event):
            version = original_push(engine, event)
            signal = waiting.get(id(engine))
            if signal is not None:
                signal.set()
            return version

        def late_dispatch(engine, snapshot, **options):
            if snapshot['now_ms'] in CHECKPOINTS:
                signal = waiting[id(engine)] = Event()
                # Wait for an actual new source event, not a guessed duration.
                # File I/O or CPU load must not turn this into an on-time call.
                if engine.state.version == snapshot['state_version']:
                    self.assertTrue(engine.reasoner.provider.clock.wait_for_source(signal, 5),
                                    'No continued speech reached the pending request.')
            return original(engine, snapshot, **options)

        with TemporaryDirectory() as temporary, patch('src.ede.reasoner.urlopen') as network, \
                patch.object(Engine, 'prepare_snapshot', late_dispatch), \
                patch.object(Engine, 'push', observe_arrival):
            result = run(Path(temporary), fixture=True, time_scale=.01)
            network.assert_not_called()
        self.assertEqual(result['fixture_requests'], 0)
        rows = [row for case in result['rows'] for row in case['rows']]
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(row['status']=='NOT_EVALUATED_NO_MODEL_DISPATCH' for row in rows))
        self.assertTrue(all(row['candidate_error']=='SNAPSHOT_CHANGED_BEFORE_DISPATCH' for row in rows))
        self.assertTrue(all(row['actual_input_paths']==[] for row in rows))


if __name__ == '__main__':
    unittest.main()
