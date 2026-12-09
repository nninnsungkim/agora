"""Contract/policy integration tests. Fixture messages are not model performance."""
from copy import deepcopy
from pathlib import Path
import json
import os
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from src.ede.contracts import empty_guidance, empty_live_guidance, validate_guidance
from tests.test_knowledge_guidance import source_context
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner, DisabledReasoner, GUIDED_SCHEMA
from src.ede.reasoner import ProviderError
from src.ede.state import ConversationState
from src.iphone_experiment import Rehearsal, create_server
from tests.test_guided_events import event


def message(snapshot, text='Your question about another village was followed by a new exception in their explanation.'):
    output = empty_guidance(snapshot)
    output['guidance'] = dict(message=text, evidence_turn_ids=[t['turn_id'] for t in snapshot['session_evidence']],
                              confidence='MEDIUM')
    return output


class Fixture:
    mode = 'GUIDANCE_FIXTURE_NOT_AI'
    contract = 'guidance.v1'
    def __init__(self, build=message):
        self.build, self.snapshots = build, []
    def reason(self, snapshot):
        self.snapshots.append(deepcopy(snapshot))
        return self.build(snapshot)


def engine(build=message):
    e = Engine(ConversationState('interaction'), Fixture(build))
    e.controls(consent_active=True)
    e.push(dict(turn_id='p1', speaker='PARENT', text='Would that work in another village?', start_ms=0, end_ms=100))
    e.push(dict(turn_id='c1', speaker='CHILD', text='Oh, only if they accept those coins too.', start_ms=100, end_ms=200))
    return e


def live_message(snapshot, text='Your question about another village was followed by a new exception in their explanation.'):
    return {**empty_live_guidance(snapshot), 'guidance':message(snapshot,text)['guidance']}


