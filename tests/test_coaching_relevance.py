"""Authored decisions test the relevance lifecycle, not model judgment quality."""
from copy import deepcopy
import io
import json
from threading import Event
import unittest
from unittest.mock import patch

from src.coaching_jobs import CoachingJobs
from src.ede.engine import Engine
from src.ede.state import ConversationState
from src.ede.reasoner import ProviderError, OpenAIReasoner
from tests.test_coaching_preparation import Reasoner, event, proposal


class Checker(Reasoner):
    def __init__(self):
        super().__init__();self.checks=[];self.verdict='KEEP';self.checker=None

    def check_relevance(self,snapshot,record):
        self.checks.append((deepcopy(snapshot),deepcopy(record)))
        if self.checker:return self.checker(snapshot,record)
        return dict(state_version=snapshot['state_version'],verdict=self.verdict,
            evidence_turn_ids=[snapshot['latest_turn']['turn_id']],reason='Authored applicability assessment.')


def ready():
    e=Engine(ConversationState('relevance-test'),Checker(),require_render_ack=True)
    e.controls(consent_active=True,context_consent_active=True)
    e.push(event('c1','Both cars went on different ramps.'))
    original=e.prepare(200)
    e.push(event('c2','The pencil is over there.',start=300))
    assert e.commit(original,500)['analysis_saved_as']
    return e,original


