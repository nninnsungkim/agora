"""Actual scheduler with authored transport; never model-quality evidence."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evaluations.coaching_loop.feedback_worker import (
    WorkerJournal, common_start_ms, make_reasoner, prepare, read, run)
from evaluations.coaching_loop.feedback_continuations import CASES
from src.ede.reasoner import ProviderError
from tests.archive_fixtures import requires_archive


class Transport:
    prompt='fixture'
    output_schema={}
    max_output_tokens=2000
    telemetry=[]
    calls=0

    def request(self,packet,**options):
        self.calls+=1
        return dict(packet)


class WorkerBoundaryTests(unittest.TestCase):
    def test_both_model_tasks_share_cap_and_unexpected_task_is_not_sent(self):
        with TemporaryDirectory() as folder:
            journal=WorkerJournal(folder,2,fixture=True)
            provider=Transport()
            wrapped=journal.attach(provider,'case',lambda:1,[])
            wrapped.request({},task='COACHING')
            wrapped.request({},task='DISCUSSION_SCOPE')
            with self.assertRaises(ProviderError):wrapped.request({},task='COACHING')
            with self.assertRaises(ProviderError):wrapped.request({},task='NUDGE_REVIEW')
            self.assertEqual(provider.calls,2)
            self.assertEqual(journal.ledger['remaining'],0)
            self.assertEqual(len(journal.ledger['attempts']),2)

    def test_provider_failure_is_charged_and_not_retried(self):
        class Failed(Transport):
            def request(self,packet,**options):
                self.calls+=1
                raise ProviderError('FIXTURE_STREAM_ERROR')
        with TemporaryDirectory() as folder:
            journal=WorkerJournal(folder,4,fixture=True)
            provider=Failed()
            wrapped=journal.attach(provider,'case',lambda:1,[])
            with self.assertRaises(ProviderError):wrapped.request({},task='COACHING')
            with self.assertRaises(ProviderError):wrapped.request({},task='COACHING')
            self.assertEqual(provider.calls,1)
            self.assertEqual(journal.ledger['remaining'],3)
            self.assertEqual(journal.ledger['attempts'][0]['status'],'FAILED_NO_RETRY')

    def test_paid_acceleration_is_rejected_before_any_api_access(self):
        with TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):run(folder,paid=True,time_scale=.01)


@requires_archive('reports/feedback-loop-20261121/independent-child-idea-2-decision.json')
class FeedbackWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=TemporaryDirectory()
        cls.out=Path(cls.tmp.name)/'run'
        cls.result=run(cls.out,fixture=True,time_scale=.01)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_real_jobs_process_both_sources_and_record_original_response(self):
        self.assertEqual(self.result['paid_requests'],0)
        self.assertTrue(self.result['protected_unchanged'])
        self.assertEqual(len(self.result['rows']),2)
        for case,row in zip(CASES,self.result['rows']):
            with self.subTest(case=case['id']):
                self.assertTrue(row['provenance']['exact_decision_match'])
                self.assertGreater(row['worker_started_at_ms'],row['provenance']['archived_decision']['decided_at_ms'])
                self.assertLess(row['worker_started_at_ms'],case['turns'][0][2])
                self.assertTrue(row['target']['original_c1_recorded'])
                self.assertGreater(len(row['preparations']),1)
                self.assertTrue(row['commits'])
                self.assertEqual(len(row['final_transcript']),16)
                actual=[(t['turn_id'],t['speaker'],t['start_ms'],t['end_ms'],t['text'])
                        for t in row['final_transcript']]
                self.assertEqual(actual,case['turns'])
                self.assertTrue(all(not p['future_evidence'] for p in row['preparations']))
                for point in row['timeline']:
                    if point['kind'] in ('SOURCE_EOF','SETTLED_END'):
                        self.assertTrue(point['original_c1_recorded'])

    def test_final_profile_identical_and_no_new_render_ack(self):
        a,b=self.result['rows']
        self.assertEqual(a['configuration'],b['configuration'])
        self.assertEqual(a['worker_started_at_ms'],b['worker_started_at_ms'])
        self.assertEqual(a['configuration']['interval_ms'],20000)
        self.assertTrue(a['configuration']['opportunity_led'])
        for row in (a,b):
            self.assertFalse(row['new_render_ack'])
            self.assertFalse(row['worker_resumed'])
            self.assertTrue(all(t['kind'].startswith('FINAL:') or t['kind'] in
                                ('SOURCE_EOF','SETTLED_END') for t in row['timeline']))

    def test_input_continues_during_transport_and_all_requests_reserved(self):
        ledger=read(self.out/'request-budget.json')
        self.assertTrue(any(q['new_partials'] for q in ledger['attempts']))
        self.assertEqual(ledger['remaining'],ledger['limit']-len(ledger['attempts']))
        self.assertEqual(ledger['retries'],0)
        for row in ledger['attempts']:
            self.assertTrue((self.out/f"request-{row['number']}-input.json").exists())
            self.assertNotEqual(row['status'],'RESERVED_BEFORE_SEND')

    def test_existing_run_is_never_repeated(self):
        with self.assertRaisesRegex(RuntimeError,'EXISTING_LEDGER'):
            run(self.out,fixture=True,time_scale=.01)

    def test_unexpected_harness_error_still_saves_reserved_request_count(self):
        def interrupted(case,journal,**options):
            provider=journal.attach(Transport(),case['id'],lambda:1,[])
            provider.request({},task='COACHING')
            raise RuntimeError('FIXTURE_HARNESS_INTERRUPTION')
        with TemporaryDirectory() as folder:
            with patch('evaluations.coaching_loop.feedback_worker.replay',side_effect=interrupted):
                with self.assertRaisesRegex(RuntimeError,'FIXTURE_HARNESS_INTERRUPTION'):
                    run(folder,fixture=True,time_scale=.01)
            result=read(Path(folder)/'result.json')
            self.assertEqual(result['fixture_requests'],1)
            self.assertEqual(result['status'],'INCOMPLETE_OR_FAILED_EVALUATION')


if __name__=='__main__':
    unittest.main()
