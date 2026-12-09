"""Display admission and interaction evidence; authored fixtures, not AI quality."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from io import BytesIO
from concurrent.futures import Future

from src.ede.attention import facilitation_exchanges
from src.ede.contracts import empty_attentive_guidance,validate_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from src.coaching_jobs import CoachingJobs


def output(s,working=(),reflection=False,grounded=True):
    value=empty_attentive_guidance(s)
    ids=['c1','p1','c2'] if reflection and grounded else ['c2']
    value['guidance']=dict(message='Your exception gave them a way to separate a rule from its purpose.' if reflection
        else 'Try comparing two rules before choosing one.',evidence_turn_ids=ids,confidence='HIGH')
    value['learning_update']=dict(plan=dict(opportunity='Compare how the rule works in two situations.',
        intended_child_action=None if reflection else 'Choose a comparison.',evidence_turn_ids=ids),review=None)
    value['attention']['child_working_turn_ids']=list(working)
    if reflection and grounded:
        value['attention']['reflection_exchange_id']=facilitation_exchanges(s)[-1]['exchange_id']
    return value


class Fixture:
    contract='guidance.v1.5'
    mode='AUTHORED_NOT_AI'
    def __init__(self,build):self.build=build
    def reason(self,s):return self.build(s)


class AttentionTests(unittest.TestCase):
    def engine(self,build=output):
        e=Engine(ConversationState('admission'),Fixture(build))
        self.addCleanup(e.close)
        e.controls(consent_active=True)
        self.turn(e,'c1','CHILD','The person who scores most should always win.',0)
        self.turn(e,'p1','PARENT','What if the game rewards helping someone else?',200)
        self.turn(e,'c2','CHILD','I can try one round each way and see what happens.',400)
        return e

    def turn(self,e,tid,role,text,start):
        e.push(dict(turn_id=tid,speaker=role,speaker_id=role.lower(),text=text,
            start_ms=start,end_ms=start+100,asr_confidence=.99))

    def test_independent_next_step_holds_automatic_card_but_retains_observation(self):
        e=self.engine(lambda s:output(s,working=['c2']))
        r=e.decide(600)
        self.assertEqual(r['reason_codes'],['CHILD_PURSUING_NEXT_STEP'])
        self.assertTrue(r['admission_held'])
        self.assertEqual(r['decision'],'WAIT')
        self.assertIsNone(e.state.active_card)
        self.assertIsNotNone(r['reasoning']['guidance'])  # Audit raw rejected proposal.
        self.assertEqual(e.state.learning_history[0]['display_id'],None)

    def test_new_stalled_turn_requires_fresh_judgment_not_a_delayed_old_card(self):
        e=self.engine(lambda s:output(s,working=['c2']))
        old=e.prepare(600);e.commit(old,600)
        self.turn(e,'c3','CHILD','Both rounds were the same. I cannot tell what to change.',700)
        self.assertEqual(e.commit(old,850)['decision'],'SUPPRESS')
        def fresh(s):
            r=output(s);r['guidance']['evidence_turn_ids']=['c3']
            r['learning_update']['plan']['evidence_turn_ids']=['c3']
            return r
        e.reasoner.build=fresh
        self.assertTrue(e.decide(900)['issued'])

    def test_organic_parent_feedback_needs_before_move_and_response_not_prior_ai(self):
        e=self.engine(lambda s:output(s,reflection=True))
        r=e.decide(600)
        self.assertTrue(r['issued'])
        self.assertEqual(len(e.state.display_history),1)
        self.assertEqual(e.state.learning_history[0]['reviews'],[])
        self.assertEqual(r['reasoning']['guidance']['evidence_turn_ids'],['c1','p1','c2'])

    def test_child_recap_alone_cannot_pass_as_parent_reflection(self):
        e=self.engine(lambda s:output(s,reflection=True,grounded=False))
        r=e.decide(600)
        self.assertEqual(r['reason_codes'],['REFLECTION_NEEDS_INTERACTION_EVIDENCE'])
        self.assertFalse(r['displayed'])

    def test_valid_reflection_is_still_held_while_child_is_working(self):
        e=self.engine(lambda s:output(s,working=['c2'],reflection=True))
        self.assertEqual(e.decide(600)['reason_codes'],['CHILD_PURSUING_NEXT_STEP'])

    def test_child_led_change_can_be_recognized_without_claiming_parent_credit(self):
        e=self.engine()
        def child_change(s):
            r=output(s,reflection=True,grounded=False)
            r['guidance'].update(message='They changed the purpose of winning, opening another way to design the game.',
                evidence_turn_ids=['c1','c2'])
            r['learning_update']['plan']['evidence_turn_ids']=['c1','c2']
            return r
        e.reasoner.build=child_change
        self.assertTrue(e.decide(600)['issued'])

    def test_question_pending_waits_without_a_timer_and_manual_help_remains_available(self):
        e=self.engine()
        self.turn(e,'p2','PARENT','What would you test next?',600)
        self.assertEqual(e.decide(800)['reason_codes'],['PARENT_QUESTION_PENDING'])
        self.assertEqual(e.decide(801,manual_request=True)['decision'],'MANUAL_RESPONSE')

    def test_unknown_old_or_wrong_role_attention_is_rejected(self):
        e=self.engine();s=e.state.snapshot(600)
        for ids in (['missing'],['p1'],['c1']):
            with self.subTest(ids=ids),self.assertRaises(ValueError):
                validate_guidance(output(s,working=ids),s)

    def test_overlap_and_uncertainty_do_not_manufacture_a_parent_effect(self):
        e=self.engine();s=e.state.snapshot(600)
        self.assertEqual(len(facilitation_exchanges(s)),1)
        s['session_evidence'][1]['start_ms']=50
        self.assertEqual(facilitation_exchanges(s),[])

    def test_sibling_and_multiple_parent_speech_do_not_form_one_persons_change(self):
        e=self.engine();s=e.state.snapshot(600)
        s['session_evidence'][-1]['speaker_id']='another-child'
        self.assertEqual(facilitation_exchanges(s),[])
        s=e.state.snapshot(600)
        extra=deepcopy(s['session_evidence'][1]);extra.update(turn_id='p2',speaker_id='another-parent',start_ms=310,end_ms=350)
        s['session_evidence'].insert(2,extra)
        self.assertEqual(facilitation_exchanges(s),[])

    def test_adding_a_question_does_not_bypass_declared_reflection_evidence(self):
        e=self.engine();s=e.state.snapshot(600)
        r=output(s,reflection=True)
        r['learning_update']['plan']['intended_child_action']='Try another example.'
        r['guidance']['evidence_turn_ids']=['c2']
        e.reasoner.build=lambda _:r
        self.assertEqual(e.decide(600)['reason_codes'],['REFLECTION_NEEDS_INTERACTION_EVIDENCE'])
        s=e.state.snapshot(600);s['session_evidence'][1]['speaker']='OTHER'
        self.assertEqual(facilitation_exchanges(s),[])

    def test_correction_invalidates_exchange_identity_and_pending_card(self):
        e=self.engine(lambda s:output(s,reflection=True));s=e.state.snapshot(600)
        value=output(s,reflection=True);pending=e.prepare(600)
        e.push(dict(turn_id='p1',event_type='TRANSCRIPT_CORRECTED',speaker='PARENT',
            text='I will decide who wins.',start_ms=200,end_ms=300))
        changed=e.state.snapshot(650);value['state_version']=changed['state_version']
        with self.assertRaisesRegex(ValueError,'INVALID_REFLECTION_EXCHANGE'):validate_guidance(value,changed)
        self.assertEqual(e.commit(pending,650)['decision'],'SUPPRESS')

    def test_governor_still_overrides_admission_for_pause_floor_and_cap(self):
        e=self.engine(lambda s:output(s,working=['c2']))
        e.controls(paused=True)
        self.assertEqual(e.decide(600)['reason_codes'],['PAUSED'])
        e.controls(paused=False,child_is_speaking=True)
        self.assertEqual(e.decide(600)['reason_codes'],['CHILD_HAS_FLOOR'])
        e.controls(child_is_speaking=False)
        e.reasoner.build=output
        e.state.display_history=[dict(display_id=f'd{i}',automatic=True,issued_at_ms=100,
            displayed_at_ms=100,rendered_at_ms=100,delivery_status='RENDER_CONFIRMED',invalidated=False)
            for i in range(10)]
        self.assertEqual(e.decide(600)['reason_codes'],['RATE_LIMIT_10_SETS_60S'])

    def test_new_wire_schema_and_compact_serialization_use_one_request(self):
        e=self.engine();snap=e.state.snapshot(600);sent=[]
        def network(req,**kwargs):
            body=json.loads(req.data);sent.append(body)
            context=json.loads(body['input'])
            self.assertEqual(context['session_evidence'][0]['text'],snap['session_evidence'][0]['text'])
            self.assertEqual(len(context['facilitation_exchanges']),1)
            value=empty_attentive_guidance(context);value['speaker_assignments']=[]
            return BytesIO(json.dumps(dict(status='completed',output=[dict(content=[
                dict(type='output_text',text=json.dumps(value))])])).encode())
        with patch.dict('os.environ',{'OPENAI_API_KEY':'fixture-only'}),patch('src.ede.reasoner.urlopen',side_effect=network):
            r=GuidedReasoner(allow_paid_api=True,enable_search=False)
            value=r.reason(snap)
        validate_guidance(value,snap)
        self.assertEqual(len(sent),1)
        self.assertFalse(sent[0]['store'])
        self.assertTrue(r.provider.telemetry[0]['compact_input'])

    def test_queue_refreshes_followup_without_waiting_for_another_transcript(self):
        e=self.engine(lambda s:output(s,working=['c2']))
        old=e.state.snapshot(600)
        e.decide(600)  # Updates learning without changing transcript version.
        with patch.object(e.reasoner,'reason',wraps=e.reasoner.reason) as provider:
            self.assertEqual(e.prepare_snapshot(old)['error'],'LEARNING_STATE_CHANGED_BEFORE_DISPATCH')
            provider.assert_not_called()
        jobs=CoachingJobs(e);jobs.pool.shutdown(wait=True)
        class Pool:
            def submit(self,fn,snapshot):self.snapshot=snapshot;return Future()
            def shutdown(self,**kwargs):pass
        jobs.pool=Pool();jobs.pending=old
        try:
            jobs.pump(700)
            self.assertEqual(jobs.pool.snapshot['learning_revision'],e.state.learning_revision)
            self.assertEqual(jobs.pool.snapshot['learning_history'][0]['display_id'],None)
        finally:jobs.close()


if __name__=='__main__':unittest.main()
