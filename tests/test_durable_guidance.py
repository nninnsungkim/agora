"""Authored continuing dialogue: lifecycle assertions, not model quality ratings."""
from copy import deepcopy
from threading import Event
import unittest

from src.coaching_jobs import CoachingJobs
from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.presentation import automatic_set_count
from src.ede.state import ConversationState
from tests.test_coaching_preparation import event
from tests.test_coaching_relevance import Checker


FIRST = ('The fold changes the shape without adding paper. When you compare designs, '
         'keep the amount of paper and the gap the same. Let Maya choose a shape '
         'and predict where it will bend before adding the pennies.')
NEXT = ('Both shapes held ten pennies, so strength no longer separates them. '
        'Let Maya choose another job for her bridge: carrying the bus or making '
        'room for a boat underneath. What would she change for that job?')


def guide(s, message=FIRST, *, replace=False):
    r=empty_attentive_guidance(s)
    tid=s['latest_turn']['turn_id']
    r['guidance']=dict(message=message,evidence_turn_ids=[tid],confidence='HIGH')
    r['learning_update']=dict(plan=dict(opportunity='Authored mechanics-only contribution.',
        intended_child_action='Choose a comparison and predict its result.',evidence_turn_ids=[tid]),review=None)
    if replace:r['retire_display_id']=s['active_guidance']['display_id']
    return r


def ready():
    r=Checker();r.durable_guidance=True;r.review_interval_ms=15000;r.build=guide
    e=Engine(ConversationState('durable-fixture'),r,require_render_ack=True)
    e.controls(consent_active=True)
    e.push(event('c1','It bends in the middle. More paper or fold it?',start=0))
    return e


