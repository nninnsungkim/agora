"""Concurrent speech and preparation lifecycle. Authored outputs, not AI quality."""
from copy import deepcopy
from threading import Event
import unittest
from unittest.mock import patch

from src.coaching_jobs import CoachingJobs
from src.ede.context import coaching_context
from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.state import ConversationState


def event(tid, words='An unfinished comparison.', *, role='CHILD', start=0, kind='TRANSCRIPT_FINAL'):
    return dict(turn_id=tid, text=words, speaker=role, speaker_id='parent' if role=='PARENT' else 'child',
                start_ms=start, end_ms=start+100, event_type=kind, asr_confidence=1,
                speaker_confidence=1, source='TIMED_TEXT', input_kind='SYNTHETIC_TEXT')


def proposal(snapshot):
    result=empty_attentive_guidance(snapshot)
    result['guidance']=dict(message='Which change would let you tell what made the difference?',
                            evidence_turn_ids=['c1'],confidence='HIGH')
    result['learning_update']=dict(plan=dict(opportunity='The comparison is unresolved.',
        intended_child_action='Choose what to hold constant.',evidence_turn_ids=['c1']),review=None)
    return result


class Reasoner:
    mode='TEST_FIXTURE_NOT_AI'
    contract='guidance.v1.5'
    def __init__(self): self.snapshots=[];self.build=proposal
    def reason(self,snapshot):
        self.snapshots.append(deepcopy(snapshot))
        return self.build(snapshot)


def engine(enabled=True):
    state=ConversationState('moving-test')
    state.set_controls(consent_active=True,context_consent_active=True)
    result=Engine(state,Reasoner(),preparation_enabled=enabled)
    result.push(event('c1'))
    return result


