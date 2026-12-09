"""Feedback lifecycle/grounding fixtures; these are not model-quality evidence."""
from copy import deepcopy
import unittest

from src.ede.context import coaching_context
from src.ede.contracts import empty_feedback_guidance, validate_guidance
from src.ede.engine import Engine
from src.ede.state import ConversationState


def plan(snapshot, message=None):
    value = empty_feedback_guidance(snapshot)
    value['learning_update'] = dict(plan=dict(goal='Make a bridge that holds ten pennies.',
        opportunity='Distinguish slipping from bending.',
        intended_child_action='Identify the failure before choosing a change.',
        support='Separate two possible causes.', evidence_turn_ids=['c1']), review=None)
    if message:
        value['guidance'] = dict(message=message, evidence_turn_ids=['c1'], confidence='HIGH')
    return value


def review(snapshot, parent=(), child=(), observation='The response is not yet known.'):
    value = empty_feedback_guidance(snapshot)
    value['learning_update'] = dict(plan=None, review=dict(
        opportunity_id=snapshot['learning_history'][-1]['opportunity_id'],
        parent_use_turn_ids=list(parent), child_response_turn_ids=list(child), observation=observation))
    return value


class Fixture:
    mode = 'SYNTHETIC_FEEDBACK_NOT_AI'
    contract = 'guidance.v1.4'
    def __init__(self, build):
        self.build, self.calls = build, 0
    def reason(self, snapshot):
        self.calls += 1
        return self.build(snapshot)


