"""Local HTTP plus real application adapters, with mocked model responses only."""
from io import BytesIO
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import sleep
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if importlib.util.find_spec('sqlalchemy') is None: raise unittest.SkipTest('Optional application dependencies absent.')
from src.family.repository import Repository
from src.family.service import FamilyService
from src.family.compiler import LLMCompiler
from src.family.assistant import HistoryAssistant
from src.family.vault import LocalVault
from src.ede.contracts import empty_context_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.iphone_experiment import create_server
from src.xai_live import XAILiveSpeech
from tests.test_family_context import AuthoredCompiler, authored_event
from tests.test_xai_live import Socket


class Response(BytesIO):
    headers={'Content-Type':'application/json'}
    def __enter__(self): return self
    def __exit__(self,*args): self.close()


class FamilyHTTPTests(unittest.TestCase):
    def setUp(self):
        self.repo=Repository('sqlite:///:memory:',initialize=True)
        self.service=FamilyService(self.repo,'http-family',compiler=AuthoredCompiler())
        self.server=create_server('127.0.0.1',0,'family-http-test',self.service.rehearsal)
        self.thread=Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01},daemon=True);self.thread.start()
        self.base='http://127.0.0.1:'+str(self.server.server_port)
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join(timeout=2);self.service.close();self.repo.close()
    def post(self,path,value,key='family-http-test'):
        req=Request(self.base+path,data=json.dumps(value).encode(),headers={'Content-Type':'application/json','X-Agora-Key':key})
        with urlopen(req,timeout=3) as r:return json.load(r)
    def test_storage_requires_consent_and_token_is_bound_to_server_family(self):
        self.assertFalse(self.post('/family/library',{})['consent'])
        with self.assertRaises(HTTPError) as error:self.post('/family/library',{},'wrong')
        self.assertEqual(error.exception.code,403);error.exception.close()
        with self.assertRaises(HTTPError) as rejected:self.post('/family/note',dict(text='Not consented.'))
        rejected.exception.close()
        self.post('/family/setup',dict(context_consent_active=True,parent_name='Alex',child_name='Sam',family_id='ignored-attacker-family'))
        self.post('/family/note',dict(text='A garden question.',family_id='ignored-attacker-family'))
        self.assertEqual(self.post('/family/library',{})['sources'][0]['family_id'],'http-family')
    def test_text_record_search_export_and_erasure_are_connected(self):
        self.post('/family/setup',dict(context_consent_active=True,parent_name='Alex',child_name='Sam'))
        sid=self.post('/start',dict(adult_script_consent=True,input_kind='SYNTHETIC_TEXT',topic='Fairness'))['session_id']
        self.post('/events',authored_event(sid));self.post('/control',dict(session_id=sid,action='end'))
        self.service.worker.run_once()
        data=self.post('/family/library',{});self.assertTrue(data['links'])
        self.assertTrue(self.post('/family/search',dict(question='fairness'))['sources'])
        self.assertTrue(self.post('/family/export',{})['zip_base64'])
        source=data['sources'][0];self.post('/family/delete',dict(record_id=source['id'],revision=source['revision']))
        self.assertFalse(self.post('/family/search',dict(question='fairness'))['sources'])
    def test_voice_is_gated_and_never_falls_back_to_vosk(self):
        self.post('/family/setup',dict(context_consent_active=True,parent_name='Alex',child_name='Sam'))
        readiness=self.post('/family/audio-readiness',{})
        self.assertFalse(readiness['enabled'])
        self.assertEqual(readiness['code'],'CLOUD_AUDIO_PAUSED')
        with self.assertRaises(HTTPError) as rejected:self.post('/start',dict(adult_script_consent=True,input_kind='ADULT_AUDIO',topic='Fairness'))
        self.assertEqual(rejected.exception.code,503)
        self.assertEqual(json.load(rejected.exception)['error'],readiness['message'])
        rejected.exception.close()
        self.assertEqual(self.service.rehearsal.transcribe.mode,'STT_NOT_CONFIGURED')

    def test_stt_retention_rejection_is_visible_to_client_and_diagnostics(self):
        socket=Socket('false')
        self.service.rehearsal.transcribe=XAILiveSpeech(allow_paid_api=True,key='fixture',retention_verified=True,
            audio_enabled=True,connector=lambda *args,**options:socket)
        self.post('/family/setup',dict(context_consent_active=True,parent_name='Alex',child_name='Sam'))
        sid=self.post('/start',dict(adult_script_consent=True,input_kind='ADULT_AUDIO',child_assent=True,topic='Fairness'))['session_id']
        with self.assertRaises(HTTPError) as rejected:
            self.post('/stream/start',dict(session_id=sid,stream_id='test-stream',speaker='AUTO'))
        with rejected.exception as error:
            self.assertEqual(error.code,503)
            body=json.load(error)
            self.assertEqual(body['code'],'XAI_STT_RETENTION_UNVERIFIED')
            self.assertIn('No microphone audio was sent',body['error'])
        diagnostic=self.post('/diagnostics',dict(session_id=sid))
        self.assertEqual(diagnostic['audio_operations'][-1]['error_code'],body['code'])
        self.assertEqual(diagnostic['audio_operations'][-1]['received_bytes'],0)
        self.assertIsNone(diagnostic['live_stream'])
        self.assertTrue(socket.closed)
        self.assertEqual(socket.sent,[])

    @patch.dict(os.environ,{'OPENAI_API_KEY':'fixture-not-a-real-key'})
    def test_missing_xai_confidence_explains_why_coaching_is_waiting(self):
        app=self.service.rehearsal
        app.transcribe=XAILiveSpeech(allow_paid_api=True,key='fixture',retention_verified=True,audio_enabled=True)
        app.reasoner=GuidedReasoner(allow_paid_api=True,context_enabled=True,enable_search=False,feedback_enabled=False)
        self.post('/family/setup',dict(context_consent_active=True,parent_name='Alex',child_name='Sam'))
        sid=self.post('/start',dict(adult_script_consent=True,input_kind='ADULT_AUDIO',child_assent=True,topic='Fairness'))['session_id']
        event=dict(authored_event(sid),input_kind='ADULT_AUDIO',source='XAI_STT_LIVE_SERVICE',asr_confidence=None)
        with patch('src.ede.reasoner.urlopen') as upstream:
            result=self.post('/events',event)
            view=self.post('/session/view',dict(session_id=sid))
            upstream.assert_not_called()
        self.assertFalse(result['turn']['reliable'])
        self.assertEqual(view['status']['reason_codes'],['UNCERTAIN_TRANSCRIPT_OR_SPEAKER'])
        self.assertEqual(view['status']['decision'],'DEFER')
        self.assertFalse(view['status']['pending'])
        self.assertIsNone(view['presentation']['card'])
        self.assertEqual(result['diagnostics']['last_decision']['reason_codes'],view['status']['reason_codes'])
        self.assertEqual(result['diagnostics']['speech_providers']['readiness']['native_confidence'],'NOT_PROVIDED')

    @patch.dict(os.environ,{'OPENAI_API_KEY':'fixture-not-a-real-key','EDE_MODEL':'gpt-6.1-terra','EDE_STREAM':'0'})
    def test_streaming_word_timeline_waits_for_reviewed_speech(self):
        fixture=Path(__file__).resolve().parents[1]/'evaluations/family_context/five_day_bridge.json'
        day=json.loads(fixture.read_text(encoding='utf-8'))['days'][-1]
        line=day['turns'][day['decision_index']][1]
        words=line.split()
        socket=Socket()
        app=self.service.rehearsal
        app.transcribe=XAILiveSpeech(allow_paid_api=True,key='fixture',retention_verified=True,
            audio_enabled=True,connector=lambda *args,**kwargs:socket)
        app.reasoner=GuidedReasoner(allow_paid_api=True,context_enabled=True,enable_search=False,feedback_enabled=False)
        clock=[0];app.now=lambda:clock[0]
        timeline=[];calls=[];sent=Event();release=Event()

        def upstream(request,timeout=None):
            value=json.loads(json.loads(request.data)['input']);calls.append(value);sent.set()
            if not release.wait(3):raise TimeoutError('fixture not released')
            result=empty_context_guidance(value)
            result['speaker_assignments']=[]
            result['guidance']=dict(message='Can we keep the cups there and change one thing?',
                evidence_turn_ids=[value['latest_turn']['turn_id']],confidence='HIGH')
            return Response(json.dumps(dict(status='completed',model='FIXTURE_NOT_AI',output=[dict(content=[
                dict(type='output_text',text=json.dumps(result))])])).encode())

        self.post('/family/setup',dict(context_consent_active=True,parent_name='Casey',child_name='Maya'))
        sid=self.post('/start',dict(adult_script_consent=True,input_kind='ADULT_AUDIO',child_assent=True,
                                   topic='Can our paper bridge hold ten pennies?'))['session_id']
        self.post('/stream/start',dict(session_id=sid,stream_id='word-replay',speaker='CHILD'))
        app.stream_chunk(sid,'word-replay',0,bytearray(32000))
        payload=lambda n:[dict(text=word,start=i*.04,end=(i+1)*.04,speaker=0) for i,word in enumerate(words[:n])]

        def observe(label):
            diag=self.post('/diagnostics',dict(session_id=sid));decision=diag.get('input_status') or diag['last_decision']
            card=diag['presentation']['card']
            timeline.append(dict(ms=clock[0],event=label,transcript=diag['turns'][-1]['text'],
                transcript_status=diag['turns'][-1]['transcript_status'],decision=decision['decision'] if decision else None,
                reason=decision['reason_codes'][0] if decision else None,model_requests=len(calls),
                model_pending=bool(app.coaching_jobs.pending or app.coaching_jobs.future),
                card=card['delivery_status'] if card else None,coaching=card['guidance']['message'] if card else None))
            return diag

        with patch('src.ede.reasoner.urlopen',upstream):
            for i in range(1,len(words)):
                clock[0]=80*i
                locked=i==5
                app.live.messages.put_nowait(dict(type='transcript.partial',is_final=locked,speech_final=False,
                    text=' '.join(words[:i]),words=payload(i) if locked else []))
                diag=observe('chunk final' if locked else 'word increment')
                self.assertEqual(diag['input_status']['reason_codes'],['SEGMENT_NOT_FINAL'])
                self.assertTrue(diag['input_status']['input_gate_only'])
                self.assertIsNone(diag['last_decision'])
                self.assertFalse(calls)
                self.assertIsNone(diag['presentation']['card'])
            self.assertFalse(self.repo.session('http-family',sid)['checkpoint']['turns'])
            partial_turn_id=diag['turns'][0]['id']
            clock[0]=1300
            app.live.messages.put_nowait(dict(type='transcript.partial',is_final=True,speech_final=True,text=line,words=payload(len(words))))
            diag=observe('utterance final')
            self.assertEqual([turn['id'] for turn in diag['turns']],[partial_turn_id])
            self.assertEqual(diag['last_decision']['reason_codes'],['UNCERTAIN_TRANSCRIPT_OR_SPEAKER'])
            self.assertFalse(calls)
            self.assertEqual([event['event_type'] for event in self.repo.session('http-family',sid)['checkpoint']['events']
                              if event.get('turn_id')],['TRANSCRIPT_FINAL'])
            self.post('/stream/cancel',dict(session_id=sid,stream_id='word-replay'))
            clock[0]=1500
            corrected='It sagged again. Should I add more tape or move the cups closer?'
            self.post('/correct',dict(session_id=sid,turn_id=partial_turn_id,text=corrected,speaker='CHILD'))
            try:
                self.assertTrue(sent.wait(2))
                self.assertEqual([turn['text'] for turn in calls[0]['session_evidence']],[corrected])
                view=self.post('/session/view',dict(session_id=sid))
                self.assertTrue(view['status']['pending'])
                self.assertIsNone(view['presentation']['card'])
                observe('parent review and fixture request')
                clock[0]=1780
            finally:
                release.set()
            for _ in range(80):
                view=self.post('/session/view',dict(session_id=sid));card=view['presentation']['card']
                if card:break
                sleep(.01)
            self.assertIsNotNone(card)
            observe('Governor issued the card')
            self.assertEqual(card['issued_at_ms'],1780)
            clock[0]=1840
            self.assertTrue(self.post('/guidance/rendered',dict(session_id=sid,display_id=card['display_id'],
                                                               client_kind='BROWSER'))['acknowledged'])
            diag=observe('simulated client render acknowledgement')
        self.assertEqual(len(calls),1)
        self.assertEqual(diag['presentation_events'][-1]['at_ms'],1840)
        self.assertEqual(diag['decision_timeline'][-1]['decided_at_ms'],1780)
        if output:=os.environ.get('AGORA_WORD_REPLAY_OUTPUT'):
            Path(output).write_text(json.dumps(timeline,indent=2),encoding='utf-8')

    @patch.dict(os.environ,{'OPENAI_API_KEY':'fixture-not-a-real-key','EDE_MODEL':'gpt-6.1-terra','EDE_STREAM':'0'})
    def test_vault_correction_and_live_coach_use_actual_adapters_with_mocked_upstream(self):
        vault=TemporaryDirectory();self.addCleanup(vault.cleanup)
        self.service.vault=LocalVault(self.repo,'http-family',Path(vault.name),'fictional-child')
        requests=[]
        corrected_text='New players should have a chance to practice first.'
        def upstream(req,timeout=None):
            body=json.loads(req.data);requests.append(body);value=json.loads(body['input'])
            self.assertIs(body['store'],False);self.assertTrue(body['text']['format']['strict'])
            self.assertIsInstance(value['state_version'],int)
            instruction=body['instructions']
            if instruction.startswith('You compile source-linked'):
                result=AuthoredCompiler().compile(value)
            elif instruction.startswith('Rewrite a parent'):
                result=dict(query='independent exploration',since=None,until=None)
            elif instruction.startswith('Answer a parent'):
                result=dict(answer='Authored supported answer, not an AI-quality result.',source_ids=[value['sources'][0]['id']])
            else:
                result=empty_context_guidance(value);result['speaker_assignments']=[]
                if value['latest_turn'] and value['latest_turn']['text']!=corrected_text:
                    result['guidance']=dict(message='Consider whether fair means equal rewards or equal opportunity.',
                        evidence_turn_ids=[value['latest_turn']['turn_id']],confidence='MEDIUM')
                    result['safeguards']['context_source_ids']=[value['context_source_manifest'][0]['context_source_id']]
            return Response(json.dumps(dict(status='completed',model='FIXTURE_NOT_AI',output=[dict(content=[dict(type='output_text',text=json.dumps(result))])],usage={})).encode())
        with patch('src.ede.reasoner.urlopen',upstream):
            self.service.worker.compiler=LLMCompiler(allow_paid_api=True)
            self.service.assistant=HistoryAssistant(allow_paid_api=True)
            self.service.rehearsal.reasoner=GuidedReasoner(allow_paid_api=True,context_enabled=True,enable_search=False,feedback_enabled=False)
            self.post('/family/setup',dict(context_consent_active=True,parent_name='Alex',child_name='Sam'))
            self.post('/family/note',dict(kind='PHILOSOPHY',text='I value independent exploration.'))
            self.service.worker.run_once();self.assertEqual(self.service.library()['jobs'][0]['status'],'DONE')
            self.assertEqual(self.post('/family/search',dict(question='What do I value?'))['status'],'REAL_LLM_ANSWER')
            sid=self.post('/start',dict(adult_script_consent=True,input_kind='SYNTHETIC_TEXT',topic='Fairness'))['session_id']
            self.post('/events',authored_event(sid))
            card=None
            for _ in range(40):
                value=self.post('/session/view',dict(session_id=sid));card=value['presentation']['card']
                if card:break
                sleep(.01)
            self.assertIsNotNone(card)
            self.assertTrue(self.post('/guidance/rendered',dict(session_id=sid,display_id=card['display_id'],client_kind='BROWSER'))['acknowledged'])
            self.assertEqual(self.post('/session/view',dict(session_id=sid))['presentation']['card']['delivery_status'],'RENDER_CONFIRMED')
            corrected=self.post('/correct',dict(session_id=sid,turn_id='c1',transcript_version=1,speaker='CHILD',text=corrected_text))
            self.assertEqual(corrected['turn']['transcript_version'],2)
            self.assertIsNone(corrected['diagnostics']['presentation']['card'])
            for _ in range(40):
                view=self.post('/session/view',dict(session_id=sid))
                if not view['status']['pending']:break
                sleep(.01)
            self.assertEqual(view['status']['decision'],'WAIT')
            self.post('/control',dict(session_id=sid,action='end'))
            self.service.vault.sync_once()
            note=(Path(vault.name)/'Little Agora'/'Sessions'/f'{sid}.md').read_text(encoding='utf-8')
            self.assertIn('00:00.000',note)
            self.assertIn(corrected_text,note)
            self.assertNotIn('Maybe fairness means',note)
            self.assertTrue(any(json.loads(r['input']).get('context_version')=='coaching.context.v3' for r in requests))
            self.assertTrue(any(r['text']['format']['schema']['properties'].get('schema_version',{}).get('enum')==['guidance.v1.3'] for r in requests))