class PreparationTests(unittest.TestCase):
    def test_unproven_reuse_is_opt_in_and_constructor_can_override(self):
        with patch.dict('os.environ', {}, clear=True):
            self.assertFalse(Engine(ConversationState('default'), Reasoner()).preparation.enabled)
        with patch.dict('os.environ', {'EDE_PREPARED_ANALYSIS':'1'}):
            self.assertTrue(Engine(ConversationState('experiment'), Reasoner()).preparation.enabled)
            self.assertFalse(Engine(ConversationState('control'), Reasoner(), preparation_enabled=False).preparation.enabled)

    def prepare_stale(self,e):
        pending=e.prepare(200)
        e.push(event('c2','There might be another way.',start=300))
        result=e.commit(pending,500)
        self.assertEqual(result['reason_codes'],['STALE_STATE_INVALIDATED'])
        self.assertNotIn('issued',result)
        self.assertEqual(e.state.display_history,[])
        return pending,result

    def test_stale_valid_analysis_is_reused_but_old_card_never_reversioned(self):
        e=engine();old,result=self.prepare_stale(e)
        self.assertIsNotNone(result['analysis_saved_as'])
        candidate=e.prepare(600)
        sent=e.reasoner.snapshots[-1]
        prepared=sent['prepared_opportunities'][0]
        self.assertEqual(prepared['new_turn_ids'],['c2'])
        self.assertEqual(prepared['based_on_state_version'],old['snapshot_version'])
        self.assertNotEqual(prepared['based_on_state_version'],sent['state_version'])
        self.assertNotIn('_fence',prepared)
        self.assertEqual(coaching_context(sent,compact=True)['prepared_opportunities'],sent['prepared_opportunities'])
        self.assertEqual(e.state.learning_history,[])  # No fictional uptake from an unshown draft.
        fresh=e.commit(candidate,700)
        self.assertTrue(fresh['issued'])
        self.assertEqual(fresh['used_candidate_state_version'],e.state.version)
        self.assertEqual(len(e.reasoner.snapshots),2)
        self.assertEqual(e.preparation_diagnostics(700)['pending'],[])

    def test_independent_discovery_retires_preparation_on_fresh_wait(self):
        e=engine();self.prepare_stale(e)
        e.push(event('c3','I will keep the same car and change just the ramp.',start=600))
        e.reasoner.build=empty_attentive_guidance
        result=e.decide(800)
        self.assertEqual(result['decision'],'WAIT')
        self.assertTrue(result['preparation_used_ids'])
        self.assertEqual(e.preparation_diagnostics(800)['pending'],[])
        self.assertEqual(e.state.display_history,[])

    def test_real_worker_finishes_while_words_continue_and_rejudges_latest(self):
        e=engine();entered,release=Event(),Event()
        def slow(s):
            if not e.reasoner.snapshots[:-1]:
                entered.set();self.assertTrue(release.wait(2));return proposal(s)
            return empty_attentive_guidance(s)
        e.reasoner.build=slow;jobs=CoachingJobs(e)
        try:
            jobs.submit(200);self.assertTrue(entered.wait(1))
            for i,words in enumerate(('Wait','Wait, I can','Wait, I can change just one')):
                e.push(event('c2',words,start=300,kind='TRANSCRIPT_PARTIAL'))
            e.controls(child_is_speaking=True)
            release.set();jobs.future.result(timeout=2);jobs.pump(700)
            self.assertEqual(e.state.display_history,[])
            self.assertEqual(len(e.preparation_diagnostics(700)['pending']),1)
            e.push(event('c2','Wait, I can change just one.',start=300))
            e.controls(child_is_speaking=False)
            jobs.submit(800);jobs.future.result(timeout=2);jobs.pump(900)
            self.assertTrue(e.reasoner.snapshots[-1]['prepared_opportunities'])
            self.assertEqual(e.reasoner.snapshots[-1]['session_evidence'][-1]['text'],'Wait, I can change just one.')
            self.assertEqual(e.state.display_history,[])
        finally:
            release.set();jobs.close()

    def test_corrected_deleted_or_reassigned_evidence_cannot_resurrect_late_analysis(self):
        for kind in ('TRANSCRIPT_CORRECTED','SPEAKER_REASSIGNED','TRANSCRIPT_RETRACTED'):
            with self.subTest(kind=kind):
                e=engine();pending=e.prepare(200)
                e.push(event('c1','A different statement.',kind=kind,role='PARENT'))
                result=e.commit(pending,500)
                self.assertIsNone(result['analysis_saved_as'])
                self.assertEqual(e.preparation_diagnostics(500)['pending'],[])

    def test_pause_revocation_and_boundary_survive_resume_and_reconsent(self):
        for control in ('paused','consent_active','context_consent_active','safety_event','child_wants_stop'):
            with self.subTest(control=control):
                e=engine();pending=e.prepare(200)
                enabled=control not in ('consent_active','context_consent_active')
                e.controls(**{control:enabled});e.controls(**{control:not enabled})
                self.assertIsNone(e.commit(pending,500)['analysis_saved_as'])
                self.assertEqual(e.preparation_diagnostics(500)['pending'],[])

    def test_context_and_knowledge_changes_invalidate_preparation(self):
        e=engine();self.prepare_stale(e)
        e.set_family_context(dict(version='v2',records=[],source_manifest=[],evidence=[]))
        self.assertEqual(e.preparation_diagnostics(600)['pending'],[])
        e=engine();pending=e.prepare(200)
        e.state.knowledge_context['status']='EXPIRED'
        self.assertIsNone(e.commit(pending,500)['analysis_saved_as'])

    def test_confirmed_discussion_change_retires_unshown_drafts_and_fences_late_ones(self):
        e = engine()
        self.addCleanup(e.close)
        self.prepare_stale(e)
        self.assertTrue(e.preparation_diagnostics(550)['pending'])
        pending = e.prepare(600)
        e.push(event('new', 'Could silence be part of a song?', start=700))
        e.confirm_discussion_change('new', 850)
        self.assertIsNone(e.commit(pending, 900)['analysis_saved_as'])
        self.assertEqual(e.preparation_diagnostics(900)['pending'], [])
        e.prepare(950, manual_request=True)
        self.assertEqual(e.reasoner.snapshots[-1]['discussion_boundary']['turn_id'], 'new')

    def test_expiry_and_close_leave_no_timer_based_display(self):
        e=engine();self.prepare_stale(e)
        self.assertEqual(e.preparation_diagnostics(120201)['pending'],[])
        self.assertEqual(e.state.display_history,[])
        e=engine();pending=e.prepare(200);e.close()
        self.assertIsNone(e.commit(pending,500)['analysis_saved_as'])

    def test_switch_off_preserves_original_no_reuse_path(self):
        e=engine(False);_,r=self.prepare_stale(e)
        self.assertIsNone(r['analysis_saved_as'])
        e.prepare(600)
        self.assertNotIn('prepared_opportunities',e.reasoner.snapshots[-1])

    def test_missing_confidence_still_cannot_dispatch_or_seed_preparation(self):
        e=engine();e.controls(asr_reliability='INSUFFICIENT')
        result=e.decide(200)
        self.assertEqual(result['reason_codes'],['UNCERTAIN_TRANSCRIPT_OR_SPEAKER'])
        self.assertEqual(e.reasoner.snapshots,[])
        self.assertEqual(e.preparation_diagnostics(200)['pending'],[])


if __name__=='__main__':unittest.main()
