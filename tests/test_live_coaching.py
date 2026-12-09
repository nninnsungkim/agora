"""Live protocol/state/tool tests. Fixture coaching is not model performance."""
from copy import deepcopy
from io import BytesIO
from threading import Event, Thread
from time import monotonic, sleep
import json
import os
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from src.coaching_jobs import CoachingJobs
from src.ede.contracts import empty_live_guidance, validate_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from src.ede.state import ConversationState
from src.ede.streaming import completed_response
from src.ede.web_search import OpenAIWebSearch
from src.iphone_experiment import Rehearsal, create_server
from tests.test_guided_events import event


def output(snapshot, message=None):
    value = empty_live_guidance(snapshot)
    if message:
        value['guidance'] = dict(message=message,evidence_turn_ids=['c1'],confidence='MEDIUM')
    return value


class LiveFixture:
    mode = 'LIVE_FIXTURE_NOT_AI'
    contract = 'guidance.v1.2'
    def __init__(self, build=output, search_provider=None):
        self.build, self.snapshots, self.search_provider = build, [], search_provider
    def reason(self, snapshot):
        self.snapshots.append(deepcopy(snapshot))
        return self.build(snapshot)


NOTE = dict(source_id='example_fact',publisher='Example primary source',title='A cited fact',
    url='https://example.org/fact',reviewed_on='2026-11-06',scope='Fixture, not a verified fact.',facts=['Fixture fact.'])