class RelevanceTests(unittest.TestCase):
    def test_keep_reuses_exact_insight_with_current_check_not_full_generation(self):
        e,original=ready();candidate=e.prepare(600);result=e.commit(candidate,700)
        self.assertEqual(len(e.reasoner.snapshots),1)
        self.assertEqual(len(e.reasoner.checks),1)
        self.assertEqual(candidate['reasoning']['guidance'],original['reasoning']['guidance'])
        self.assertTrue(result['issued']);self.assertFalse(result['displayed'])
        trace=result['relevance_check']
        self.assertEqual(trace['original_state_version'],original['snapshot_version'])
        self.assertEqual(trace['checked_state_version'],e.state.version)
        self.assertNotEqual(trace['original_state_version'],trace['checked_state_version'])
        self.assertEqual(original['reasoning']['state_version'],original['snapshot_version'])
        self.assertTrue(e.acknowledge_render(result['display_id'],750)['acknowledged'])

    def test_wait_preserves_and_drop_retires_without_regenerating(self):
        e,_=ready();e.reasoner.verdict='WAIT'
        self.assertEqual(e.decide(600)['reason_codes'],['RELEVANCE_WAIT'])
        self.assertEqual(len(e.preparation.records),1)
        e.push(event('c3','I worked it out myself.',start=700));e.reasoner.verdict='DROP'
        self.assertEqual(e.decide(900)['reason_codes'],['RELEVANCE_DROP'])
        self.assertEqual(e.preparation.records,[])
        self.assertEqual(len(e.reasoner.snapshots),1)
        self.assertEqual(e.state.display_history,[])

    def test_overtaken_drop_retires_obsolete_draft_without_authorizing_display(self):
        e,_=ready();e.reasoner.verdict='DROP'
        candidate=e.prepare(600)
        e.push(event('c3','The pencil broke.',start=700))
        result=e.commit(candidate,900)
        self.assertEqual(result['reason_codes'],['STALE_STATE_INVALIDATED'])
        self.assertTrue(result['retired_obsolete_insight'])
        self.assertEqual(e.preparation.records,[])
        self.assertFalse(result.get('issued',False))
        e.prepare(1000)
        self.assertEqual(len(e.reasoner.snapshots),2)
        self.assertEqual(len(e.reasoner.checks),1)

    def test_overtaken_keep_needs_current_check_and_keeps_original_insight(self):
        e,original=ready();candidate=e.prepare(600)
        e.push(event('c3','Here is the other pencil.',start=700))
        self.assertFalse(e.commit(candidate,900).get('issued',False))
        kept=e.decide(1100)
        self.assertTrue(kept['issued'])
        self.assertEqual(kept['guidance'],original['reasoning']['guidance'])
        self.assertEqual(len(e.reasoner.snapshots),1)
        self.assertEqual(len(e.reasoner.checks),2)

    def test_overtaken_drop_cannot_reuse_corrected_check_evidence(self):
        e,_=ready();e.reasoner.verdict='DROP';candidate=e.prepare(600)
        e.push(event('c2','A corrected observation.',start=300,kind='TRANSCRIPT_CORRECTED'))
        result=e.commit(candidate,900)
        self.assertNotIn('retired_obsolete_insight',result)
        self.assertFalse(result.get('issued',False))

    def test_new_words_during_check_preserve_insight_but_never_display_unchecked(self):
        e,_=ready();entered,release=Event(),Event()
        def slow(s,r):
            entered.set();self.assertTrue(release.wait(2))
            return dict(state_version=s['state_version'],verdict='KEEP',
                evidence_turn_ids=[s['latest_turn']['turn_id']],reason='Fixture.')
        e.reasoner.checker=slow;jobs=CoachingJobs(e)
        try:
            jobs.submit(600);self.assertTrue(entered.wait(1))
            for words in ('Wait','Wait I can','Wait I can use one car'):
                e.push(event('c3',words,start=700,kind='TRANSCRIPT_PARTIAL'))
            e.controls(child_is_speaking=True);release.set();jobs.future.result(timeout=2);jobs.pump(1000)
            self.assertEqual(e.state.decisions[-1]['reason_codes'],['STALE_STATE_INVALIDATED'])
            self.assertEqual(e.state.display_history,[]);self.assertEqual(len(e.preparation.records),1)
            e.push(event('c3','Wait I can use one car.',start=700));e.controls(child_is_speaking=False)
            e.reasoner.checker=None;e.reasoner.verdict='DROP'
            from src.ede.contracts import empty_attentive_guidance
            e.reasoner.build=empty_attentive_guidance
            jobs.submit(1100);jobs.future.result(timeout=2);jobs.pump(1200)
            self.assertEqual(e.state.decisions[-1]['reason_codes'],['RELEVANCE_DROP'])
            jobs.future.result(timeout=2);jobs.pump(1300)
            self.assertEqual(len(e.reasoner.snapshots),2);self.assertEqual(len(e.reasoner.checks),2)
            self.assertEqual(e.state.decisions[-1]['reason_codes'],['NO_ADDED_GUIDANCE_VALUE'])
            self.assertIsNone(jobs.future)
        finally:release.set();jobs.close()

    def test_correction_role_change_withdrawal_and_close_reject_late_keep(self):
        for change in ('TRANSCRIPT_CORRECTED','SPEAKER_REASSIGNED','TRANSCRIPT_RETRACTED','withdraw','close'):
            with self.subTest(change=change):
                e,_=ready();c=e.prepare(600)
                if change=='withdraw':
                    e.controls(consent_active=False);e.controls(consent_active=True)
                elif change=='close':e.close()
                else:e.push(event('c1','Changed source.',kind=change,role='PARENT'))
                result=e.commit(c,700)
                self.assertFalse(result.get('issued',False));self.assertEqual(e.preparation.records,[])

    def test_governor_still_owns_floor_and_rate_cap(self):
        e,_=ready();e.controls(child_is_speaking=True)
        result=e.decide(600)
        self.assertEqual(result['reason_codes'],['CHILD_HAS_FLOOR'])
        self.assertEqual(len(e.preparation.records),1)
        e.controls(child_is_speaking=False)
        e.state.display_history=[dict(issued_at_ms=550,displayed_at_ms=550,automatic=True,
            invalidated=False,display_id=f'old{i}',delivery_status='RENDER_CONFIRMED') for i in range(10)]
        self.assertEqual(e.decide(800)['reason_codes'],['RATE_LIMIT_10_SETS_60S'])

    def test_bad_check_is_observable_and_never_regenerates_silently(self):
        for bad in ('foreign_id','old_version','missed_latest','provider_error'):
            with self.subTest(bad=bad):
                e,_=ready()
                def invalid(s,r):
                    if bad=='provider_error':raise ProviderError('PROVIDER_CONNECTION_ERROR')
                    return dict(state_version=0 if bad=='old_version' else s['state_version'],
                        verdict='KEEP',evidence_turn_ids=['foreign' if bad=='foreign_id' else 'c1'],reason='Fixture')
                e.reasoner.checker=invalid;result=e.decide(600)
                self.assertTrue(result['error']);self.assertFalse(result.get('issued',False))
                self.assertEqual(len(e.reasoner.snapshots),1);self.assertEqual(len(e.preparation.records),1)

    def test_source_expiry_and_context_changes_block_reuse(self):
        e,_=ready();c=e.prepare(600);e.set_family_context(dict(version='changed',records=[],source_manifest=[],evidence=[]))
        self.assertFalse(e.commit(c,700).get('issued',False))
        e,_=ready();c=e.prepare(120100)
        self.assertFalse(e.commit(c,120300).get('issued',False))

    def test_manual_help_and_disabled_switch_use_normal_reasoner(self):
        e,_=ready();e.prepare(600,manual_request=True)
        self.assertEqual(len(e.reasoner.snapshots),2);self.assertEqual(e.reasoner.checks,[])
        with patch.dict('os.environ',{'EDE_RELEVANCE_CHECK':'0','EDE_PREPARED_ANALYSIS':'0'}):
            e=Engine(ConversationState('off'),Checker())
            self.assertFalse(e.relevance_enabled);self.assertFalse(e.preparation.enabled)

    def test_repeated_new_speech_does_not_force_full_regeneration(self):
        e,_=ready();e.reasoner.verdict='WAIT'
        for index in range(5):
            e.push(event('more'+str(index),'I am still thinking.',start=600+index*200))
            self.assertEqual(e.decide(750+index*200)['reason_codes'],['RELEVANCE_WAIT'])
        self.assertEqual(len(e.reasoner.snapshots),1)
        self.assertEqual(len(e.reasoner.checks),5)
        self.assertEqual(e.preparation.records[0]['created_at_ms'],200)

    def test_new_ambiguous_speaker_uses_existing_role_resolution_path(self):
        e,_=ready();e.push(event('visitor','Let me try.',start=600,role='OTHER'))
        result=e.decide(800)
        self.assertEqual(len(e.reasoner.snapshots),2)
        self.assertEqual(e.reasoner.checks,[])
        self.assertFalse(result.get('issued',False))

    def test_provider_checks_share_call_budget_without_mutating_generation_settings(self):
        with patch.dict('os.environ',{'OPENAI_API_KEY':'synthetic-not-a-key'}):
            provider=OpenAIReasoner(allow_paid_api=True,max_calls=1,model='test',max_output_tokens=2000)
        value=dict(status='completed',output=[dict(content=[dict(type='output_text',text='{}')])])
        with patch('src.ede.reasoner.urlopen',return_value=io.BytesIO(json.dumps(value).encode())) as request:
            provider.request({'state_version':3},prompt='Check only.',output_schema={'type':'object'},
                             max_output_tokens=256,task='RELEVANCE_CHECK')
            body=json.loads(request.call_args[0][0].data)
            self.assertFalse(body['store']);self.assertEqual(body['max_output_tokens'],256)
        self.assertEqual(provider.max_output_tokens,2000)
        self.assertEqual(provider.telemetry[0]['task'],'RELEVANCE_CHECK')
        with self.assertRaisesRegex(ProviderError,'CALL_BUDGET_EXHAUSTED'):provider.reason({'state_version':4})


if __name__=='__main__':unittest.main()