class UnifiedGuidanceTests(unittest.TestCase):
    @patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-not-sent'})
    def test_speaker_confirmations_pass_and_real_changes_withhold_old_role_guidance(self):
        snap = engine().state.snapshot(200)
        snap['session_evidence'][0]['speaker_id'] = 'a'
        snap['session_evidence'][1]['speaker_id'] = 'b'
        snap['speaker_hypotheses'] = dict(profiles=[dict(speaker_id='a'),dict(speaker_id='b')])
        output = live_message(snap)
        output['speaker_assignments'] = [dict(turn_id='p1',speaker_id='a',role='PARENT',confidence='HIGH')]
        reasoner = GuidedReasoner(allow_paid_api=True, feedback_enabled=False)
        with patch.object(reasoner.provider, 'reason', return_value=deepcopy(output)):
            result = reasoner.reason(snap)
        self.assertIsNotNone(result['guidance'])
        self.assertEqual(reasoner.speaker_assignments, [])
        self.assertEqual(reasoner.ignored_unchanged_assignment_count, 1)
        output['speaker_assignments'][0].update(speaker_id='b', role='CHILD')
        with patch.object(reasoner.provider, 'reason', return_value=deepcopy(output)):
            self.assertIsNone(reasoner.reason(snap)['guidance'])
        self.assertTrue(reasoner.guidance_withheld_for_attribution)
        self.assertEqual(len(reasoner.speaker_assignments), 1)
        self.assertEqual(reasoner.ignored_unchanged_assignment_count, 0)
        output['guidance'] = None
        with patch.object(reasoner.provider, 'reason', return_value=deepcopy(output)):
            self.assertIsNone(reasoner.reason(snap)['guidance'])
        self.assertFalse(reasoner.guidance_withheld_for_attribution)
        self.assertEqual(len(reasoner.speaker_assignments), 1)
        output['speaker_assignments'] = [
            dict(turn_id='p1',speaker_id='a',role='PARENT',confidence='HIGH'),
            dict(turn_id='c1',speaker_id='a',role='CHILD',confidence='HIGH')]
        with patch.object(reasoner.provider, 'reason', return_value=deepcopy(output)):
            with self.assertRaisesRegex(ValueError, 'CONFLICTING_SPEAKER_ROLES'):
                reasoner.reason(snap)

    def test_role_update_preserves_reviewed_text_but_does_not_review_unmeasured_audio(self):
        snap=engine().state.snapshot(200)
        snap['session_evidence'][0].update(input_kind='ADULT_AUDIO',asr_confidence=None,source='VOSK_LOCAL_STREAM_EN_US')
        with self.assertRaises(ValueError):
            validate_guidance(message(snap),snap)
        snap['session_evidence'][0].update(source='PARENT_CORRECTED_TRANSCRIPT',role_source='PROVIDER',
                                         transcript_status='CORRECTED')
        validate_guidance(message(snap),snap)
        self.assertTrue(Rehearsal().turn_view(snap['session_evidence'][0])['reliable'])

    def test_unconfigured_runtime_is_observable_and_does_not_use_rules(self):
        app=Rehearsal()
        sid=app.begin(True,'SYNTHETIC_TEXT')['session_id']
        result=app.ingest(sid,event(sid,event_type='TRANSCRIPT_FINAL',speaker='CHILD',
            role_source='MANUAL_INPUT',text='Can you help me?',asr_confidence=.99))
        self.assertEqual(result['diagnostics']['coach_mode'],'LLM_NOT_CONFIGURED')
        self.assertIsNone(result['guidance'])
        self.assertEqual(result['decision'],'WAIT')
        app.control(sid,'end')

    def test_one_natural_message_replaces_pedagogical_buckets(self):
        result = engine().decide(200)
        self.assertEqual(result['decision'], 'SHOW')
        self.assertIn('guidance', result)
        self.assertNotIn('proposals', result)
        self.assertNotIn('observations', result)
        self.assertEqual(set(result['guidance']), {'message','evidence_turn_ids','confidence'})

    def test_productive_reasoning_and_parent_question_can_receive_silence(self):
        e = engine(empty_guidance)
        self.assertEqual(e.decide(200)['decision'],'WAIT')
        e.push(dict(turn_id='p2', speaker='PARENT', text='What example would you try?', start_ms=200,end_ms=300))
        self.assertIsNone(e.decide(300)['guidance'])
        self.assertEqual(e.state.display_history, [])

    def test_guidance_history_and_full_interaction_are_preserved_across_snapshots(self):
        e = engine()
        first = e.decide(200)
        e.push(dict(turn_id='c2',speaker='CHILD',text='Maybe two villages could agree on a rule.',start_ms=200,end_ms=300))
        e.decide(300)
        snapshot = e.reasoner.snapshots[-1]
        self.assertEqual(len(snapshot['session_evidence']), 3)
        self.assertEqual(snapshot['guidance_history'][0]['guidance'], first['guidance'])
        self.assertEqual(e.state.decisions[-1]['reason_codes'], ['DUPLICATE_GUIDANCE'])

    def test_bad_evidence_wrong_version_and_old_categories_are_rejected(self):
        snap = engine().state.snapshot(200)
        for mutate in (
            lambda r: r['guidance'].update(evidence_turn_ids=['missing']),
            lambda r: r.update(state_version=-1),
            lambda r: r['guidance'].update(category='POSITIVE_FEEDBACK'),
            lambda r: r['guidance'].update(message='  '),
            lambda r: r['guidance'].update(evidence_turn_ids=['c1','c1']),
        ):
            output=message(snap)
            mutate(output)
            with self.assertRaises(ValueError):
                validate_guidance(output,snap)

    def test_asr_speaker_and_partial_safeguards(self):
        for controls in (dict(asr_reliability='INSUFFICIENT'), dict(child_is_speaking=True)):
            e=engine()
            e.controls(**controls)
            self.assertEqual(e.decide(200)['decision'],'DEFER')
        for role in ('UNKNOWN','OTHER'):
            e=engine(empty_guidance)
            e.push(dict(turn_id='guest',speaker=role,text='Yes',start_ms=200,end_ms=300))
            self.assertEqual(e.decide(300)['decision'],'DEFER')
        e=engine()
        e.push(dict(turn_id='partial',speaker='CHILD',text='But...',start_ms=200,end_ms=300,event_type='TRANSCRIPT_PARTIAL'))
        self.assertEqual(e.decide(300)['decision'],'DEFER')

    def test_knowledge_and_participation_guards_need_no_pedagogical_enum(self):
        def knowledge(s):
            r=message(s)
            r['safeguards']['requires_verified_knowledge']=True
            return r
        self.assertEqual(engine(knowledge).decide(200)['reason_codes'],['VERIFIED_KNOWLEDGE_NOT_CONNECTED'])
        def boundary(s):
            r=empty_guidance(s)
            r['safeguards']['participation_boundary_turn_ids']=['c1']
            return r
        self.assertEqual(engine(boundary).decide(200)['reason_codes'],['RESPECT_PARTICIPATION_BOUNDARY'])
        e=engine()
        e.controls(child_wants_stop=True)
        self.assertIsNone(e.decide(200,manual_request=True)['guidance'])

    def test_frequency_version_expiry_and_no_rule_fallback(self):
        e=engine(lambda s: message(s,f"Try example {s['now_ms']}"))
        for i in range(10):
            self.assertEqual(e.decide(200+i)['decision'],'SHOW')
        self.assertEqual(e.decide(211)['reason_codes'],['RATE_LIMIT_10_SETS_60S'])
        self.assertEqual(e.decide(212,manual_request=True)['decision'],'MANUAL_RESPONSE')
        candidate=e.prepare(213)
        e.push(dict(turn_id='new',speaker='CHILD',text='Actually, another rule.',start_ms=200,end_ms=214))
        self.assertEqual(e.commit(candidate,214)['reason_codes'],['STALE_STATE_INVALIDATED'])
        e=engine()
        self.assertEqual(e.commit(e.prepare(200),10201)['error'],'CANDIDATE_EXPIRED')
        def failure(s): raise ProviderError('PROVIDER_CONNECTION_ERROR')
        result=engine(failure).decide(200)
        self.assertEqual(result['decision'],'SUPPRESS')
        self.assertIsNone(result['guidance'])
        self.assertEqual(result['error'],'PROVIDER_CONNECTION_ERROR')

    def test_correction_withdraws_guidance_and_preserves_issued_history(self):
        e=engine()
        e.decide(200)
        e.push(dict(turn_id='c1',speaker='CHILD',text='No, I meant the same village.',start_ms=100,end_ms=200,
                    event_type='TRANSCRIPT_CORRECTED'))
        self.assertTrue(e.state.snapshot(200)['guidance_history'][0]['invalidated'])
        self.assertIsNone(e.state.active_card)


