"""Open invitations in the dollar-bounded pilot wait for confirmed topic evidence."""
from copy import deepcopy
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from src.ede.guided_reasoner import GuidedReasoner
from src.iphone_experiment import Rehearsal
from src.session_preparation import open_invitation, substantive_topic_turn
from tests import test_bounded_preparation_and_scope as fixtures
from tests.test_coaching_preparation import event


class DeferredPreparationTests(unittest.TestCase):
    OPEN='Which question should we work through together?'

    def setup_app(self, topic=None, *, capped=True):
        topic = topic or self.OPEN
        with patch.dict('os.environ',{'OPENAI_API_KEY':'offline','EDE_MODEL':'fixture'}):
            reasoner=GuidedReasoner(allow_paid_api=True,enable_search=False,fast_live=True)
        reasoner.provider.session_budget=object() if capped else None
        self.started,self.release=Event(),Event()
        self.requests=[]
        def request(packet,*,task,**options):
            self.requests.append((task,deepcopy(packet)))
            if task=='PRESESSION_PREPARATION':
                self.started.set()
                if not self.release.wait(3):
                    raise AssertionError('Missing test release')
                return fixtures.PreparationTransferTests.output()
            return dict.fromkeys(options['output_schema']['properties'])
        reasoner.provider.request=request
        self.app=Rehearsal(reasoner=reasoner,prepare_sessions=True)
        self.addCleanup(self.app.session_preparer.close)
        def close():
            self.release.set()
            if self.app.coaching_jobs:
                self.app.coaching_jobs.close()
            if self.app.engine:
                self.app.engine.close()
        self.addCleanup(close)
        item=self.app.session_starters.use_topic({'prompt':topic},language='en')
        selection={'id':item['item']['id']}
        status=self.app.warm_preparation(item['brief'])
        self.app.begin(True,'SYNTHETIC_TEXT',starter=selection)
        return status

    def say(self,tid,words,**changes):
        row=event(tid,words,start=len(self.app.engine.state.turns)*1000)
        self.app.engine.push({**row,**changes})
        return self.app.poll_preparation()

    def wait_ready(self):
        self.release.set()
        deadline=monotonic()+2
        while monotonic()<deadline:
            status=self.app.poll_preparation()
            if status['in_use']:
                return
            sleep(.005)
        self.fail(status)

    def test_plain_invitations_only(self):
        self.assertTrue(open_invitation({'opening':self.OPEN}))
        self.assertTrue(open_invitation({'opening':'오늘 어떤 이야기를 해볼까?'}))
        for brief in ({'opening':'How does a glacier move?'}, {'opening':'달'},
                      {'opening':self.OPEN,'title':'How a glacier moves'},
                      {'opening':self.OPEN,'visible_materials':['map']},
                      {'opening':self.OPEN,'origin':'TIMELY_PUBLIC_TOPIC'}):
            self.assertFalse(open_invitation(brief))
        for text in ('I talked to Clara for quite some time, um -','Which question should we discuss?',
                     'My name is Spencer.',"I think we are ready to talk now.",
                     'Yeah.','Sure.','The supplies for our trip are in the—'):
            self.assertFalse(substantive_topic_turn({'text':text}),text)
        for text in ('Why does ice float?', 'We think these two stones came from different mountains.',
                     '달은 왜 매일 다른 모양으로 보여?'):
            self.assertTrue(substantive_topic_turn({'text':text}),text)

    def test_concrete_and_regular_profiles_still_prepare_in_preview(self):
        self.assertNotEqual(self.setup_app('How would a glacier move a boulder?')['status'],'WAITING_FOR_TOPIC')
        self.assertTrue(self.started.wait(1))

    def test_uncapped_plain_opening_still_dispatches_in_preview(self):
        self.assertNotEqual(self.setup_app(capped=False)['status'],'WAITING_FOR_TOPIC')
        self.assertTrue(self.started.wait(1))

    def test_one_attempt_reuses_selected_token_and_correction_removes_applied_pool(self):
        status=self.setup_app()
        self.assertEqual(status['status'],'WAITING_FOR_TOPIC')
        self.say('filler','Mm.')
        self.say('p1','Why does ice float?',transcript_status='PARTIAL',event_type='TRANSCRIPT_PARTIAL')
        self.say('other','Magnetic poles can repel each other.',speaker='OTHER')
        self.say('noise','Why does ice float?',asr_confidence=.2)
        self.assertFalse(self.started.is_set())
        words='I think the ice floats because part of it is full of air.'
        self.say('child',words)
        self.assertTrue(self.started.wait(1))
        self.say('different','I think the bubbles can slip out when it warms up.')
        self.wait_ready()
        self.assertEqual(len(self.requests),1)
        _,packet=self.requests[0]
        self.assertEqual(packet['confirmed_topic_turn'],dict(turn_id='child',speaker='CHILD',text=words,transcript_version=1))
        self.assertEqual(self.app.engine.state.session_brief['session_preparation']['id'],status['id'])
        self.say('child','I said that I dropped it.',event_type='TRANSCRIPT_CORRECTED',transcript_version=2)
        self.assertEqual(self.app.preparation_status()['status'],'DISCARDED')
        self.assertNotIn('prepared_investigations',self.app.engine.state.session_brief)
        self.assertEqual(len(self.requests),1)

    def test_withdraw_while_preparing_cannot_attach_a_late_result(self):
        self.setup_app()
        self.say('parent','How does ice stay on top of the ocean?',speaker='PARENT')
        self.assertTrue(self.started.wait(1))
        token=self.app.active_preparation['token']
        future=self.app.session_preparer._records[token]['future']
        self.app.engine.controls(consent_active=False)
        self.assertEqual(self.app.poll_preparation()['status'],'DISCARDED')
        self.release.set()
        future.result(timeout=1)
        self.assertFalse(self.app.preparation_status()['in_use'])
        self.assertIsNone(self.app.session_preparer.result(token))

    def test_live_coaching_does_not_wait_for_the_deferred_call(self):
        self.setup_app()
        self.say('child','Why does my ruler bend when the bridge is empty?')
        self.assertTrue(self.started.wait(1))
        engine=self.app.engine
        snap=engine.state.snapshot(1500)
        cadence=self.app.coaching_jobs.cadence
        self.assertTrue(cadence.observe(snap['latest_turn'],snap['controls'],1500))
        snap['delivery_policy']=cadence.policy()
        engine.prepare_snapshot(snap)
        self.assertIn('LIVE_CARD',[task for task,_ in self.requests])
        self.assertFalse(self.release.is_set())

    def test_role_reassignment_rejects_old_material(self):
        self.setup_app()
        self.say('answer','I think the wet leaves are making the kite heavier.')
        self.wait_ready()
        self.say('answer','I think the wet leaves are making the kite heavier.',
                 speaker='OTHER',event_type='SPEAKER_REASSIGNED',transcript_version=2)
        self.assertEqual(self.app.preparation_status()['status'],'DISCARDED')
        self.assertNotIn('prepared_investigations',self.app.engine.state.session_brief)
        self.assertEqual(len(self.requests),1)
