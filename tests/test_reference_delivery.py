"""Passive talking-point delivery with authored judgments, not model quality."""
from copy import deepcopy
import unittest

from src.ede.contracts import empty_attentive_guidance
from src.ede.governor import govern
from tests.test_durable_guidance import ready, guide, FIRST, NEXT
from tests.test_coaching_preparation import event


class ReferenceDeliveryTests(unittest.TestCase):
    def engine(self):
        e=ready();e.reference_delivery=True;e.reasoner.reference_delivery=True
        self.addCleanup(e.close)
        return e

    def display(self,e):
        result=e.decide(200)
        self.assertTrue(result.get('issued'),result)
        e.acknowledge_render(result['display_id'],250)
        return result['display_id']

    def test_final_and_partial_additions_deliver_without_rewriting_original_version(self):
        e=self.engine();candidate=e.prepare(200);original=deepcopy(candidate['reasoning'])
        e.push(event('c2','The pencil is under the cup.',role='PARENT',start=300))
        e.push(event('c3','I could',start=450,kind='TRANSCRIPT_PARTIAL'))
        # The real input path marks an unfinished new fragment insufficient;
        # that must not downgrade already validated, unchanged source speech.
        e.controls(child_is_speaking=True,asr_reliability='INSUFFICIENT')
        result=e.commit(candidate,600)
        self.assertTrue(result.get('issued'),result)
        self.assertEqual(result['guidance']['message'],FIRST)
        self.assertEqual(candidate['reasoning'],original)
        self.assertEqual(result['used_candidate_state_version'],original['state_version'])
        self.assertGreater(result['state_version'],original['state_version'])
        self.assertEqual(result['reference_delivery']['additional_completed_turns'],1)
        self.assertEqual(result['reference_delivery']['reviewed_through_turn_id'],'c1')
        self.assertEqual(e.reasoner.checks,[])
        e.acknowledge_render(result['display_id'],650)

    def test_working_child_and_parent_question_are_not_display_interruptions(self):
        for kind in ('working','question'):
            with self.subTest(kind=kind):
                e=self.engine()
                if kind=='working':
                    def working(s):
                        r=guide(s);r['attention']['child_working_turn_ids']=['c1'];return r
                    e.reasoner.build=working
                else:e.push(event('p2','What could you try?',role='PARENT',start=150))
                e.controls(child_is_speaking=True)
                self.assertTrue(e.decide(500).get('issued'))

    def test_default_immediate_mode_still_rejects_stale_and_floor(self):
        e=ready();self.addCleanup(e.close);candidate=e.prepare(200)
        e.push(event('c2','New evidence',start=300))
        self.assertEqual(e.commit(candidate,500)['reason_codes'],['STALE_STATE_INVALIDATED'])
        e.controls(child_is_speaking=True)
        self.assertEqual(e.decide(600)['reason_codes'],['CHILD_HAS_FLOOR'])

    def test_wait_retains_and_explicit_replacement_survives_continuing_speech(self):
        e=self.engine();first=self.display(e);revision=e.state.presentation_revision
        e.push(event('c2','The gap is the same.',start=1000))
        e.reasoner.build=empty_attentive_guidance
        wait=e.prepare(1200)
        e.push(event('c3','Where did the penny go?',start=1300))
        retained=e.commit(wait,1500)
        self.assertEqual(retained['guidance_retained'],first)
        self.assertEqual(e.state.presentation_revision,revision)
        self.assertEqual(e.state.active_card['last_reviewed_state_version'],wait['snapshot_version'])
        e.reasoner.build=lambda s:guide(s,NEXT,replace=True)
        replacement=e.prepare(1600)
        e.push(event('c4','Here it is.',role='PARENT',start=1700))
        result=e.commit(replacement,1900)
        self.assertTrue(result.get('issued'),result)
        self.assertNotEqual(result['display_id'],first)
        self.assertEqual(e.state.display_history[0]['retired_at_ms'],1900)
        self.assertEqual(len(e.state.display_history),2)

    def test_retirement_without_replacement_does_not_need_silence(self):
        e=self.engine();did=self.display(e)
        def retire(s):
            r=empty_attentive_guidance(s);r['retire_display_id']=did;return r
        e.reasoner.build=retire;candidate=e.prepare(500)
        e.push(event('c2','The bus fits now.',start=600))
        result=e.commit(candidate,800)
        self.assertIsNone(e.state.active_card)
        self.assertEqual(result['decision'],'WAIT')

    def test_correction_retraction_and_reassignment_reject_pending_and_clear_shown(self):
        for kind in ('TRANSCRIPT_CORRECTED','TRANSCRIPT_RETRACTED','SPEAKER_REASSIGNED'):
            with self.subTest(kind=kind):
                e=self.engine();self.display(e);candidate=e.prepare(1000)
                e.push(event('c1','Actually this is cardboard.',kind=kind))
                self.assertIsNone(e.state.active_card)
                self.assertFalse(e.commit(candidate,1200).get('issued'))

    def test_cancel_then_restore_controls_cannot_resurrect_old_candidate(self):
        for key,value in (('consent_active',False),('context_consent_active',False),
                          ('paused',True),('safety_event',True),('child_wants_stop',True)):
            with self.subTest(key=key):
                e=self.engine();e.controls(context_consent_active=True)
                candidate=e.prepare(200)
                e.controls(**{key:value})
                self.assertFalse(e.commit(candidate,300).get('issued'))
                e.controls(**{key:not value})
                self.assertFalse(e.commit(candidate,400).get('issued'))

    def test_changed_scope_learning_or_display_target_rejects_old_reference(self):
        for change in ('family','knowledge','learning','display'):
            with self.subTest(change=change):
                e=self.engine();e.controls(context_consent_active=True);candidate=e.prepare(200)
                if change=='family':e.state.family_context_version='new-family-version'
                elif change=='knowledge':e.state.knowledge_context['status']='EXPIRED'
                elif change=='learning':e.state.learning_revision+=1
                else:e.state.active_card={'display_id':'a-newer-card'}
                self.assertFalse(e.commit(candidate,300).get('issued'))

    def test_citations_and_source_reliability_are_not_relaxed(self):
        for invalid in ('missing','wrong_role','low_confidence','unverified_knowledge','bad_version'):
            with self.subTest(invalid=invalid):
                e=self.engine()
                if invalid=='wrong_role':e.state.turns['c1']['speaker']='OTHER'
                elif invalid=='low_confidence':e.state.turns['c1']['asr_confidence']=.1
                def bad(s):
                    r=guide(s)
                    if invalid=='missing':r['guidance']['evidence_turn_ids']=['missing']
                    elif invalid=='unverified_knowledge':r['safeguards']['requires_verified_knowledge']=True
                    elif invalid=='bad_version':r['state_version']+=100
                    return r
                e.reasoner.build=bad
                self.assertFalse(e.decide(200).get('issued'))

    def test_reflection_still_needs_actual_interaction_evidence(self):
        e=self.engine()
        def ungrounded(s):
            r=guide(s);r['learning_update']['plan']['intended_child_action']=None;return r
        e.reasoner.build=ungrounded
        self.assertEqual(e.decide(200)['reason_codes'],['REFLECTION_NEEDS_INTERACTION_EVIDENCE'])

    def test_rate_cap_and_render_lease_still_apply(self):
        e=self.engine()
        e.state.display_history=[dict(display_id=f'd{i}',automatic=True,issued_at_ms=100,
            rendered_at_ms=120,displayed_at_ms=120,invalidated=False) for i in range(10)]
        self.assertEqual(e.decide(200)['reason_codes'],['RATE_LIMIT_10_SETS_60S'])
        e=self.engine();result=e.decide(200)
        self.assertIsNone(e.presentation(5201)['card'])
        with self.assertRaises(ValueError):e.acknowledge_render(result['display_id'],5201)

    def test_governor_rejects_mismatched_reference_not_just_a_boolean_bypass(self):
        e=self.engine();candidate=e.prepare(200)
        basis=deepcopy(candidate['reference_basis']);basis['session_evidence'][0]['text']='Forged evidence'
        result=govern(e.state.snapshot(300),candidate['reasoning'],candidate_version=candidate['snapshot_version'],reference_basis=basis)
        self.assertEqual(result['reason_codes'],['INVALID_REFERENCE_BASIS'])


if __name__=='__main__':unittest.main()