class UnifiedHTTPTests(unittest.TestCase):
    @patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-not-sent'})
    def test_combined_attribution_and_guidance_rejudges_after_versioned_roles(self):
        """Authored provider fixture; no actual model or acoustic accuracy claim."""
        reasoner = GuidedReasoner(allow_paid_api=True, feedback_enabled=False)
        app = Rehearsal(reasoner=reasoner)
        sid = app.begin(True, 'SYNTHETIC_TEXT')['session_id']
        seen = []
        for i,(role,text) in enumerate((('PARENT','Would that rule work somewhere else?'),
                                        ('CHILD','Only if they accepted it there too.'))):
            speaker_id = f'speaker-{i+1}'
            app.speakers.profiles[speaker_id] = dict(vector=None,role='OTHER',frames=0)
            app.engine.push(event(sid,event_id=f'e{i}',turn_id=f't{i}',event_type='TRANSCRIPT_FINAL',
                speaker='OTHER',speaker_id=speaker_id,role_source='PROVIDER',asr_confidence=.99,text=text))
        initial_version = app.engine.state.version
        def provider(snapshot):
            seen.append(deepcopy(snapshot))
            output = live_message(snapshot, 'fresh-role-fixture' if len(seen)>1 else 'old-role-fixture')
            output['speaker_assignments'] = [] if len(seen)>1 else [
                dict(turn_id=f't{i}',speaker_id=f'speaker-{i+1}',role=role,confidence='HIGH')
                for i,role in enumerate(('PARENT','CHILD'))]
            return output
        try:
            with patch.object(reasoner.provider,'reason',side_effect=provider):
                app.coaching_jobs.submit(app.now())
                deadline = monotonic()+2
                while monotonic()<deadline:
                    app.coaching_jobs.pump(app.now())
                    if len(app.engine.state.decisions)>=2:
                        break
                    sleep(.01)
            self.assertEqual(len(seen),2)
            self.assertGreater(seen[1]['state_version'],initial_version)
            self.assertEqual([t['speaker'] for t in seen[1]['session_evidence']],['PARENT','CHILD'])
            first,last = app.engine.state.decisions
            self.assertEqual(first['decision'],'SUPPRESS')
            self.assertEqual(first['reason_codes'],['STALE_STATE_INVALIDATED'])
            self.assertTrue(first['guidance_withheld_for_attribution'])
            self.assertEqual(last['decision'],'SHOW')
            self.assertEqual(app.engine.state.display_history[0]['guidance']['message'],'fresh-role-fixture')
        finally:
            app.control(sid,'end')

    @patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-not-sent'})
    def test_optional_reasoning_effort_is_sent_and_recorded(self):
        reasoner = GuidedReasoner(allow_paid_api=True, reasoning_effort='low', feedback_enabled=False)
        output = empty_live_guidance({'state_version':0})
        output['speaker_assignments'] = []
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self):
                return json.dumps(dict(status='completed',output=[dict(content=[
                    dict(type='output_text',text=json.dumps(output))])])).encode()
        with patch('src.ede.reasoner.urlopen',return_value=Response()) as request:
            reasoner.reason(ConversationState('effort-fixture').snapshot(0))
        self.assertEqual(json.loads(request.call_args.args[0].data)['reasoning'], {'effort':'low'})
        self.assertEqual(reasoner.provider.telemetry[0]['reasoning_effort'], 'low')

    @patch.dict(os.environ, {'OPENAI_API_KEY':'test-placeholder-never-sent'})
    def test_responses_adapter_async_server_and_guidance_json_end_to_end(self):
        """Actual adapter + HTTP, mocked upstream model. No paid API request."""
        captured=[]
        class Response:
            def __init__(self, value): self.value=value
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self): return json.dumps(self.value).encode()
        def fake_provider(request, **kwargs):
            body=json.loads(request.data)
            captured.append(body)
            snapshot=json.loads(body['input'])
            output=live_message(snapshot) if len(snapshot['session_evidence'])>1 else empty_live_guidance(snapshot)
            if output['guidance']:
                output['guidance']['message'] = 'Bank lending creates a deposit and a repayment obligation.'
                output['safeguards'].update(requires_verified_knowledge=True,knowledge_source_ids=['boe_bank_deposits'])
            output['speaker_assignments']=[]
            return Response(dict(status='completed', model='fixture-model', output=[dict(content=[
                dict(type='output_text',text=json.dumps(output))])]))
        reasoner=GuidedReasoner(allow_paid_api=True,model='fixture-model',enable_search=False,feedback_enabled=False)
        app=Rehearsal(reasoner=reasoner)
        server=create_server('127.0.0.1',0,'test-key',app)
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def post(path,payload):
            req=Request(f'http://127.0.0.1:{server.server_port}'+path,data=json.dumps(payload).encode(),
                        headers={'X-Agora-Key':'test-key','Content-Type':'application/json'})
            with urlopen(req,timeout=3) as response: return json.load(response)
        try:
            with patch('src.ede.reasoner.urlopen',side_effect=fake_provider):
                sid=post('/start',dict(adult_script_consent=True,input_kind='SYNTHETIC_TEXT'))['session_id']
                app.engine.state.knowledge_context = source_context()
                for i,(role,text) in enumerate((('PARENT','How can bank money be numbers?'),
                                              ('CHILD','Can they add numbers and make everyone rich?'))):
                    post('/events',event(sid,event_id=f'e{i}',turn_id=f't{i}',event_type='TRANSCRIPT_FINAL',
                        role_source='MANUAL_INPUT',speaker=role,text=text))
                    deadline=monotonic()+2
                    while monotonic()<deadline:
                        data=post('/diagnostics',dict(session_id=sid))
                        if data['last_decision'] and data['last_decision']['state_version']==data['state_version']:
                            break
                        sleep(.01)
                decision=data['last_decision']
                self.assertEqual(decision['decision'],'SHOW')
                self.assertEqual(set(decision['guidance']),{'message','evidence_turn_ids','confidence'})
                self.assertFalse(captured[0]['store'])
                self.assertEqual(captured[0]['text']['format']['schema'],GUIDED_SCHEMA)
                self.assertEqual(data['coach_mode'],'REAL_LLM')
                self.assertEqual(decision['knowledge_sources'][0]['source_id'],'boe_bank_deposits')
                self.assertEqual(data['retention']['external_provider'],'OPENAI_TEXT_ONLY')
                self.assertTrue(json.loads(captured[-1]['input'])['knowledge_context']['notes'])
                with urlopen(f'http://127.0.0.1:{server.server_port}/guidance-schema',timeout=3) as schema:
                    self.assertEqual(json.load(schema),GUIDED_SCHEMA)
                post('/control',dict(session_id=sid,action='end'))
        finally:
            if app.engine: app.control(app.engine.state.session_id,'end')
            server.shutdown(); server.server_close(); thread.join()