class FeedbackLoopTests(unittest.TestCase):
    def engine(self, show=True):
        reasoner = Fixture(lambda s:plan(s,'Is it sliding off, or bending in the middle?' if show else None))
        engine = Engine(ConversationState('feedback-test'),reasoner,require_render_ack=True)
        self.addCleanup(engine.close)
        engine.controls(consent_active=True)
        self.turn(engine,'c1','CHILD',"It sagged again. More tape or move the cups?",0)
        return engine

    def turn(self, engine, tid, role, text, start):
        engine.push(dict(turn_id=tid,speaker=role,speaker_id=role.lower(),text=text,
            start_ms=start,end_ms=start+100,asr_confidence=.99))

    def test_plan_render_followup_and_fading_in_same_reasoner(self):
        e=self.engine(); first=e.decide(200)
        self.assertTrue(first['issued'])
        record=e.state.learning_history[0]
        self.assertEqual(record['display_id'],first['display_id'])
        self.assertEqual(record['reviews'],[])
        e.acknowledge_render(first['display_id'],210)
        self.assertEqual(record['reviews'],[])  # Render is not uptake.
        self.turn(e,'p2','PARENT','Is it sliding or bending?',300)
        self.turn(e,'c2','CHILD','Bending. The ends stayed there. I will try a fold.',500)
        e.reasoner.build=lambda s:review(s,['p2'],['c2'],'The child distinguished bending from slipping and proposed a fold.')
        last=e.decide(700)
        self.assertEqual(last['decision'],'WAIT')
        self.assertEqual(len(e.state.display_history),1)
        outcome=record['reviews'][0]
        self.assertEqual(outcome['parent_uptake'],'EVIDENCE_OF_USE')
        self.assertEqual(outcome['child_response'],'OBSERVED')
        self.assertEqual(outcome['causal_effect'],'NOT_ESTABLISHED')
        self.assertEqual(e.reasoner.calls,2)  # No second model for analysis.
        context=coaching_context(e.state.snapshot(700))
        self.assertNotIn('_seen_turn_ids',context['learning_history'][0])
        self.assertEqual(context['learning_history'][0]['reviews'][0]['child_response_turn_ids'],['c2'])

    def test_unknown_is_not_failure_and_wait_is_not_delivery(self):
        e=self.engine(show=False); self.assertEqual(e.decide(200)['decision'],'WAIT')
        self.assertEqual(e.state.snapshot(201)['learning_history'][0]['delivery']['status'],'NOT_ISSUED')
        self.turn(e,'p2','PARENT','I need to answer the door.',300)
        e.reasoner.build=review
        self.assertEqual(e.decide(500)['decision'],'WAIT')
        outcome=e.state.learning_history[0]['reviews'][0]
        self.assertEqual(outcome['child_response'],'UNKNOWN')
        self.assertEqual(outcome['parent_uptake'],'UNKNOWN')
        self.assertIsNone(e.state.active_card)

    def test_parent_uptake_needs_render_and_later_parent_speech(self):
        e=self.engine(); first=e.decide(200)
        self.turn(e,'p2','PARENT','Is it sliding or bending?',300)
        snap=e.state.snapshot(500)
        with self.assertRaisesRegex(ValueError,'LEARNING_USE_WITHOUT_RENDER'):
            validate_guidance(review(snap,['p2']),snap)
        e.acknowledge_render(first['display_id'],500)
        snap=e.state.snapshot(501)
        with self.assertRaisesRegex(ValueError,'LEARNING_USE_PRECEDES_RENDER'):
            validate_guidance(review(snap,['p2']),snap)

    def test_reviews_cannot_use_prior_evidence_wrong_roles_or_ambiguous_speech(self):
        e=self.engine(show=False); e.decide(200)
        self.turn(e,'p2','PARENT','She said it held.',300)
        self.turn(e,'x2','OTHER','It works.',500)
        snap=e.state.snapshot(700)
        for ids, code in [(['c1'],'LEARNING_RESPONSE_PRECEDES_PLAN'),
                          (['p2'],'INVALID_LEARNING_EVIDENCE'),
                          (['x2'],'INVALID_LEARNING_EVIDENCE'),
                          (['missing'],'INVALID_LEARNING_EVIDENCE')]:
            with self.subTest(ids=ids),self.assertRaisesRegex(ValueError,code):
                validate_guidance(review(snap,child=ids),snap)

    def test_feedback_requires_plan_and_valid_evidence(self):
        e=self.engine(); snap=e.state.snapshot(200)
        value=plan(snap,'Is it sliding?'); value['learning_update']=None
        with self.assertRaisesRegex(ValueError,'GUIDANCE_REQUIRES_LEARNING_PLAN'):
            validate_guidance(value,snap)
        value=plan(snap); value['learning_update']['plan']['evidence_turn_ids']=['missing']
        with self.assertRaisesRegex(ValueError,'INVALID_LEARNING_EVIDENCE'):
            validate_guidance(value,snap)

    def test_late_arriving_old_speech_is_not_a_response_to_the_plan(self):
        e=self.engine(show=False); e.decide(200)
        self.turn(e,'late','CHILD','I could fold the edge.',20)
        snap=e.state.snapshot(400)
        with self.assertRaisesRegex(ValueError,'LEARNING_RESPONSE_PRECEDES_PLAN'):
            validate_guidance(review(snap,child=['late']),snap)

    def test_same_state_candidate_cannot_commit_after_learning_revision(self):
        e=self.engine(show=False)
        candidate=e.prepare(200); duplicate=deepcopy(candidate)
        self.assertEqual(e.commit(candidate,201)['decision'],'WAIT')
        self.assertEqual(e.commit(duplicate,202)['reason_codes'],['LEARNING_STATE_CHANGED'])
        self.assertEqual(len(e.state.learning_history),1)

    def test_correction_and_speaker_reassignment_invalidate_observations_and_pending_help(self):
        for event_type in ('TRANSCRIPT_CORRECTED','SPEAKER_REASSIGNED'):
            with self.subTest(event_type=event_type):
                e=self.engine(); e.decide(200); candidate=e.prepare(210)
                old=deepcopy(e.state.turns['c1'])
                e.push(dict(turn_id='c1',event_type=event_type,speaker='PARENT',
                    text='Actually the ends slipped.',start_ms=0,end_ms=100))
                self.assertEqual(e.state.snapshot(220)['learning_history'],[])
                self.assertTrue(e.state.learning_history[0]['invalidated'])
                self.assertIsNone(e.state.active_card)
                self.assertEqual(e.commit(candidate,220)['decision'],'SUPPRESS')
                self.assertNotEqual(e.state.turns['c1']['transcript_version'],old['transcript_version'])

    def test_consent_withdrawal_clears_followup_and_historical_change_invalidates(self):
        e=self.engine(show=False); e.controls(context_consent_active=True); e.decide(200)
        e.state.learning_history[0]['_context_dependent']=True
        e.set_family_context(dict(version='new',records=[],source_manifest=[],evidence=[]))
        self.assertEqual(e.state.snapshot(201)['learning_history'],[])
        e.decide(210)
        e.controls(context_consent_active=False)
        self.assertEqual(e.state.learning_history,[])
        e.decide(220)
        e.controls(consent_active=False)
        self.assertEqual(e.state.learning_history,[])

    def test_retrieval_selection_change_keeps_current_conversation_plan(self):
        e=self.engine(show=False); e.controls(context_consent_active=True); e.decide(200)
        before=e.state.learning_history[0]['opportunity_id']
        e.set_family_context(dict(version='another-selection',records=[],source_manifest=[],evidence=[]))
        self.assertEqual(e.state.snapshot(210)['learning_history'][0]['opportunity_id'],before)
        self.turn(e,'c2','CHILD','The ends stayed there. I will try folding.',300)
        e.reasoner.build=lambda s:review(s,child=['c2'],observation='The child proposed a different approach.')
        self.assertEqual(e.decide(500)['decision'],'WAIT')
        self.assertEqual(e.state.learning_history[0]['reviews'][0]['child_response'],'OBSERVED')

    def test_deferred_floor_and_partial_speech_never_commit_feedback(self):
        e=self.engine(); e.controls(child_is_speaking=True)
        self.assertEqual(e.decide(200)['reason_codes'],['CHILD_HAS_FLOOR'])
        self.assertEqual(e.state.learning_history,[])
        e.controls(child_is_speaking=False)
        e.push(dict(turn_id='c2',speaker='CHILD',text='Wait, I',start_ms=200,end_ms=300,
            event_type='TRANSCRIPT_PARTIAL',asr_confidence=.99))
        before=e.reasoner.calls
        self.assertEqual(e.decide(300)['reason_codes'],['SEGMENT_NOT_FINAL'])
        self.assertEqual(e.reasoner.calls,before)
        self.assertEqual(e.state.learning_history,[])

    def test_rate_cap_still_blocks_new_plan_and_participation_never_learns(self):
        e=self.engine()
        e.state.display_history=[dict(display_id=f'd{i}',automatic=True,issued_at_ms=100,
            displayed_at_ms=100,rendered_at_ms=100,delivery_status='RENDER_CONFIRMED',invalidated=False)
            for i in range(10)]
        self.assertEqual(e.decide(200)['reason_codes'],['RATE_LIMIT_10_SETS_60S'])
        self.assertEqual(e.state.learning_history,[])
        e.controls(child_wants_stop=True)
        self.assertEqual(e.decide(210)['decision'],'WAIT')
        self.assertEqual(e.state.learning_history,[])


if __name__=='__main__': unittest.main()
