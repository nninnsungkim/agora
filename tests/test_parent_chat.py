"""Exercise the parent-requested, non-transcript lane without making provider calls."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
from threading import Event, Lock, Thread
from types import SimpleNamespace
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.ede.reasoner import OpenAIReasoner, ProviderError
from src.iphone_experiment import Rehearsal, create_server
from src.parent_chat import ChatError, ParentChat, ask


class ModelFixture:
    def __init__(self):
        self.packets = []
        self.entered, self.release = Event(), Event()
        self.release.set()
        self.output = dict(answer='Try asking which length the watch actually measured.',
                           evidence_turn_ids=[], knowledge_source_ids=[])

    def request(self, packet, *, task, **kwargs):
        assert task == 'PARENT_CHAT'
        self.packets.append(deepcopy(packet))
        self.entered.set()
        if not self.release.wait(5):
            raise AssertionError('test did not release provider')
        if isinstance(self.output, Exception):
            raise self.output
        return self.output


class ParentChatTests(unittest.TestCase):
    def setUp(self):
        self.model = ModelFixture()
        self.reasoner = SimpleNamespace(mode='TEST_FIXTURE', contract='test', provider=self.model)
        self.app = Rehearsal(reasoner=self.reasoner)
        self.sid = self.app.begin(True, 'SYNTHETIC_TEXT', 'Lunch')['session_id']
        self.engine = self.app.engine
        self.lock = Lock()

    def send(self, question='What could I ask?'):
        return ask(self.app, dict(session_id=self.sid, question=question), self.lock)

    def test_private_chat_uses_parent_topic_then_identifies_the_spoken_pivot(self):
        self.engine.state.session_brief = dict(parent_request='Explore patterns in music', title='Counting claps')
        self.turn('t1', 'Listen to the rhythm.')
        self.send()
        self.assertEqual(self.model.packets[-1]['topic'], 'Explore patterns in music')
        self.turn('t2', 'Different question. How does a guitar string make a note?', start_ms=100, end_ms=300)
        self.engine.confirm_discussion_change('t2', 301)
        self.send()
        self.assertIsNone(self.model.packets[-1]['topic'])
        self.assertEqual(self.model.packets[-1]['current_inquiry_starts_at_turn_id'], 't2')

    def turn(self, tid, text, **updates):
        self.engine.state.append(dict(dict(turn_id=tid, text=text, start_ms=0, end_ms=90, speaker='CHILD', speaker_id='A',
                                           input_kind='SYNTHETIC_TEXT'), **updates))

    def view(self):
        return self.app.view(self.sid, include_parent_chat=True)['parent_chat']

    def test_follows_up_using_only_eligible_turns_and_private_thread(self):
        self.turn('t1', 'I counted the line.')
        self.turn('t2', 'misheard-rabbit', asr_confidence=.19)
        self.turn('t3', 'provisional-goat', event_type='TRANSCRIPT_PARTIAL')
        self.turn('t4', 'Maybe sixteen?', speaker='UNKNOWN')
        self.model.output['evidence_turn_ids'] = ['t1']
        self.assertTrue(self.send('A private question')['enabled'])
        self.turn('t5', 'We could time our class tomorrow.')
        result = self.send('And after that?')
        self.assertEqual(len(result['messages']), 2)
        packet = self.model.packets[-1]
        self.assertEqual({t['turn_id'] for t in packet['transcript']}, {'t1','t4','t5'})
        self.assertEqual(next(t for t in packet['transcript'] if t['turn_id']=='t4')['speaker'], 'UNKNOWN')
        self.assertEqual(packet['chat'][0]['question'], 'A private question')
        self.assertNotIn('parent_chat', self.app.view(self.sid))
        for public in (self.app.view(self.sid, include_turns=True), self.engine.state.snapshot(100),
                       self.app.diagnostics(self.sid)):
            self.assertNotIn('A private question', json.dumps(public))
        self.assertEqual(self.view()['messages'], result['messages'])

    def test_ineligible_citations_rejected_and_failure_does_not_poison_chat(self):
        for prop in ('evidence_turn_ids','knowledge_source_ids'):
            self.model.output[prop] = ['unknown-id']
            with self.assertRaises(ChatError): self.send()
            self.assertEqual(self.view()['messages'], [])
            self.assertFalse(self.view()['pending'])
            self.model.output[prop] = []
        good = self.send()
        self.model.output = ProviderError('CALL_BUDGET_EXHAUSTED')
        with self.assertRaises(ChatError): self.send()
        self.assertEqual(self.view()['messages'], good['messages'])

    def test_correction_deletion_and_transient_withdrawal_invalidate_old_thread(self):
        self.turn('t1', 'Seventeen.')
        self.send()
        self.turn('t1', 'Twenty.', event_type='TRANSCRIPT_CORRECTED')
        self.assertEqual(self.view()['messages'], [])
        self.send()
        del self.engine.state.turns['t1']
        self.assertEqual(self.view()['messages'], [])
        self.send()
        self.engine.controls(paused=True)
        self.engine.controls(paused=False)
        self.assertEqual(self.view()['messages'], [])
        self.engine.controls(safety_event=True)
        with self.assertRaises(ChatError): self.send()

    def test_inflight_reply_rejected_on_correction_but_ordinary_speech_can_continue(self):
        self.turn('t1', 'Seventeen.')
        self.model.release.clear()
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(self.send)
            self.assertTrue(self.model.entered.wait(2))
            with self.lock:
                self.turn('t2', 'That was just the line.')
            self.assertTrue(self.view()['pending'])
            with self.assertRaises(ChatError) as busy: self.send()
            self.assertEqual(busy.exception.code, 'CHAT_BUSY')
            self.model.release.set()
            self.assertEqual(job.result(timeout=2)['status'], 'READY')
            self.model.release.clear()
            self.model.entered.clear()
            job = pool.submit(self.send)
            self.assertTrue(self.model.entered.wait(2))
            self.turn('t1','Ten.',event_type='TRANSCRIPT_CORRECTED')
            self.model.release.set()
            with self.assertRaises(ChatError) as stale: job.result(timeout=2)
            self.assertEqual(stale.exception.code,'CHAT_CONTEXT_CHANGED')
            self.assertFalse(self.view()['pending'])
            self.assertEqual(self.view()['messages'],[])

    def test_permission_and_session_lifetime(self):
        self.app.parent_chat = ParentChat(self.model, needs_family_consent=True)
        with self.assertRaises(ChatError): self.send()
        self.engine.controls(context_consent_active=True)
        self.send()
        self.engine.controls(context_consent_active=False)
        self.assertFalse(self.view()['enabled'])
        self.assertEqual(self.view()['messages'],[])
        self.app.control(self.sid,'end')
        self.assertIsNone(self.app.parent_chat)
        self.sid=self.app.begin(True,'SYNTHETIC_TEXT','Second talk',coaching_enabled=False)['session_id']
        with self.assertRaises(ChatError): self.send()
        self.assertEqual(len(self.model.packets),1)

    def test_knowledge_expiring_while_model_answers_is_withheld(self):
        from tests.test_knowledge_guidance import source_engine
        self.app.engine = self.engine = source_engine()
        self.sid = self.engine.state.session_id
        self.engine.decide(100)
        card = self.engine.state.active_card
        self.engine.acknowledge_render(card['display_id'], 120, client_kind='BROWSER')
        context = self.engine.state.knowledge_context
        context.update(requested_for_turn_ids=['c1'], expires_at_ms=500)
        context['notes'][0]['facts'] = ['A checked source excerpt.']
        self.app.now = lambda: 150
        self.model.output['knowledge_source_ids'] = ['boe_bank_deposits']
        self.model.release.clear()
        with ThreadPoolExecutor(max_workers=1) as pool:
            reply = pool.submit(self.send)
            self.assertTrue(self.model.entered.wait(2))
            try:
                self.assertEqual(self.model.packets[0]['verified_knowledge'][0]['text'], 'A checked source excerpt.')
                self.app.now = lambda: 501
            finally:
                self.model.release.set()
            with self.assertRaises(ChatError) as stale: reply.result(timeout=2)
            self.assertEqual(stale.exception.code, 'CHAT_CONTEXT_CHANGED')
        self.assertEqual(self.app.parent_chat.messages, [])

    def test_parent_can_ask_about_verified_background_before_any_card(self):
        from tests.test_knowledge_guidance import source_engine
        self.app.engine = self.engine = source_engine()
        self.sid = self.engine.state.session_id
        state = self.engine.state
        self.engine.controls(context_consent_active=True)
        state.workspace_lookup_enabled = True
        self.engine.available_lookup_evidence = {'c1': state.turns['c1']['transcript_version']}
        state.knowledge_context.update(requested_for_turn_ids=['c1'], retrieved_at_ms=100, expires_at_ms=500)
        state.knowledge_context['notes'][0]['facts'] = ['A checked source excerpt.']
        self.app.now = lambda: 150
        self.model.output['knowledge_source_ids'] = ['boe_bank_deposits']
        self.assertIsNone(state.active_card)
        self.assertEqual(self.send()['status'], 'READY')
        self.assertEqual(self.model.packets[-1]['verified_knowledge'][0]['text'], 'A checked source excerpt.')
        self.assertFalse(self.model.packets[-1]['talking_points'])
        self.app.now = lambda: 501
        with self.assertRaises(ChatError):
            self.send()

    def test_actual_provider_transport_and_shared_limit_offline(self):
        with patch.dict(os.environ, OPENAI_API_KEY='offline-fixture'):
            provider = OpenAIReasoner(allow_paid_api=True, model='offline-fixture', max_calls=1)
        self.app.parent_chat = ParentChat(provider)
        raw = json.dumps(dict(status='completed', output=[dict(content=[dict(type='output_text',
            text=json.dumps(self.model.output))])])).encode()
        with patch('src.ede.reasoner.urlopen', return_value=BytesIO(raw)) as http:
            self.assertEqual(self.send()['messages'][0]['answer'], self.model.output['answer'])
            body = json.loads(http.call_args.args[0].data)
            self.assertFalse(body['store'])
            self.assertEqual(json.loads(body['input'])['question'],'What could I ask?')
            self.assertTrue(body['text']['format']['strict'])
            with self.assertRaises(ChatError) as exhausted: self.send()
            self.assertEqual(exhausted.exception.code, 'CALL_BUDGET_EXHAUSTED')
            self.assertEqual(http.call_count, 1)
        self.assertEqual(provider.telemetry[0]['task'], 'PARENT_CHAT')
        self.assertNotIn('What could I ask?', json.dumps(provider.telemetry))

    def test_authenticated_http_roundtrip_does_not_hold_recording_lock(self):
        self.model.release.clear()
        with create_server('127.0.0.1',0,'test-key',self.app) as server:
            worker=Thread(target=server.serve_forever,kwargs={'poll_interval':.01},daemon=True)
            worker.start()
            def post(path,payload,key='test-key'):
                req=Request('http://127.0.0.1:'+str(server.server_port)+path,
                            data=json.dumps(payload).encode(),headers={'X-Agora-Key':key})
                with urlopen(req,timeout=2) as response: return json.load(response)
            try:
                payload=dict(session_id=self.sid,question='Should I wait?')
                with self.assertRaises(HTTPError) as denied: post('/session/chat',payload,'other')
                self.assertEqual(denied.exception.code,403)
                denied.exception.close()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    reply=pool.submit(post,'/session/chat',payload)
                    self.assertTrue(self.model.entered.wait(2))
                    try:
                        self.assertTrue(post('/session/view',dict(session_id=self.sid,include_parent_chat=True))['parent_chat']['pending'])
                    finally:
                        self.model.release.set()
                    self.assertEqual(reply.result(timeout=2)['messages'][0]['question'],payload['question'])
            finally:
                self.model.release.set()
                server.shutdown()
                worker.join(3)
