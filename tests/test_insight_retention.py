"""Delivery decisions with authored semantic relations, not AI quality scores."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance, validate, ATTENTIVE_GUIDANCE_SCHEMA
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.presentation import automatic_set_count
from tests.test_durable_guidance import ready, guide, FIRST, NEXT
from tests.test_coaching_preparation import event


class InsightRetentionTests(unittest.TestCase):
    def engine(self):
        e=ready();self.addCleanup(e.close)
        e.reference_delivery=e.reasoner.reference_delivery=True
        e.replacement_enabled=e.reasoner.replacement_enabled=True
        e.reasoner.guidance_change=None
        result=e.decide(200);self.assertTrue(result.get('issued'),result)
        e.acknowledge_render(result['display_id'],250)
        return e,result['display_id']

    def proposal(self,e,relation,*,message=NEXT,ids=None):
        def build(s):
            e.reasoner.guidance_change=(dict(relation=relation,
                evidence_turn_ids=ids or [s['latest_turn']['turn_id']],
                contribution='Authored relationship for lifecycle testing.',
                advantage='An authored new test unavailable in the current card or dialogue.' if relation=='EXTENDS' else None) if relation else None)
            r=guide(s,message,replace=True) if message else empty_attentive_guidance(s)
            r['retire_display_id']=s['active_guidance']['display_id']
            return r
        e.reasoner.build=build

    def test_recaps_do_not_replace_or_accumulate_as_unshown_plans(self):
        e,did=self.engine();revision=e.state.presentation_revision
        self.proposal(e,'ALTERNATIVE',message='Ask about the plan your child just suggested.')
        for n in range(2,5):
            e.push(event(f'c{n}',f'More conversation {n}',start=n*1000))
            draft=e.prepare(n*1000+200)
            e.push(event(f'p{n}','Let me think',role='PARENT',start=n*1000+250,kind='TRANSCRIPT_PARTIAL'))
            result=e.commit(draft,n*1000+400)
            self.assertEqual(result['reason_codes'],['UNRESOLVED_INSIGHT_RETAINED'])
            self.assertEqual(result['guidance_retained'],did)
        self.assertEqual(e.presentation(149000)['card']['guidance']['message'],FIRST)
        self.assertEqual(e.state.presentation_revision,revision)
        self.assertNotIn('retired_at_ms',e.state.display_history[0])
        self.assertEqual(len(e.state.display_history),1)
        self.assertEqual(len(e.state.learning_history),1)
        self.assertEqual(e.preparation.records,[])
        self.assertEqual(automatic_set_count(e.state.display_history,10000),1)

    def test_building_on_open_insight_replaces_during_continued_speech(self):
        e,did=self.engine();e.push(event('c2','Both held ten; what about a taller bus?',start=1000))
        self.proposal(e,'EXTENDS');draft=e.prepare(1200)
        e.push(event('c3','The bus is on the chair.',start=1300))
        result=e.commit(draft,1500)
        self.assertTrue(result.get('issued'),result)
        self.assertNotEqual(result['display_id'],did)
        self.assertEqual(e.state.display_history[0]['retired_at_ms'],1500)
        self.assertEqual(e.state.active_card['reviewed_through_ms'],1100)
        e.acknowledge_render(result['display_id'],1550)

    def test_unestablished_comparison_or_old_evidence_keeps_card(self):
        for relation,ids,reason in [(None,None,'GUIDANCE_CHANGE_NOT_ESTABLISHED'),
                ('EXTENDS',['invented'],'GUIDANCE_CHANGE_INVALID_EVIDENCE'),
                ('EXTENDS',['c1'],'GUIDANCE_CHANGE_NEEDS_NEW_EVIDENCE')]:
            with self.subTest(reason=reason):
                e,did=self.engine();e.push(event('c2','Another thought.',start=1000))
                self.proposal(e,relation,ids=ids)
                result=e.decide(1200)
                self.assertEqual(result['reason_codes'],[reason])
                self.assertEqual(e.state.active_card['display_id'],did)

    def test_addressed_can_retire_but_alternative_cannot_erase_without_replacement(self):
        for relation,retired in [('ADDRESSED',True),('OUTDATED',True),('ALTERNATIVE',False)]:
            with self.subTest(relation=relation):
                e,did=self.engine();e.push(event('c2','We tested that and moved on.',start=1000))
                self.proposal(e,relation,message=None)
                e.decide(1200)
                self.assertEqual(e.state.active_card is None,retired)

    def test_rejected_extension_keeps_old_card_but_outdated_premise_is_removed(self):
        for relation in ('EXTENDS','ADDRESSED','OUTDATED'):
            with self.subTest(relation=relation):
                e,did=self.engine();e.push(event('c2','Another result.',start=1000))
                e.state.display_history.extend(dict(display_id=f'cap{i}',automatic=True,issued_at_ms=500,
                    displayed_at_ms=550,rendered_at_ms=550,invalidated=False) for i in range(9))
                self.proposal(e,relation)
                result=e.decide(1200)
                self.assertEqual(result['reason_codes'],['RATE_LIMIT_10_SETS_60S'])
                self.assertEqual(e.state.active_card is None,relation=='OUTDATED')
                self.assertEqual('retired_at_ms' in e.state.display_history[0],relation=='OUTDATED')

    def test_corrections_and_consent_still_clear_and_invalidate_pending_replacement(self):
        for change in ('TRANSCRIPT_CORRECTED','SPEAKER_REASSIGNED','TRANSCRIPT_RETRACTED','withdraw'):
            with self.subTest(change=change):
                e,did=self.engine();e.push(event('c2','Both held.',start=1000))
                self.proposal(e,'EXTENDS');draft=e.prepare(1200)
                if change=='withdraw':e.controls(consent_active=False)
                else:e.push(event('c1','Actually that was cardboard.',kind=change))
                self.assertIsNone(e.state.active_card)
                self.assertFalse(e.commit(draft,1500).get('issued'))

    def test_replacement_evidence_correction_rejects_even_if_card_cites_other_turn(self):
        e,did=self.engine();e.push(event('c2','Both held.',start=1000))
        self.proposal(e,'EXTENDS');draft=e.prepare(1200)
        e.push(event('c2','Actually neither held.',start=1000,kind='TRANSCRIPT_CORRECTED'))
        result=e.commit(draft,1500)
        self.assertFalse(result.get('issued'))

    def test_manual_request_can_change_direction_and_participation_still_wins(self):
        e,did=self.engine();e.push(event('c2','Different question.',start=1000))
        self.proposal(e,'ALTERNATIVE')
        self.assertTrue(e.decide(1200,manual_request=True).get('issued'))
        e.controls(child_wants_stop=True)
        result=e.decide(1500)
        self.assertFalse(result.get('issued'))
        self.assertIsNone(e.state.active_card)

    def test_same_generation_transports_comparison_outside_governor_contract(self):
        e,did=self.engine();e.push(event('c2','Another comparison.',start=1000))
        snap=e.state.snapshot(1200)
        with patch.dict('os.environ',{'OPENAI_API_KEY':'fixture-not-a-key'},clear=True):
            reasoner=GuidedReasoner(allow_paid_api=True,enable_search=False)
        output={**guide(snap,NEXT,replace=True),'speaker_assignments':[],
            'guidance_change':dict(relation='EXTENDS',evidence_turn_ids=['c2'],contribution='Adds a different test of the same distinction.',
                advantage='A new test of the size constraint that neither the parent nor current card provides.')}
        with patch.object(reasoner.provider,'reason',return_value=deepcopy(output)) as provider, \
                patch.object(reasoner,'check_relevance',side_effect=AssertionError('No extra model review')):
            result=reasoner.reason(snap)
        provider.assert_called_once()
        validate(result,ATTENTIVE_GUIDANCE_SCHEMA)
        self.assertEqual(reasoner.guidance_change,output['guidance_change'])
        with patch.object(reasoner.provider,'reason',return_value={**empty_attentive_guidance(snap),'speaker_assignments':[]}):
            reasoner.reason(snap)
        self.assertIsNone(reasoner.guidance_change)

    def test_extension_label_without_advantage_cannot_replace_an_open_insight(self):
        for advantage in (None,'', '  ', 'MISSING_ARCHIVED_FIELD'):
            with self.subTest(advantage=advantage):
                e,did=self.engine();e.push(event('p2','Look at the ones place.',role='PARENT',start=1000))
                self.proposal(e,'EXTENDS',message='Look at the ones place to check the answer.')
                candidate=e.prepare(1200)
                if advantage=='MISSING_ARCHIVED_FIELD':candidate['guidance_change'].pop('advantage')
                else:candidate['guidance_change']['advantage']=advantage
                e.push(event('c3','Let me try again.',start=1300))
                result=e.commit(candidate,1500)
                self.assertEqual(result['reason_codes'],['NO_REPLACEMENT_ADVANTAGE'])
                self.assertEqual(e.presentation(1600)['card']['display_id'],did)
                self.assertNotIn('retired_at_ms',e.state.display_history[0])
                self.assertEqual(len(e.state.learning_history),1)
                self.assertEqual(e.preparation.records,[])

    def test_comparison_precedes_new_plan_and_uses_actual_incumbent_intent(self):
        e,_=self.engine();snap=e.state.snapshot(1200)
        with patch.dict('os.environ',{'OPENAI_API_KEY':'fixture-not-a-key'},clear=True):
            reasoner=GuidedReasoner(allow_paid_api=True,enable_search=False)
        fields=list(reasoner.output_schema['properties'])
        self.assertLess(fields.index('guidance_change'),fields.index('learning_update'))
        self.assertLess(fields.index('guidance_change'),fields.index('retire_display_id'))
        comparison=list(reasoner.output_schema['properties']['guidance_change']['properties'])
        self.assertLess(comparison.index('relation'),comparison.index('advantage'))
        packet=reasoner.build_context(snap)
        self.assertEqual(packet['active_guidance']['learning_intent'],snap['learning_history'][-1]['plan'])
        packet['active_guidance']['learning_intent']['opportunity']='Changed only in the test packet'
        self.assertNotEqual(packet['active_guidance']['learning_intent'],snap['learning_history'][-1]['plan'])
        snap['learning_history'][-1]['invalidated']=True
        self.assertNotIn('learning_intent',reasoner.build_context(snap).get('active_guidance',{}))

    def test_outdated_without_successor_or_duplicate_retirement_command_clears_during_speech(self):
        e,did=self.engine();e.push(event('c2','We finished that. Here is the next problem.',start=1000))
        with patch.dict('os.environ',{'OPENAI_API_KEY':'fixture-not-a-key'},clear=True):
            reasoner=GuidedReasoner(allow_paid_api=True,enable_search=False)
        e.reasoner=reasoner
        def obsolete(s):
            return {**empty_attentive_guidance(s),'speaker_assignments':[],
                'learning_update':dict(plan=None,review=None),
                'guidance_change':dict(evidence_turn_ids=['c2'],relation='OUTDATED',advantage=None,
                    contribution='The earlier task has ended; its specific instructions no longer apply.')}
        with patch.object(reasoner.provider,'reason',side_effect=obsolete) as provider, \
                patch.object(reasoner,'check_relevance',side_effect=AssertionError('No extra review')):
            candidate=e.prepare(1200)
        self.assertEqual(provider.call_count,1)
        self.assertEqual(candidate['reasoning']['retire_display_id'],did)
        self.assertIsNone(candidate['reasoning']['learning_update'])
        e.push(event('p3','Show me the new problem.',role='PARENT',start=1300))
        result=e.commit(candidate,1500)
        self.assertFalse(result.get('issued'))
        self.assertTrue(result['replacement_decision']['retire'])
        self.assertIsNone(e.state.active_card)
        self.assertEqual(e.state.display_history[0]['retired_at_ms'],1500)
        self.assertEqual(len(e.state.display_history),1)

    def test_outdated_removal_still_needs_valid_new_uncorrected_evidence(self):
        for ids,corrected in [(['invented'],False),(['c1'],False),(['c2'],True)]:
            with self.subTest(ids=ids,corrected=corrected):
                e,did=self.engine();e.push(event('c2','Move on to another problem.',start=1000))
                self.proposal(e,'OUTDATED',message=None,ids=ids)
                candidate=e.prepare(1200)
                if corrected:e.push(event('c2','Actually we are staying with this problem.',start=1000,kind='TRANSCRIPT_CORRECTED'))
                result=e.commit(candidate,1500)
                self.assertFalse(result.get('issued'))
                if corrected:
                    # Correction may itself clear a card; stale retirement
                    # must not turn that into a successful removal judgment.
                    self.assertIsNone(result.get('replacement_decision'))
                else:self.assertEqual(e.state.active_card['display_id'],did)
                self.assertNotIn('retired_at_ms',e.state.display_history[0])


if __name__=='__main__':unittest.main()