class LiveCoachingTests(unittest.TestCase):
    def setUp(self): self.engines=[]
    def tearDown(self):
        for engine in self.engines: engine.close()

    def engine(self, build=output, search_provider=None):
        engine=Engine(ConversationState('live-fixture'),LiveFixture(build,search_provider))
        self.engines.append(engine)
        engine.controls(consent_active=True)
        engine.push(dict(turn_id='p1',speaker='PARENT',speaker_id='adult',text="Hang on. What's different now?",
                         start_ms=0,end_ms=100,asr_confidence=.99))
        engine.push(dict(turn_id='c1',speaker='CHILD',speaker_id='child',text='Maybe the same rule would still work.',
                         start_ms=100,end_ms=200,asr_confidence=.99))
        return engine

    def test_wait_updates_evidence_linked_context_and_correction_rebuilds_voice(self):
        def build(s):
            r=output(s)
            r['context_update']=dict(summary='The child is comparing whether a rule survives a change.',evidence_turn_ids=['p1','c1'])
            return r
        e=self.engine(build)
        self.assertEqual(e.decide(200)['decision'],'WAIT')
        self.assertEqual(e.state.interaction_context['evidence_turn_ids'],['p1','c1'])
        self.assertIn('Hang on',e.state.snapshot(200)['parent_voice']['examples'][0]['text'])
        e.push(dict(turn_id='p1',speaker='PARENT',text='Let us test a different condition.',start_ms=0,end_ms=100,
                    event_type='TRANSCRIPT_CORRECTED'))
        self.assertIsNone(e.state.interaction_context)
        self.assertNotIn('Hang on',str(e.state.snapshot(200)['parent_voice']))

    def test_resolved_card_retires_without_emitting_another_set(self):
        e=self.engine(lambda s:output(s,'What changes if only one shop accepts it?'))
        first=e.decide(200)
        e.reasoner.build=lambda s:{**output(s),'retire_display_id':first['display_id']}
        self.assertEqual(e.decide(201)['decision'],'WAIT')
        self.assertIsNone(e.state.active_card)
        self.assertEqual(len(e.state.display_history),1)
        invalid={**output(e.state.snapshot(201)),'retire_display_id':'another-card'}
        with self.assertRaises(ValueError): validate_guidance(invalid,e.state.snapshot(201))

    def test_reading_budget_internal_ids_and_ambiguous_praise_are_guarded(self):
        for text,code in [('word '*61,'GUIDANCE_READING_BUDGET_EXCEEDED'),
                           ('The claim in t1 is interesting.','INTERNAL_REFERENCE_IN_PARENT_MESSAGE')]:
            e=self.engine(lambda s:output(s,text))
            e.push(dict(turn_id='t1',speaker='CHILD',text='Another thought.',start_ms=200,end_ms=210))
            self.assertEqual(e.decide(210)['reason_codes'],[code])
        e=self.engine(lambda s:output(s,'You handled that question well.'))
        e.push(dict(turn_id='p2',speaker='PARENT',speaker_id='another-adult',text='Can I offer another idea?',start_ms=200,end_ms=210))
        self.assertEqual(e.decide(210)['reason_codes'],['UNRESOLVED_PRAISE_ADDRESSEE'])

    def test_repeated_spoken_boundary_never_issues_an_end_card_or_lookup(self):
        def build(s):
            r=output(s)
            r['safeguards']['participation_boundary_turn_ids']=['c1','c2']
            return r
        e=self.engine(build)
        e.push(dict(turn_id='c2',speaker='CHILD',text='No, please stop asking.',start_ms=200,end_ms=210))
        first=e.decide(210)
        self.assertEqual(first['reason_codes'],['NO_NUDGE_AT_SPOKEN_BOUNDARY'])
        self.assertIsNone(first['guidance'])
        self.assertEqual(e.decide(211)['decision'],'WAIT')
        self.assertFalse(e.state.controls['paused'])
        self.assertFalse(e.state.controls['child_wants_stop'])
        self.assertEqual(e.state.display_history, [])
        self.assertEqual(e.research.diagnostics()['auto_calls'],0)

    def test_lookup_cannot_override_stop_floor_or_asr_guards(self):
        class Search:
            def search(self,q): raise AssertionError('Should never search')
        def build(s):
            return {**output(s),'knowledge_request':dict(question='What is the current official figure?',
                evidence_turn_ids=['c1'],time_sensitive=True)}
        for controls in (dict(child_wants_stop=True),dict(child_is_speaking=True),dict(asr_reliability='INSUFFICIENT')):
            e=self.engine(build,Search()); e.controls(**controls); e.decide(210)
            self.assertEqual(e.research.diagnostics()['auto_calls'],0)

    def test_context_and_lookup_cannot_use_unmeasured_audio_or_identifying_queries(self):
        for field in ('context_update','knowledge_request'):
            e=self.engine()
            e.state.turns['p1'].update(input_kind='ADULT_AUDIO',asr_confidence=None,source='VOSK_LOCAL_STREAM_EN_US')
            snap=e.state.snapshot(200)
            r=output(snap)
            r[field]=(dict(summary='An unsupported observation.',evidence_turn_ids=['p1']) if field=='context_update' else
                      dict(question='A factual question without reliable evidence?',evidence_turn_ids=['p1'],time_sensitive=False))
            with self.assertRaises(ValueError): validate_guidance(r,snap)
        snap=self.engine().state.snapshot(200); snap['private_terms']=['Katie']
        r={**output(snap),'knowledge_request':dict(question='Why does Katie have this school assignment?',evidence_turn_ids=['c1'],time_sensitive=False)}
        with self.assertRaisesRegex(ValueError,'IDENTIFYING_LOOKUP_QUERY'): validate_guidance(r,snap)

    def test_lookup_completion_rejudges_latest_conversation_not_old_card(self):
        entered,release=Event(),Event()
        class Search:
            def search(self,q):
                entered.set(); release.wait(2)
                return dict(review_status='PROVIDER_CITED_SOURCE',notes=[NOTE])
        def build(s):
            if s['session_evidence'][-1]['turn_id']=='new-topic': return output(s)
            return {**output(s),'knowledge_request':dict(question='Why does the Moon change its apparent shape?',
                    evidence_turn_ids=['c1'],time_sensitive=False)}
        e=self.engine(build,Search()); jobs=CoachingJobs(e)
        try:
            first=e.decide(200)
            self.assertEqual(first['decision'],'DEFER'); self.assertTrue(entered.wait(1))
            e.push(dict(turn_id='new-topic',speaker='CHILD',text='Actually, let us talk about a different game.',start_ms=200,end_ms=210))
            release.set()
            deadline=monotonic()+2
            while monotonic()<deadline:
                jobs.pump(300)
                if e.reasoner.snapshots[-1]['session_evidence'][-1]['turn_id']=='new-topic': break
                sleep(.005)
            self.assertEqual(e.reasoner.snapshots[-1]['session_evidence'][-1]['turn_id'],'new-topic')
            self.assertEqual(e.state.display_history,[])
            self.assertEqual(e.research.diagnostics()['auto_calls'],1)
        finally: release.set(); jobs.close()

    def test_snapshots_never_retrieve_and_idle_pump_never_generates(self):
        e=self.engine()
        jobs=CoachingJobs(e)
        try:
            for i in range(30):
                e.state.snapshot(200+i); jobs.pump(200+i)
            self.assertEqual(e.reasoner.snapshots,[])
            self.assertEqual(e.research.diagnostics()['auto_calls'],0)
        finally: jobs.close()

    def test_cancelled_search_releases_capacity_and_cooldown_wakes_latest_question_once(self):
        entered,release=Event(),Event()
        class Search:
            def __init__(self): self.questions=[]
            def search(self,q):
                self.questions.append(q)
                if len(self.questions)==1: entered.set(); release.wait(2)
                return dict(review_status='PROVIDER_CITED_SOURCE',notes=[NOTE])
        search=Search()
        def build(s):
            return {**output(s),'knowledge_request':dict(question='What makes '+s['session_evidence'][-1]['text']+' happen?',
                evidence_turn_ids=[s['session_evidence'][-1]['turn_id']],time_sensitive=False)}
        e=self.engine(build,search); jobs=CoachingJobs(e)
        try:
            e.decide(200); self.assertTrue(entered.wait(1))
            e.controls(paused=True); e.controls(paused=False)
            e.push(dict(turn_id='c2',speaker='CHILD',text='a different phenomenon',start_ms=200,end_ms=210))
            self.assertEqual(e.decide(210)['reason_codes'],['SEARCH_ALREADY_RUNNING'])
            release.set()
            deadline=monotonic()+2
            while monotonic()<deadline:
                jobs.pump(211)
                if e.lookup_retry_at_ms is not None: break
                sleep(.003)
            self.assertEqual(e.lookup_retry_at_ms,30200)
            self.assertEqual(len(search.questions),1)
            calls=len(e.reasoner.snapshots)
            jobs.pump(30199)
            self.assertEqual(len(e.reasoner.snapshots),calls)
            jobs.pump(30200)
            deadline=monotonic()+2
            while monotonic()<deadline and len(search.questions)<2:
                jobs.pump(30201); sleep(.003)
            self.assertEqual(len(search.questions),2)
            self.assertIn('different phenomenon',search.questions[-1])
        finally: release.set(); jobs.close()

    def test_snapshot_cannot_dispatch_after_pause_revocation_or_new_input(self):
        for change in ('pause','revoke','new-input'):
            e=self.engine(); snapshot=e.state.snapshot(200)
            if change=='pause': e.controls(paused=True)
            elif change=='revoke': e.controls(consent_active=False)
            else: e.push(dict(turn_id='c2',speaker='CHILD',text='A changed idea.',start_ms=200,end_ms=210))
            candidate=e.prepare_snapshot(snapshot)
            self.assertIsNotNone(candidate['error'])
            self.assertEqual(e.reasoner.snapshots,[])

    def test_short_final_burst_is_coalesced_without_periodic_advice(self):
        e=self.engine(); jobs=CoachingJobs(e,quiet_ms=120)
        try:
            jobs.submit(200)
            self.assertIsNone(jobs.future)
            e.push(dict(turn_id='c2',speaker='CHILD',text='Wait, there is an exception.',start_ms=200,end_ms=250))
            jobs.submit(250); jobs.pump(369)
            self.assertIsNone(jobs.future)
            jobs.pump(370)
            jobs.future.result(timeout=1); jobs.pump(371)
            self.assertEqual(len(e.reasoner.snapshots),1)
            self.assertEqual(e.reasoner.snapshots[0]['session_evidence'][-1]['turn_id'],'c2')
            jobs.pump(1000)
            self.assertEqual(len(e.reasoner.snapshots),1)
        finally: jobs.close()

    def test_async_lookup_to_validated_http_card_and_unchanged_delta(self):
        class Search:
            def search(self,q): return dict(review_status='PROVIDER_CITED_SOURCE',notes=[NOTE])
        def build(s):
            tid=s['latest_turn']['turn_id']; r=output(s)
            if not s['knowledge_context']['notes']:
                r['knowledge_request']=dict(question='Why do shadows change length?',evidence_turn_ids=[tid],time_sensitive=False)
            else:
                r['guidance']=dict(message='Try moving the lamp higher. What changes about the shadow?',
                                  evidence_turn_ids=[tid],confidence='MEDIUM')
            return r
        fixture=LiveFixture(build,Search())
        fixture.mode='REAL_LLM'  # Select production async jobs; no external calls in this test.
        app=Rehearsal(reasoner=fixture)
        server=create_server('127.0.0.1',0,'fixture-key',app)
        thread=Thread(target=lambda:server.serve_forever(poll_interval=.02),daemon=True); thread.start()
        def post(path,value):
            req=Request(f'http://127.0.0.1:{server.server_port}{path}',data=json.dumps(value).encode(),
                        headers={'Content-Type':'application/json','X-Agora-Key':'fixture-key'})
            with urlopen(req,timeout=2) as response: return json.load(response)
        try:
            sid=post('/start',dict(adult_script_consent=True,input_kind='SYNTHETIC_TEXT'))['session_id']
            post('/events',event(sid,event_type='TRANSCRIPT_FINAL',speaker='CHILD',role_source='MANUAL_INPUT',
                                 text='Why is my shadow longer now?'))
            deadline=monotonic()+2
            while monotonic()<deadline:
                view=post('/session/view',dict(session_id=sid))
                if view['presentation'].get('card'): break
                sleep(.01)
            card=view['presentation']['card']
            self.assertIn('lamp higher',card['guidance']['message'])
            self.assertEqual(app.engine.research.auto_calls,1)
            self.assertEqual(len(fixture.snapshots),2)
            self.assertTrue(post('/guidance/rendered',dict(session_id=sid,display_id=card['display_id']))['acknowledged'])
            delta=post('/session/view',dict(session_id=sid,since_revision=view['presentation']['revision']))
            self.assertEqual(delta['presentation'],dict(revision=view['presentation']['revision'],unchanged=True))
        finally:
            if app.coaching_jobs: app.coaching_jobs.close()
            server.shutdown(); server.server_close(); thread.join(timeout=2)