class DurableGuidanceTests(unittest.TestCase):
    def test_cited_evidence_outlives_recent_transcript_window_and_clears_on_correction(self):
        from src.iphone_experiment import Rehearsal
        e=ready();self.addCleanup(e.close);self.display(e)
        app=Rehearsal();app.engine=e;app.phase='live';app.now=lambda:25000
        for n in range(2,21):
            e.push(event(f'c{n}',f'Later words {n}',start=n*1000))
        view=app.view(e.state.session_id,include_turns=True)
        self.assertNotIn('c1',[t['turn_id'] for t in view['turns']])
        self.assertEqual([t['turn_id'] for t in view['guidance_evidence']],['c1'])
        unchanged=app.view(e.state.session_id,view['presentation']['revision'],include_turns=True)
        self.assertEqual(unchanged['guidance_evidence'],view['guidance_evidence'])
        e.push(event('c1','Actually this was cardboard.',kind='TRANSCRIPT_CORRECTED'))
        self.assertEqual(app.view(e.state.session_id,include_turns=True)['guidance_evidence'],[])

    def display(self,e):
        result=e.decide(200)
        self.assertTrue(result['issued'])
        e.acknowledge_render(result['display_id'],250)
        return result['display_id']

    def test_new_speech_and_later_wait_keep_exact_card_without_new_exposure(self):
        e=ready();self.addCleanup(e.close);did=self.display(e)
        revision=e.state.presentation_revision
        for n in range(1,4):
            e.push(event('c2','I will try '+str(n),start=1000,kind='TRANSCRIPT_PARTIAL'))
            self.assertEqual(e.presentation(1000+n)['card']['display_id'],did)
        e.push(event('c2','Let me find the other piece of paper.',start=1200))
        e.reasoner.build=empty_attentive_guidance
        decision=e.decide(20000)
        self.assertEqual(decision['guidance_retained'],did)
        self.assertEqual(e.presentation(60000)['card']['guidance']['message'],FIRST)
        self.assertEqual(e.state.presentation_revision,revision)
        self.assertEqual(len(e.state.display_history),1)
        self.assertEqual(automatic_set_count(e.state.display_history,20000),1)
        self.assertEqual(e.state.display_history[0]['rendered_at_ms'],250)
        self.assertFalse(e.state.learning_history[0]['reviews'])

    def test_unrequested_replacement_does_not_displace_or_queue_a_second_card(self):
        e=ready();self.addCleanup(e.close);did=self.display(e)
        e.push(event('c2','The gap is the same.',start=1000))
        e.reasoner.build=lambda s:guide(s,NEXT)
        result=e.decide(20000)
        self.assertEqual(result['reason_codes'],['ACTIVE_GUIDANCE_RETAINED'])
        self.assertEqual(e.presentation(21000)['card']['display_id'],did)
        self.assertEqual(e.preparation.records,[])
        self.assertEqual(len(e.state.learning_history),1)

    def test_explicit_replacement_survives_new_speech_with_current_applicability(self):
        e=ready();self.addCleanup(e.close);did=self.display(e)
        e.push(event('c2','Both held ten pennies. The bus fits on one but not the other.',start=1000))
        e.reasoner.build=lambda s:guide(s,NEXT,replace=True)
        draft=e.prepare(2000)
        e.push(event('c3','The toy bus is under your chair.',start=2200))
        stale=e.commit(draft,2500)
        self.assertFalse(stale.get('issued'))
        self.assertEqual(e.state.active_card['display_id'],did)
        checked=e.decide(3000)
        self.assertTrue(checked['issued'])
        self.assertEqual(checked['guidance']['message'],NEXT)
        self.assertEqual(checked['reasoning']['retire_display_id'],did)
        self.assertEqual(e.state.display_history[0]['retired_at_ms'],3000)
        e.acknowledge_render(checked['display_id'],3100)
        self.assertEqual(len(e.state.display_history),2)

    def test_obsolete_card_can_retire_without_forcing_another_message(self):
        e=ready();self.addCleanup(e.close);did=self.display(e)
        e.push(event('c2','We finished both tests. I want to read now.',start=1000))
        def retire(s):
            r=empty_attentive_guidance(s);r['retire_display_id']=did;return r
        e.reasoner.build=retire
        result=e.decide(20000)
        self.assertEqual(result['decision'],'WAIT')
        self.assertIsNone(e.presentation(20000)['card'])
        self.assertEqual(len(e.state.display_history),1)

    def test_corrected_sources_and_controls_clear_immediately(self):
        for change in ('TRANSCRIPT_CORRECTED','SPEAKER_REASSIGNED','TRANSCRIPT_RETRACTED','pause','withdraw'):
            with self.subTest(change=change):
                e=ready();self.addCleanup(e.close);self.display(e)
                late=e.prepare(1000)
                if change=='pause':e.controls(paused=True)
                elif change=='withdraw':e.controls(consent_active=False)
                else:e.push(event('c1','Actually this was cardboard.',kind=change))
                self.assertIsNone(e.state.active_card)
                self.assertFalse(e.commit(late,2000).get('issued'))

    def test_governor_floor_cap_and_render_lease_remain_authoritative(self):
        e=ready();self.addCleanup(e.close);did=self.display(e)
        e.push(event('c2','Both bridges held.',start=1000))
        e.reasoner.build=lambda s:guide(s,NEXT,replace=True)
        e.controls(child_is_speaking=True)
        self.assertEqual(e.decide(2000)['reason_codes'],['CHILD_HAS_FLOOR'])
        self.assertIsNone(e.state.active_card)  # The old advice was explicitly obsolete.
        e.controls(child_is_speaking=False)
        e.state.display_history.extend(dict(display_id=f'cap{i}',automatic=True,issued_at_ms=2000,
            displayed_at_ms=2100,rendered_at_ms=2100,invalidated=False) for i in range(9))
        self.assertEqual(e.decide(3000)['reason_codes'],['RATE_LIMIT_10_SETS_60S'])
        other=ready();self.addCleanup(other.close);issued=other.decide(200)
        self.assertIsNone(other.presentation(5201)['card'])
        with self.assertRaises(ValueError):other.acknowledge_render(issued['display_id'],5201)

    def test_batching_accumulates_all_turns_and_uses_dispatch_clock(self):
        e=ready();self.addCleanup(e.close);e.reasoner.build=empty_attentive_guidance
        jobs=CoachingJobs(e);self.addCleanup(jobs.close)
        jobs.submit(200);jobs.future.result(timeout=2);jobs.pump(201)
        for n in range(2,5):
            e.push(event(f'c{n}',f'Next piece of the explanation {n}.',start=n*1000))
            jobs.submit(n*1000+100)
        jobs.pump(15199)
        self.assertIsNone(jobs.future)
        jobs.pump(15200);jobs.future.result(timeout=2);jobs.pump(15201)
        self.assertEqual(len(e.reasoner.snapshots),2)
        self.assertEqual(len(e.reasoner.snapshots[-1]['session_evidence']),4)
        self.assertEqual(e.reasoner.snapshots[-1]['now_ms'],15200)
        jobs.pump(120000)
        self.assertIsNone(jobs.future)  # A timer alone never creates a request.

    def test_pending_work_does_not_block_transcription_or_erase_existing_card(self):
        e=ready();self.addCleanup(e.close);did=self.display(e)
        entered,release=Event(),Event()
        def slow(s):
            entered.set();release.wait(2);return empty_attentive_guidance(s)
        e.reasoner.build=slow;jobs=CoachingJobs(e);self.addCleanup(jobs.close)
        e.push(event('c2','I can use the marks to keep the gap.',start=1000))
        jobs.submit(1200);self.assertTrue(entered.wait(1))
        try:
            e.push(event('c3','Hold on, I need another penny.',start=1500))
            jobs.submit(1700)
            self.assertEqual(e.state.active_card['display_id'],did)
        finally:release.set()
        jobs.future.result(timeout=2);jobs.pump(1800)
        self.assertEqual(e.state.active_card['display_id'],did)
        self.assertEqual(e.state.decisions[-1]['reason_codes'],['STALE_STATE_INVALIDATED'])
        jobs.pump(16200);jobs.future.result(timeout=2);jobs.pump(16201)
        self.assertEqual(e.state.decisions[-1]['guidance_retained'],did)


if __name__=='__main__':unittest.main()
