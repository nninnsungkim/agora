"""Changed-speech DROP completes the event; it never creates a polling loop."""
from concurrent.futures import Future
import unittest

from src.coaching_jobs import CoachingJobs
from src.ede.contracts import empty_attentive_guidance
from tests.test_coaching_relevance import ready
from tests.test_coaching_preparation import event


class ReplacementTests(unittest.TestCase):
    def jobs(self):
        engine,_=ready()
        engine.reasoner.verdict='DROP'
        jobs=CoachingJobs(engine)
        self.addCleanup(jobs.close)
        return engine,jobs

    def complete(self,jobs,now):
        self.assertIsNotNone(jobs.future)
        jobs.future.result(timeout=2)
        jobs.pump(now)

    def test_drop_generates_for_current_words_without_waiting_for_another_turn(self):
        engine,jobs=self.jobs()
        jobs.submit(600)
        self.complete(jobs,700)
        self.assertEqual(engine.state.decisions[-1]['reason_codes'],['RELEVANCE_DROP'])
        self.complete(jobs,800)
        self.assertEqual(len(engine.reasoner.snapshots),2)
        self.assertEqual(engine.reasoner.snapshots[-1]['latest_turn']['turn_id'],'c2')
        self.assertTrue(engine.state.decisions[-1]['issued'])
        display_id=engine.state.decisions[-1]['display_id']
        self.assertTrue(engine.acknowledge_render(display_id,850)['acknowledged'])
        jobs.pump(900);jobs.pump(1000)
        self.assertIsNone(jobs.future)
        self.assertEqual(len(engine.reasoner.snapshots),2)

    def test_null_replacement_does_not_generate_again(self):
        engine,jobs=self.jobs()
        engine.reasoner.build=empty_attentive_guidance
        jobs.submit(600);self.complete(jobs,700);self.complete(jobs,800)
        self.assertEqual(engine.state.decisions[-1]['reason_codes'],['NO_ADDED_GUIDANCE_VALUE'])
        jobs.pump(1000);jobs.submit(1100)
        self.assertIsNone(jobs.future)
        self.assertEqual(len(engine.reasoner.snapshots),2)

    def test_corrected_withdrawn_or_invalid_check_cannot_trigger_replacement(self):
        for change in ('correction','withdraw','invalid'):
            with self.subTest(change=change):
                engine,jobs=self.jobs()
                candidate=engine.prepare(600)
                if change=='correction':engine.push(event('c2','A correction.',start=300,kind='TRANSCRIPT_CORRECTED'))
                elif change=='withdraw':engine.controls(consent_active=False)
                else:candidate['error']='INVALID_RELEVANCE_CHECK'
                jobs.future=Future();jobs.future.set_result(candidate)
                jobs.pump(700)
                self.assertIsNone(jobs.future)
                self.assertEqual(len(engine.reasoner.snapshots),1)
                self.assertFalse(engine.state.decisions[-1].get('issued',False))

    def test_overtaken_drop_generates_once_for_new_speech_then_stops_on_wait(self):
        engine,jobs=self.jobs()
        candidate=engine.prepare(600)
        engine.push(event('c3','Another thought.',start=650))
        engine.reasoner.build=empty_attentive_guidance
        jobs.future=Future();jobs.future.set_result(candidate)
        jobs.pump(700)
        self.assertTrue(engine.state.decisions[-1]['retired_obsolete_insight'])
        self.assertFalse(engine.state.decisions[-1].get('issued',False))
        self.complete(jobs,800)
        self.assertEqual(engine.reasoner.snapshots[-1]['latest_turn']['turn_id'],'c3')
        self.assertEqual(len(engine.reasoner.checks),1)
        self.assertEqual(len(engine.reasoner.snapshots),2)
        jobs.pump(900);jobs.submit(1000)
        self.assertIsNone(jobs.future)

    def test_pending_newer_speech_is_not_replaced_by_old_drop_snapshot(self):
        engine,jobs=self.jobs()
        candidate=engine.prepare(600)
        jobs.future=Future();jobs.future.set_result(candidate)
        engine.push(event('c3','We already found a way.',start=650))
        engine.reasoner.verdict='KEEP'
        jobs._capture(700,immediate=True)
        jobs.pump(700);self.complete(jobs,800)
        self.assertEqual(engine.reasoner.snapshots[-1]['latest_turn']['turn_id'],'c3')
        self.assertEqual(len(engine.reasoner.checks),1)  # never recheck the already dropped wording
        self.assertEqual(len(engine.reasoner.snapshots),2)
        self.assertTrue(engine.state.decisions[-1]['issued'])


if __name__=='__main__':unittest.main()
