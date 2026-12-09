"""Family voice lifecycle with authored provider responses, not AI quality scores."""
from copy import deepcopy
from concurrent.futures import Future
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from threading import Thread
from time import monotonic, sleep
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from uuid import uuid4

from sqlalchemy import update

from src.family.companion import CompanionPilot
from src.family.compiler import prepare_output, LLMCompiler
from src.coaching_jobs import CoachingJobs
from src.ede.contracts import empty_context_guidance
from src.family.evidence import NATIVE_POLICY, reliable_source
from src.family.repository import Repository, ContextError, ref
from src.family.models import sessions
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_family_context import authored_event
from tests.test_soniox_coaching import fixture_reasoner
from tests.test_soniox_live import Socket


class VoiceCompilerFixture:
    mode='AUTHORED_VOICE_COMPILER_FIXTURE_NOT_AI'

    def compile(self, packet):
        child=next((s for s in packet['sources'] if s['kind']=='TRANSCRIPT' and
                    s['data']['speaker']=='CHILD' and s['subject_id'] and reliable_source(s)),None)
        rows=[]
        if child:
            for kind,text in [('CHILD_LED_INQUIRY','Could we test this idea another way: '+child['text'].rstrip('.?')+'?'),
                              ('INTEREST_TOPIC',child['text'])]:
                rows.append(dict(subject_id=child['subject_id'],entity_id=None,kind=kind,text=text,
                    basis='INFERRED',source_refs=[ref(child)],valid_from=None,valid_to=None))
        return dict(entities=[],claims=rows,links=[],supersedes=[])


def native_event(sid,tid,text,speaker,*,score=.97,status='TRANSCRIPT_FINAL',voice=None):
    event=authored_event(sid,tid,text,speaker,kind=status)
    words=re.findall(r"[\w]+(?:['’][\w]+)*",text)
    event.update(input_kind='ADULT_AUDIO',source='SONIOX_STT_RT_V6',asr_confidence=None,
        speaker_id=voice or ('stream:speaker:0' if speaker=='PARENT' else 'stream:speaker:1'),
        role_source='PROVIDER',timing_source='STREAM_SAMPLE_CLOCK',start_ms=1000,end_ms=2000,
        word_timings=[dict(text=w,start_ms=1000+i,end_ms=1001+i,confidence=score) for i,w in enumerate(words)])
    return event


class FamilyVoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        (self.folder/'Vault').mkdir()
        self.url='sqlite:///'+(self.folder/'family.db').as_posix()
        self.repo=Repository(self.url,initialize=True);self.addCleanup(self.repo.close)
        self.speech=SonioxLiveSpeech(allow_paid_api=True,key='fixture-not-secret',audio_enabled=True,
                                   connector=lambda *args,**kwargs:Socket())
        self.speech.verified=True
        self.family=FamilyService(self.repo,'voice-family',family_voice=True,transcribe=self.speech,
            compiler=VoiceCompilerFixture(),reasoner=fixture_reasoner(),
            vault_path=str(self.folder/'Vault'),vault_child_id='voice-child')
        self.addCleanup(self.family.close)
        self.family.companion=CompanionPilot(self.family,'voice-child')
        self.family.onboard(dict(context_consent_active=True,parent_name='Avery',child_name='Robin'))
        self.app=self.family.rehearsal
        self.server=create_server('127.0.0.1',0,'family-voice-test',self.app)
        # Unit cases control the pump explicitly while inspecting intermediate
        # states. The separate Edge test exercises the real timed server pump.
        self.server.service_actions=lambda:None
        self.thread=Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01},daemon=True)
        self.thread.start();self.addCleanup(self.stop)
        self.base=f'http://127.0.0.1:{self.server.server_port}'

    def stop(self):
        self.server.shutdown();self.server.server_close();self.thread.join(2)

    def post(self,path,payload):
        req=Request(self.base+path,data=json.dumps(payload).encode(),
                    headers={'X-Agora-Key':'family-voice-test','Content-Type':'application/json'})
        with urlopen(req,timeout=5) as response:return json.load(response)

    def begin(self,choice=None):
        if choice is None:choice=self.post('/companion/inbox',{})['messages'][-1]['choices'][0]
        preview=self.post('/recording/prepare',dict(starter={'id':choice['id']},child_id='voice-child'))
        self.assertTrue(preview['recording_library']['family_voice'])
        result=self.post('/recording/start',dict(starter={'id':preview['starter_id']},input_kind='ADULT_AUDIO',
            adult_script_consent=True,share_recording_transcript=False))
        # Most storage tests supply fixed provider roles. The separate test
        # below exercises actual asynchronous attribution with coaching off.
        if self.app.coaching_jobs:
            self.app.coaching_jobs.pool.shutdown(wait=True,cancel_futures=True)
            self.app.coaching_jobs=None
        self.app.started-=3
        # Fixed provider offsets are replayed immediately. Keep the persisted
        # wall-clock origin aligned with the same historical session clock.
        origin=(datetime.fromisoformat(self.app.context_session['created_at'])-
                timedelta(seconds=3)).isoformat()
        with self.repo.transaction() as connection:
            connection.execute(update(sessions).where(sessions.c.family_id=='voice-family',
                sessions.c.id==result['session_id']).values(created_at=origin))
        self.app.context_session=self.repo.session('voice-family',result['session_id'])
        return result['session_id']

    def test_lookup_permission_round_trips_through_family_voice_start(self):
        from tests.test_research import Provider
        from src.ede.context import coaching_request_context
        self.assertFalse(self.family.library()['knowledge_lookup_available'])
        self.app.reasoner.search_provider = Provider()
        choice = self.post('/companion/inbox', {})['messages'][-1]['choices'][0]
        preview = self.post('/recording/prepare', dict(starter={'id':choice['id']}, child_id='voice-child'))
        self.assertTrue(preview['recording_library']['knowledge_lookup_available'])
        self.post('/recording/start', dict(starter={'id':preview['starter_id']}, input_kind='ADULT_AUDIO',
            adult_script_consent=True, share_recording_transcript=True, allow_knowledge_lookup=True))
        context = coaching_request_context(self.app.engine.state.snapshot(0), lookup_enabled=True)
        self.assertTrue(context['knowledge_context']['independent_parent_reference'])
        self.assertEqual(self.app.reasoner.search_provider.calls, [])

    def test_recording_choices_default_at_start_and_block_stale_sharing_flags(self):
        choice = self.post('/companion/inbox', {})['messages'][-1]['choices'][0]
        enabled = {'coaching': True, 'review': True}
        route = '/family/recording-preferences'
        self.assertIsNone(self.post('/family/library', {})['recording_preferences'])
        self.assertEqual(self.post(route, enabled)['recording_preferences'], enabled)

        def prepare():
            return self.post('/recording/prepare', dict(starter={'id': choice['id']}, child_id='voice-child'))

        first = prepare()
        self.assertEqual(first['recording_library']['recording_preferences'], enabled)
        payload = dict(starter={'id': first['starter_id']}, input_kind='ADULT_AUDIO', adult_script_consent=True)
        started = self.post('/recording/start', payload)
        self.assertTrue(self.app.engine.state.live_guidance_requested)
        self.assertTrue(started['session_review_available'])
        self.post('/recording/control', dict(session_id=started['session_id'], action='end'))

        disabled = {'coaching': False, 'review': False}
        self.post(route, disabled)
        with closing(Repository(self.url)) as reopened:
            self.assertEqual(reopened.recording_choices('voice-family'), disabled)
        next_ = prepare()
        started = self.post('/recording/start', dict(payload, starter={'id': next_['starter_id']},
                            share_recording_transcript=True, share_session_review=True))
        self.assertFalse(self.app.engine.state.live_guidance_requested)
        self.assertFalse(started['session_review_available'])

    def test_directly_created_plan_is_saved_and_reusable_before_the_client_opens_it(self):
        self.post('/companion/inbox', {})
        payload = dict(intent='exact', text='Could a fossil bring a dinosaur back?', request_id='fossil-plan-01')
        plan = self.post('/companion/reply', payload)['starting_choice']
        self.assertEqual(self.post('/companion/reply', payload)['starting_choice'], plan)
        self.assertEqual(plan['version'], 1)
        self.family.companion.clear()
        saved = self.post('/family/plans/list', {'child_id': 'voice-child'})['plans']
        self.assertEqual(saved, [plan])

    def test_transcript_only_family_cannot_enable_web_fact_lookup(self):
        from tests.test_research import Provider
        from src.ede.context import coaching_request_context
        self.app.reasoner.search_provider = Provider()
        self.begin()
        context = coaching_request_context(self.app.engine.state.snapshot(0), lookup_enabled=True)
        self.assertFalse(context['knowledge_context']['lookup_enabled'])

    def test_guided_pilot_only_offers_opted_in_facts_with_live_coaching(self):
        from tests.test_research import Provider
        self.family.guided_pilot = True
        self.app.reasoner.search_provider = Provider()
        choice = self.post('/companion/inbox', {})['messages'][-1]['choices'][0]
        preview = self.post('/recording/prepare', dict(starter={'id':choice['id']}, child_id='voice-child'))
        self.assertTrue(preview['recording_library']['knowledge_lookup_available'])
        self.post('/recording/start', dict(starter={'id':preview['starter_id']}, input_kind='ADULT_AUDIO',
            adult_script_consent=True, share_recording_transcript=False, allow_knowledge_lookup=True))
        self.assertFalse(self.app.engine.state.workspace_lookup_enabled)
        self.assertEqual(self.app.reasoner.search_provider.calls, [])

    def exchange(self, text='I wonder if an invisible bridge could hold the moon.'):
        sid=self.begin()
        self.app.ingest(sid,native_event(sid,'parent','What makes you think that?', 'PARENT'))
        self.app.ingest(sid,native_event(sid,'child',text,'CHILD'))
        self.post('/recording/control',dict(session_id=sid,action='end'))
        return sid

    def test_exact_topic_and_grade_reach_the_family_recording_coaching_context(self):
        from src.ede.context import coaching_context
        topic = 'Water access issues my eighth grader encounters'
        reply = self.post('/companion/reply',dict(intent='exact',text=topic,request_id='own-topic-voice'))
        choice=reply['starting_choice']
        self.begin(choice)
        brief=coaching_context(self.app.engine.state.snapshot(0))['session_brief']
        self.assertEqual(brief['parent_request'], topic)
        self.assertEqual(brief['origin'], 'PARENT_TOPIC')
        self.assertFalse(self.app.engine.state.turns)

    def compile(self):
        for _ in range(10):
            if not self.family.worker.run_once():return
        self.fail('Unexpected compile loop')

    def child_source(self):
        return next(s for s in self.family.library()['sources'] if s['data'].get('speaker')=='CHILD')

    def test_finals_only_and_source_provenance_survive_restart(self):
        sid=self.begin()
        event=native_event(sid,'child','I wonder about invisible bridges.','CHILD',status='TRANSCRIPT_PARTIAL')
        self.app.ingest(sid,event)
        self.assertEqual(self.family.library()['sources'],[])
        event.update(event_id=uuid4().hex,event_type='TRANSCRIPT_FINAL',transcript_version=2)
        self.app.ingest(sid,event)
        self.app.persist();self.app.persist()
        source=self.child_source()
        self.assertIsNone(source['data']['asr_confidence'])
        self.assertEqual(source['data']['evidence_policy'],NATIVE_POLICY)
        self.assertEqual(source['subject_id'],'voice-child')
        self.assertEqual(source['data']['word_timings'],event['word_timings'])
        self.post('/recording/control',dict(session_id=sid,action='end'))
        self.assertEqual(self.repo.session('voice-family',sid)['status'],'ENDED')
        other=Repository(self.url)
        try:self.assertEqual(other.source('voice-family',source['id'])['text'],event['text'])
        finally:other.close()
        self.assertFalse(any(p.suffix.lower() in ('.wav','.pcm','.mp3','.webm','.ogg') for p in self.folder.rglob('*')))

    def test_compiled_audio_changes_next_invitation_and_actual_coaching_packet(self):
        self.exchange();self.compile()
        source=self.child_source()
        inbox=self.post('/companion/inbox',{})
        self.assertNotIn('continue',[r['id'] for r in inbox['feed_rows']])
        choice=next(r for r in inbox['feed_rows'] if r['id']=='topic')['items'][0]
        self.assertEqual(choice['source_refs'],[ref(source)])
        self.assertIn('space',choice['topic_tags'])
        curriculum=self.app.prepare_starter({'id':choice['catalog_id']},child_id='voice-child')
        self.assertEqual(choice['opening'],curriculum['opening'])
        sid=self.begin(choice)
        packet=self.app.engine.state.snapshot(self.app.now())
        self.assertTrue(any(source['text']==s['text'] for s in packet['historical_evidence']))
        self.assertTrue(any(ref(source) in r['source_refs'] for r in packet['family_context']))
        # Run the existing reasoner adapter, with an explicitly authored provider.
        self.family.rehearsal.reasoner.provider.snapshots.clear()
        self.family.rehearsal.reasoner.reason(packet)
        received=self.family.rehearsal.reasoner.provider.snapshots[-1]
        self.assertTrue(any(s['id']==source['id'] for s in received['historical_evidence']))
        self.post('/recording/control',dict(session_id=sid,action='end'))

    def test_correction_retires_old_invitation_and_live_starting_brief(self):
        self.exchange();self.compile();source=self.child_source()
        old=self.post('/companion/inbox',{})['messages'][-1]['choices'][0]
        sid=self.begin(old)
        pending=self.app.engine.prepare(self.app.now())
        changed=self.post('/family/note',dict(record_id=source['id'],revision=source['revision'],
            text='I meant a paper telescope that shows the moon.'))
        self.assertEqual(changed['revision'],2)
        self.assertIsNone(self.app.engine.state.session_brief)
        self.assertEqual(self.app.engine.state.topic,'Conversation')
        self.assertEqual(self.repo.session('voice-family',sid)['topic'],'Conversation')
        self.assertIsNone(self.family.companion.current_choice(old['id']))
        self.assertFalse(self.app.engine.commit(pending,self.app.now())['displayed'])
        self.assertEqual(self.family.library()['claims'],[])
        self.compile()
        rows=self.post('/companion/inbox',{})['feed_rows']
        revised=next(r for r in rows if r['id']=='topic')['items'][0]
        self.assertNotEqual(revised['id'],old['id'])
        self.assertEqual(revised['source_refs'],[ref(changed)])
        self.assertTrue(revised['reason'])
        self.assertEqual(self.repo.source('voice-family',changed['id'])['text'],'I meant a paper telescope that shows the moon.')
        self.assertFalse(any(ref(source) in c['source_refs'] for row in rows for c in row['items']))
        self.assertEqual(revised['opening'],self.app.prepare_starter({'id':revised['catalog_id']},child_id='voice-child')['opening'])
        self.assertNotIn('invisible bridge',json.dumps(self.app.engine.state.snapshot(self.app.now())))
        self.post('/recording/control',dict(session_id=sid,action='end'))

    def test_delete_erases_context_search_vault_and_cached_recording(self):
        sid=self.exchange();self.compile();source=self.child_source()
        self.family.vault.sync_once()
        self.assertIn('invisible bridge',self.app.export_recording(sid)['turns'][-1]['text'])
        self.post('/family/delete',dict(record_id=source['id'],revision=source['revision']))
        self.assertEqual(self.family.library()['claims'],[])
        self.assertEqual(self.family.ask(dict(question='invisible bridge'))['sources'],[])
        self.assertFalse(self.family._starter_context('voice-child'))
        with self.assertRaises(ValueError):self.app.export_recording(sid)
        self.compile();self.family.vault.sync_once()
        for path in (self.folder/'Vault'/'Little Agora').rglob('*.md'):
            self.assertNotIn('invisible bridge',path.read_text(encoding='utf-8'))

    def test_older_source_deletion_invalidates_a_later_recording_export_too(self):
        self.exchange();self.compile();source=self.child_source()
        choice=self.post('/companion/inbox',{})['messages'][-1]['choices'][0]
        later=self.begin(choice)
        self.post('/recording/control',dict(session_id=later,action='end'))
        self.assertEqual(self.app.export_recording(later)['session_id'],later)
        self.post('/family/delete',dict(record_id=source['id'],revision=source['revision']))
        with self.assertRaises(ValueError):self.app.export_recording(later)

    def test_native_gate_is_rechecked_not_replaced_by_a_marker(self):
        sid=self.begin()
        event=native_event(sid,'child','An invisible bridge on the moon.','CHILD',score=.2)
        self.app.ingest(sid,event);self.post('/recording/control',dict(session_id=sid,action='end'))
        source=self.child_source()
        self.assertFalse(reliable_source(source))
        self.assertEqual(self.family._starter_context('voice-child'),[])
        self.assertEqual(self.family.pack('voice-child','invisible bridge')['records'],[])
        job=self.repo.claim_job('voice-family');inputs=self.repo.job_input(job)
        bad=VoiceCompilerFixture().compile(inputs)
        self.assertEqual(bad['claims'],[])
        bad['claims']=[dict(subject_id='voice-child',entity_id=None,kind='INTEREST_TOPIC',text='Invisible bridges',
            basis='INFERRED',source_refs=[ref(source)],valid_from=None,valid_to=None)]
        with self.assertRaisesRegex(ContextError,'UNRELIABLE_COMPILE_SOURCE'):
            prepare_output(bad,inputs,'voice-family:'+job['scope'])
        changed=self.family.note(dict(record_id=source['id'],revision=1,text='A paper telescope on the moon.'))
        self.assertTrue(reliable_source(changed))

    def test_uncertain_and_multiple_child_voices_are_not_given_one_identity(self):
        sid=self.begin()
        for number in (1,2):
            self.app.ingest(sid,native_event(sid,'child'+str(number),'A different observation about moon craters.',
                'CHILD',voice='capture:speaker:'+str(number)))
        rows=self.family.library()['sources']
        self.assertTrue(all(s['subject_id'] is None for s in rows))
        self.post('/recording/control',dict(session_id=sid,action='end'))
        self.assertEqual(self.family._starter_context('voice-child'),[])

    def test_old_compilation_cannot_publish_after_correction(self):
        self.exchange();source=self.child_source()
        job=self.repo.claim_job('voice-family');inputs=self.repo.job_input(job)
        output=prepare_output(VoiceCompilerFixture().compile(inputs),inputs,'voice-family:'+job['scope'])
        self.family.note(dict(record_id=source['id'],revision=1,text='A paper telescope instead.'))
        with self.assertRaisesRegex(ContextError,'COMPILER_INPUT_CHANGED'):
            self.repo.publish(job,output,'FIXTURE')
        self.assertEqual(self.family.library()['claims'],[])

    def test_deleted_history_draft_cannot_reappear_in_display_or_checkpoint(self):
        self.exchange();self.compile();source=self.child_source()
        old=self.post('/companion/inbox',{})['messages'][-1]['choices'][0]
        sid=self.begin(old)
        self.app.ingest(sid,native_event(sid,'now','How could we compare these ideas?','CHILD'))
        class CitingFixture:
            mode='FIXTURE';contract='guidance.v1.3'
            def reason(self,snapshot):
                result=empty_context_guidance(snapshot)
                result['guidance']=dict(message='Use the earlier invisible bridge idea as a counterexample.',
                    evidence_turn_ids=['now'],confidence='HIGH')
                result['safeguards']['context_source_ids']=[r['context_source_id']
                    for r in snapshot['context_source_manifest'] if ref(source) in r['source_refs']][:1]
                return result
        self.app.engine.reasoner=CitingFixture()
        pending=self.app.engine.prepare(self.app.now())
        self.assertIsNotNone(pending['reasoning']['guidance'])
        self.assertIsNone(pending['error'])
        scheduler=CoachingJobs(self.app.engine)
        self.app.coaching_jobs=scheduler
        scheduler.future=Future();scheduler.future.set_result(pending)
        scheduler.ready_candidate=pending
        slot=dict(recap_refresh=dict(draft_message='The old invisible bridge recap.'),
                  superseded_draft=dict(turn_id='old'),due_at_ms=20000)
        scheduler.cadence=SimpleNamespace(slots=[slot])
        self.post('/family/delete',dict(record_id=source['id'],revision=source['revision']))
        self.assertEqual(slot,dict(due_at_ms=20000))
        scheduler.cadence=None
        scheduler.pump(self.app.now());self.app.persist()
        self.assertIsNone(self.app.engine.state.active_card)
        self.assertNotIn('invisible bridge',json.dumps(self.repo.session('voice-family',sid)['checkpoint']))
        self.assertIsNone(scheduler.ready_candidate)
        self.assertFalse(self.app.engine.closed)

    def test_compiler_gets_native_eligibility_without_duplicate_word_payload(self):
        self.exchange();job=self.repo.claim_job('voice-family');inputs=self.repo.job_input(job)
        captured=[]
        class Provider:
            def reason(self,packet):
                captured.append(packet)
                return dict(entities=[],claims=[],links=[],supersedes=[])
        LLMCompiler(provider=Provider()).compile(inputs)
        self.assertTrue(all(s['data']['evidence_eligible'] for s in captured[0]['sources']))
        self.assertTrue(all('word_timings' not in s['data'] for s in captured[0]['sources']))
        self.assertTrue(all(s['data']['word_timings'] for s in inputs['sources']))
        self.assertTrue(all(s['data']['input_kind']=='ADULT_AUDIO' for s in inputs['sources']))
        self.assertTrue(all('input_kind' not in s['data'] for s in captured[0]['sources']))
        self.assertEqual({s['data']['speaker'] for s in captured[0]['sources']}, {'PARENT','CHILD'})
        self.assertTrue(all(s['data']['role_source'] for s in captured[0]['sources']))

    def test_empty_or_unreliable_only_scope_does_not_spend_a_model_call(self):
        class ForbiddenProvider:
            def reason(self,packet):raise AssertionError('No evidence should not cost a request')
        compiler=LLMCompiler(provider=ForbiddenProvider())
        self.assertEqual(compiler.compile(dict(family_version=1,sources=[])),
                         dict(entities=[],claims=[],links=[],supersedes=[]))

    def test_live_coaching_off_still_attributes_and_stores_without_coaching_calls(self):
        provider=self.app.reasoner.provider
        provider.supports_role_attribution=True
        calls=[]
        def request(packet,*,task,**options):
            calls.append(task)
            self.assertEqual(task,'SPEAKER_ATTRIBUTION')
            return dict(state_version=packet['state_version'],speaker_assignments=[
                dict(turn_id=t['turn_id'],speaker_id=t['speaker_id'],confidence='HIGH',
                     role='PARENT' if t['speaker_id'].endswith(':0') else 'CHILD')
                for t in packet['session_evidence'] if t['speaker'] in ('OTHER','UNKNOWN',None)])
        provider.request=request
        sid=self.app.begin_context(dict(input_kind='ADULT_AUDIO',adult_script_consent=True,child_assent=True,
            child_id='voice-child',share_recording_transcript=False,topic='Moon bridges'))['session_id']
        self.app.started-=3
        for voice in ('stream:speaker:0','stream:speaker:1'):
            self.app.speakers.profiles[voice]=dict(vector=None,role='OTHER',frames=0)
        self.app.ingest(sid,native_event(sid,'p','What is the bridge for?','OTHER',voice='stream:speaker:0'))
        self.app.ingest(sid,native_event(sid,'c','I wonder about invisible moon bridges.','OTHER',voice='stream:speaker:1'))
        deadline=monotonic()+4
        while monotonic()<deadline:
            self.app.coaching_jobs.pump(self.app.now())
            if any(s['subject_id']=='voice-child' for s in self.family.library()['sources']):break
            sleep(.01)
        self.assertEqual(calls,['SPEAKER_ATTRIBUTION'])
        self.assertEqual(self.child_source()['subject_id'],'voice-child')
        self.assertFalse(self.app.engine.state.display_history)
        self.app.control(sid,'end');self.compile()
        self.assertTrue(self.family._starter_context('voice-child'))

    def test_resume_preserves_explicit_prepare_only_voice_permission(self):
        sid = self.app.begin_context(dict(input_kind='ADULT_AUDIO', adult_script_consent=True,
            child_assent=True, child_id='voice-child', share_recording_transcript=False,
            topic='Why does the Moon change shape?'))['session_id']
        self.app.persist()
        self.app.forget()
        self.app.restore(sid)
        self.assertFalse(self.app.engine.state.live_guidance_requested)
        self.assertFalse(self.app.engine.state.stack_enabled)
        self.assertIsNone(self.app.coaching_jobs)

    def test_revoke_clears_storage_and_stops_an_active_capture(self):
        sid=self.begin()
        self.app.ingest(sid,native_event(sid,'child','I wonder about bridges.','CHILD'))
        self.app.start_stream(sid,'capture','AUTO')
        capture=self.app.live
        self.post('/family/setup',dict(context_consent_active=False))
        self.assertIsNone(self.app.engine);self.assertIsNone(self.app.live)
        self.assertTrue(capture.closed.is_set())
        self.assertFalse(self.repo.status('voice-family')['consent'])
        self.assertFalse(self.family.library()['sources'])

    def test_no_source_evidence_policy_can_be_supplied_by_client_event(self):
        sid=self.begin();event=native_event(sid,'child','Moon bridges.','CHILD')
        event['evidence_policy']=NATIVE_POLICY
        with self.assertRaises(ValueError):self.app.ingest(sid,event)

    def test_client_cannot_forge_a_soniox_final_through_the_text_event_route(self):
        sid=self.begin()
        with self.assertRaises(HTTPError) as error:
            self.post('/events',native_event(sid,'forged','A claimed voice statement.','CHILD'))
        self.assertEqual(error.exception.code,400);error.exception.close()
        self.assertEqual(self.family.library()['sources'],[])


if __name__=='__main__':unittest.main()
