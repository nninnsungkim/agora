"""Bounded streaming-turn coalescing; authored fixtures, not model quality."""
import unittest
from src.coaching_jobs import CoachingJobs
from tests.test_coaching_preparation import event
from tests.test_durable_guidance import ready


class EndpointBatchTests(unittest.TestCase):
    def setup_batch(self):
        engine=ready()
        engine.reasoner.delivery_interval_ms=20000
        engine.reasoner.opportunity_led=True
        engine.reasoner.reference_delivery=engine.reference_delivery=True
        engine.controls(soniox_native_confidence_trial=True)
        engine.push(event('open','A short opening',start=150,kind='TRANSCRIPT_PARTIAL'))
        jobs=CoachingJobs(engine)
        self.addCleanup(jobs.close)
        jobs.submit(300)
        self.assertIsNone(jobs.future)
        self.assertEqual(jobs.endpoint_batch['until_ms'],900)
        return engine,jobs

    def test_final_question_or_acknowledgement_is_in_first_request(self):
        for text in ('Thanks.', 'Why?', 'Actually, I changed my mind.'):
            with self.subTest(text=text):
                engine,jobs=self.setup_batch()
                engine.push(event('open',text,start=150))
                jobs.pump(500)
                jobs.future.result(timeout=2)
                sent=engine.reasoner.snapshots[-1]
                self.assertEqual(sent['latest_turn']['text'],text)
                self.assertEqual(sent['latest_turn']['transcript_status'],'FINAL')
                self.assertIsNone(jobs.endpoint_batch)
                self.assertEqual(len(engine.reasoner.snapshots),1)

    def test_new_partial_versions_do_not_extend_the_bound_or_enter_evidence(self):
        engine,jobs=self.setup_batch()
        for at in (400,600,850):
            engine.push(event('open','More words '+str(at),start=150,kind='TRANSCRIPT_PARTIAL'))
            jobs.pump(at)
            self.assertEqual(jobs.endpoint_batch['until_ms'],900)
        jobs.pump(900)
        jobs.future.result(timeout=2)
        self.assertNotIn('open',[turn['turn_id'] for turn in engine.reasoner.snapshots[-1]['session_evidence']])
        self.assertIsNone(jobs.endpoint_batch)

    def test_growing_utterance_releases_early_for_preparation(self):
        engine,jobs=self.setup_batch()
        engine.push({**event('open','The thought keeps developing',start=150,kind='TRANSCRIPT_PARTIAL'),'end_ms':1300})
        jobs.pump(450)
        jobs.future.result(timeout=2)
        self.assertEqual(len(engine.reasoner.snapshots),1)
        self.assertNotIn('open',[turn['turn_id'] for turn in engine.reasoner.snapshots[-1]['session_evidence']])

    def test_correction_during_batch_is_read_before_generation(self):
        engine,jobs=self.setup_batch()
        engine.push(event('c1','The original claim was wrong.',kind='TRANSCRIPT_CORRECTED'))
        jobs.pump(900)
        jobs.future.result(timeout=2)
        sent=engine.reasoner.snapshots[-1]
        self.assertEqual(sent['session_evidence'][0]['text'],'The original claim was wrong.')
        self.assertEqual(sent['session_evidence'][0]['transcript_version'],2)

    def test_withdrawal_cancels_batch_without_a_request(self):
        engine,jobs=self.setup_batch()
        engine.controls(consent_active=False)
        jobs.pump(900)
        self.assertIsNone(jobs.endpoint_batch)
        self.assertIsNone(jobs.future)
        self.assertEqual(engine.reasoner.snapshots,[])

    def test_role_handoff_coalesces_final_only_endpoints_without_a_preview(self):
        engine=ready()
        engine.reasoner.delivery_interval_ms=20000
        engine.reasoner.opportunity_led=True
        engine.controls(soniox_native_confidence_trial=True)
        engine.push({**event('recent','A completed answer.',start=800),'received_at_ms':1000})
        jobs=CoachingJobs(engine)
        self.addCleanup(jobs.close)
        jobs.attribution_ready=True
        jobs.submit(1200)
        self.assertIsNone(jobs.future)
        self.assertEqual(jobs.endpoint_batch['kind'],'ROLE_HANDOFF')
        jobs.pump(1700)
        self.assertIsNone(jobs.future)
        engine.push({**event('new-final','Why?',start=1300),'received_at_ms':1750})
        jobs.pump(1750)
        jobs.future.result(timeout=2)
        self.assertEqual(engine.reasoner.snapshots[-1]['latest_turn']['turn_id'],'new-final')
        self.assertEqual(len(engine.reasoner.snapshots),1)

    def test_old_completed_evidence_does_not_add_handoff_wait(self):
        engine=ready()
        engine.reasoner.delivery_interval_ms=20000
        engine.reasoner.opportunity_led=True
        engine.controls(soniox_native_confidence_trial=True)
        engine.push({**event('recent','A completed answer.',start=800),'received_at_ms':1000})
        jobs=CoachingJobs(engine)
        self.addCleanup(jobs.close)
        jobs.attribution_ready=True
        jobs.submit(3000)
        jobs.future.result(timeout=2)
        self.assertIsNone(jobs.endpoint_batch)


if __name__=='__main__':
    unittest.main()
