from base64 import b64encode
from io import BytesIO
import json
import unittest
from unittest.mock import Mock
from uuid import uuid4
import wave

from src.family.child_memory import memory_items
from src.family.memory_inputs import highlight, photo_description, review_note
from src.family.repository import ContextError, Repository
from src.family.service import FamilyService
from src.soniox_live import SonioxLiveSpeech
from tests.test_family_context import authored_event
from tests.test_soniox_live import Socket,token


class MemoryInputs(unittest.TestCase):
    def setUp(self):
        self.db=Repository('sqlite:///:memory:',initialize=True)
        self.addCleanup(self.db.close)
        self.family=FamilyService(self.db,'family')
        self.addCleanup(self.family.close)
        people=self.family.onboard(dict(context_consent_active=True,parent_name='Robin',child_name='Sky'))['people']
        self.child=next(p['id'] for p in people if p['kind']=='CHILD')
        self.app=self.family.rehearsal
        self.sid=self.app.begin_context(dict(adult_script_consent=True,child_id=self.child,topic='Moon'))['session_id']

    def turn(self,tid,text,speaker='CHILD'):
        when=(1+len(self.app.engine.state.turns))*100
        event=dict(authored_event(self.sid,tid,text,speaker),start_ms=when,end_ms=when+80)
        self.app.ingest(self.sid,event)
        return event

    def items(self):
        return memory_items(self.db.listing('family'),self.child,at='9999-01-01')

    def test_button_binds_exact_version_voice_command_is_not_coaching_source(self):
        self.turn('c','The shadow is moving.')
        args=dict(session_id=self.sid,turn_id='c',transcript_version=1)
        first=highlight(self.family,args)
        self.assertEqual(highlight(self.family,args)['id'],first['id'])
        with self.assertRaisesRegex(ContextError,'EVIDENCE'):highlight(self.family,dict(args,transcript_version=7))
        with self.assertRaisesRegex(ContextError,'SESSION_NOT_FOUND'):highlight(self.family,dict(args,session_id='other'))
        self.turn('p','기억해 줘!','PARENT')
        self.assertEqual(self.app.engine.state.latest_turn()['text'],'The shadow is moving.')
        self.assertNotIn('p',[t['turn_id'] for t in self.app.engine.state.snapshot(800)['session_evidence']])
        self.assertEqual(len([i for i in self.items() if i['kind']=='HIGHLIGHT']),1)
        self.assertEqual(self.items()[0]['attribution'],'CHILD')
        self.assertFalse([j for j in self.db.listing('family')['jobs'] if j['scope'].startswith('source:')])
        self.app.control(self.sid,'end')
        packet=self.db.job_input(next(j for j in self.db.listing('family')['jobs'] if j['scope']=='session:'+self.sid))
        self.assertEqual([s['text'] for s in packet['sources']],['The shadow is moving.'])
        self.assertTrue(packet['sources'][0]['data']['parent_highlighted'])
        source=packet['sources'][0]
        self.family.erase(dict(record_id=source['id'],revision=source['revision']))
        self.assertFalse([i for i in self.items() if i['kind']=='HIGHLIGHT'])

    def test_command_requires_parent_and_previous_child(self):
        self.turn('opening','Remember that.','PARENT')
        self.assertIsNone(self.app.engine.state.latest_turn())
        self.turn('c','Remember that.')
        self.assertEqual(self.app.engine.state.latest_turn()['turn_id'],'c')
        self.turn('p','Do you remember that?','PARENT')
        self.turn('p2','Remember that.','PARENT')
        self.assertEqual(self.items(),[])

    def test_child_review_decisions_and_parent_report_keep_evidence_and_scope(self):
        self.turn('c','What if we move the lamp?')
        with self.assertRaisesRegex(ContextError,'SESSION_UNAVAILABLE'):
            review_note(self.family,dict(session_id=self.sid,action='closing_line',text='Hi',event_id=uuid4().hex))
        self.app.control(self.sid,'end')
        point=dict(message='Sky proposed moving the light.',evidence=[dict(turn_id='c',text='What if we move the lamp?',speaker='CHILD')])
        self.app.review=dict(session_id=self.sid,status='READY',sections={'child_moment':point})
        def act(action,**rest):
            return review_note(self.family,dict(session_id=self.sid,action=action,section='child_moment',event_id=uuid4().hex,**rest))
        stored=act('confirm')
        self.assertEqual(self.items()[0]['attribution'],'PARENT')
        self.assertEqual(stored['data']['source_refs'][0]['revision'],1)
        edited=act('edit',text='Sky wondered what moving the lamp would change.')
        self.assertEqual((edited['id'],edited['revision']),(stored['id'],2))
        act('dismiss')
        self.assertFalse(self.items())
        act('closing_line',text='I want to try it with a smaller light.')
        last=self.items()[0]
        self.assertEqual((last['kind'],last['attribution']),('CHILD_REFLECTION','PARENT'))
        self.family.rehearsal.review['sections']['child_moment']['evidence'][0]['text']='Made up.'
        with self.assertRaisesRegex(ContextError,'EVIDENCE'):act('confirm')

    def test_curiosity_voice_returns_editable_text_without_storing_audio_or_an_unchecked_quote(self):
        self.app.control(self.sid,'end')
        self.family.set_language({'language':'ko'})
        socket=Socket([token('왜 낮에도 달이 보여?',start=0,end=100,final=True)])
        speech=SonioxLiveSpeech(allow_paid_api=True,key='offline',audio_enabled=True,connector=lambda *a,**k:socket)
        speech.verified=True
        self.app.transcribe=speech
        out=BytesIO()
        with wave.open(out,'wb') as wav:
            wav.setparams((1,2,16000,0,'NONE','not compressed'));wav.writeframes(bytes(6400))
        preview=self.family.voice_note(out.getvalue(),self.child,'OPEN_QUESTION')
        self.assertEqual(preview,dict(text='왜 낮에도 달이 보여?',saved=False))
        self.assertEqual(json.loads(socket.sent[0])['language_hints'],['ko'])
        self.assertFalse(self.items())
        self.family.notebook.save(dict(mode='add',kind='OPEN_QUESTION',text=preview['text'],child_id=self.child,event_id=uuid4().hex))
        self.assertEqual(self.items()[0]['kind'],'OPEN_QUESTION')

    def test_recognized_photo_returns_only_text_and_needs_parent_save(self):
        provider=Mock()
        provider.request.return_value=dict(visible_materials=['Paper moon chart'],material_observations=['Five sketches'],
            printed_book=None,printed_product=None)
        self.app.session_starters.provider=provider
        fake='data:image/jpeg;base64,'+b64encode(b'\xff\xd8\xff'+bytes(200)+b'\xff\xd9').decode()
        preview=photo_description(self.family,dict(child_id=self.child,photo=fake))
        self.assertEqual(preview,{'text':'Paper moon chart · Five sketches'})
        self.assertFalse(self.db.listing('family')['sources'])
        with self.assertRaises(ContextError):photo_description(self.family,dict(child_id='another-child',photo=fake))
        self.assertEqual(provider.request.call_count,1)
        self.family.notebook.save(dict(kind='EXPERIENCE',text=preview['text'],child_id=self.child,event_id=uuid4().hex))
        self.assertNotIn(fake,str(self.db.listing('family')))