@patch.dict(os.environ,{'OPENAI_API_KEY':'fixture-not-sent'})
class StreamingAdapterTests(unittest.TestCase):
    def test_already_inactive_known_retirement_is_observable_noop_not_foreign_authority(self):
        snapshot=ConversationState('retire').snapshot(0)
        snapshot.update(active_guidance=dict(display_id='current'),guidance_history=[dict(display_id='withdrawn')])
        r=GuidedReasoner(allow_paid_api=True,enable_search=False,feedback_enabled=False)
        value={**empty_live_guidance(snapshot),'retire_display_id':'withdrawn','speaker_assignments':[]}
        with patch.object(r.provider,'reason',return_value=value): result=r.reason(snapshot)
        self.assertIsNone(result['retire_display_id'])
        self.assertEqual(r.ignored_inactive_retirement_count,1)
        self.assertEqual(snapshot['active_guidance']['display_id'],'current')
        validate_guidance(result,snapshot)
        with patch.object(r.provider,'reason',return_value={**value,'retire_display_id':'foreign'}): result=r.reason(snapshot)
        self.assertEqual(r.ignored_inactive_retirement_count,0)
        with self.assertRaisesRegex(ValueError,'INVALID_CARD_RETIREMENT'): validate_guidance(result,snapshot)

    def test_streamed_json_waits_for_completed_event_and_records_first_delta(self):
        snapshot=ConversationState('stream').snapshot(0)
        value={**empty_live_guidance(snapshot),'speaker_assignments':[]}
        events=[dict(type='response.created'),dict(type='response.output_text.delta',delta='{"guidance":'),
            dict(type='response.completed',response=dict(status='completed',model='fixture',usage={},
                output=[dict(content=[dict(type='output_text',text=json.dumps(value))])]))]
        class Response(BytesIO):
            headers={'Content-Type':'text/event-stream'}
        data=b''.join(b'data: '+json.dumps(e).encode()+b'\n\n' for e in events)
        r=GuidedReasoner(allow_paid_api=True,enable_search=False,feedback_enabled=False)
        with patch('src.ede.reasoner.urlopen',return_value=Response(data)) as request:
            self.assertIsNone(r.reason(snapshot)['guidance'])
        self.assertTrue(json.loads(request.call_args.args[0].data)['stream'])
        self.assertIn('first_delta_ms',r.provider.telemetry[0])
        self.assertEqual(r.provider.telemetry[0]['transport'],'RESPONSES_SSE')

    def test_truncated_failed_or_oversized_stream_never_becomes_guidance(self):
        samples=[b'data: {"type":"response.output_text.delta","delta":"{\\"guidance\\":null}"}\n\n',
                 b'data: {"type":"response.failed","response":{"status":"failed"}}\n\n']
        for raw in samples:
            with self.assertRaises(ValueError): completed_response(BytesIO(raw),{},monotonic())
        with self.assertRaises(ValueError): completed_response(BytesIO(b'data: '+b'x'*200),{},monotonic(),max_bytes=100)

    def test_stream_credit_error_keeps_only_machine_codes(self):
        detail = dict(code='credit_balance_exhausted', type='insufficient_quota', message='private words')
        for event in (dict(type='error', error=detail), dict(type='response.failed', response=dict(error=detail))):
            telemetry = {}
            raw = ('data: ' + json.dumps(event) + '\n\n').encode()
            with self.assertRaises(ValueError):
                completed_response(BytesIO(raw), telemetry, monotonic())
            self.assertEqual(telemetry['provider_error_code'], 'credit_balance_exhausted')
            self.assertEqual(telemetry['provider_error_type'], 'insufficient_quota')
            self.assertNotIn('private words', json.dumps(telemetry))

    def test_web_lookup_sends_only_question_and_requires_public_native_citation(self):
        answer='A short factual answer.'
        payload=dict(status='completed',output=[dict(content=[dict(type='output_text',text=answer,
            annotations=[dict(type='url_citation',url='https://example.org/fact',title='Primary source',start_index=0,end_index=len(answer)),
                         dict(type='url_citation',url='https://127.0.0.1/private',title='Not public',start_index=0,end_index=3)])])])
        r=OpenAIWebSearch(allow_paid_api=True)
        with patch('src.ede.web_search.urlopen',return_value=BytesIO(json.dumps(payload).encode())) as request:
            result=r.search('Why does the Moon change its apparent shape?')
        body=json.loads(request.call_args.args[0].data)
        self.assertIsInstance(body['input'],str)
        self.assertNotIn('session_evidence',body)
        self.assertEqual(body['max_tool_calls'],1)
        self.assertEqual(len(result['notes']),1)
        self.assertEqual(result['review_status'],'PROVIDER_CITED_SOURCE')
