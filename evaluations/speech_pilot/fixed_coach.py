"""Controlled live-coach comparison from recorded Soniox text and fixed roles.

No audio or new ASR/role inference. All coaching/scope outputs are fresh in paid
mode. --fixture is explicitly authored wiring evidence, never coaching quality.
"""
import argparse
from contextlib import ExitStack, closing
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from evaluations.coaching_loop.delivery import OBSERVER
from evaluations.speech_pilot.run import secret
from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import OpenAIReasoner, ProviderError
from src.family.repository import Repository
from src.family.service import FamilyService
from src.guided_events import EVENT_SCHEMA, validate_event
from src.iphone_experiment import create_server
from src.live_transcription import LiveTranscription
from src.soniox_live import SonioxLiveSpeech

ROOT=Path(__file__).resolve().parents[2]
SOURCE=ROOT/'reports/education-coach-20261118/classroom/actual-delivery-after/export.json'
SESSION_ID='f17ed145000000000000000000000001'
LOCAL_TOKEN='f17ed145000000000000000000000002'
IDLE_MIC="""
export class BrowserMicrophone {
 constructor(onBuffer){this.onBuffer=onBuffer;this.diagnostics={frames:0,context_sample_rate:16000};}
 async start(){}
 async stop(){}
}
"""


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def dump(path,value):
    temporary=Path(path).with_suffix('.tmp')
    with temporary.open('w',encoding='utf-8') as target:
        json.dump(value,target,ensure_ascii=False,indent=2)
        target.flush()
        os.fsync(target.fileno())
    temporary.replace(path)


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def protocol(source=SOURCE):
    data=read(source)
    roles={turn['speaker_id']:turn['speaker'] for turn in data['turns']}
    if set(roles.values())!={'PARENT','CHILD'}:
        raise ValueError('Expected the already observed educator/learner mapping')
    play=data['comparison_playback']
    playback_origin=play['start_browser_ms']+data['alignment']['offset_ms']
    sample_origin=play['sample_clock_origin_ms']
    events=[]
    previous={}
    for original in data['events']:
        if original.get('event_type') not in ('TRANSCRIPT_PARTIAL','TRANSCRIPT_FINAL','TRANSCRIPT_RETRACTED','TRANSCRIPT_CORRECTED'):
            continue
        event={key:deepcopy(original[key]) for key in EVENT_SCHEMA['properties']}
        event['session_id']=SESSION_ID
        event['speaker']=roles.get(event['speaker_id'],event['speaker'])
        if event['speaker_id'] in roles:
            event['role_source']='PROVIDER'
        for key in ('start_ms','end_ms'):
            event[key]-=sample_origin
        for word in event['word_timings']:
            word['start_ms']-=sample_origin
            word['end_ms']-=sample_origin
        validate_event(event,SESSION_ID,previous.get(event['turn_id']))
        previous[event['turn_id']]={**event,'transcript_status':
            {'TRANSCRIPT_PARTIAL':'PARTIAL','TRANSCRIPT_FINAL':'FINAL',
             'TRANSCRIPT_RETRACTED':'RETRACTED','TRANSCRIPT_CORRECTED':'CORRECTED'}[event['event_type']]}
        events.append(dict(at_ms=round(original['received_at_ms']-playback_origin,3),event=event))
    return dict(source_export=str(Path(source).relative_to(ROOT)),source_sha256=sha256(Path(source).read_bytes()).hexdigest(),
        source_duration_ms=145000,events=events,events_sha256=digest(events),frozen_roles=roles,
        roles_sha256=digest(roles),roles_available='Recorded role mapping supplied on each arriving event; no role-model requests.',
        coaching='Fresh model generation only; no old cards or preloaded transcript.',
        success=dict(minimum_useful_cards_per_arm=2,optimized_useful_cards_at_least_baseline=True,
            repeated_or_invalid_cards_do_not_count=True,lower_generation_and_wait_required=True,
            budget_block_or_role_drift_invalidates_comparison=True),
        limitations=['Fixed recorded ASR/role results, not an end-to-end audio recognition comparison.',
            'Each fresh coaching history can differ; this is a paired continuing-conversation trial, not identical model outputs.',
            'Useful-card assessment is a source-linked assistant review, not a human learning-effect measurement.'])


class FrozenCapture(LiveTranscription):
    """No audio is accepted: published provider events arrive through the harness."""
    def accept(self,audio):
        raise AssertionError('Frozen-result trial must not capture or transmit audio')
    def poll_events(self):
        return []
    def finish(self):
        return []
    def retract(self):
        return None


class FrozenSpeech(SonioxLiveSpeech):
    def __init__(self,roles):
        super().__init__(allow_paid_api=False,key='RECORDED_RESULTS_NO_NETWORK',audio_enabled=False)
        self.roles=roles
    def verify_retention(self):
        return self.readiness()
    def readiness(self):
        return dict(enabled=True,provider=self.mode,display_name='Recorded Soniox results',
            message='Evaluation-only fixed transcript; no microphone or STT request.',
            accuracy='NOT_MEASURED',actual_asr=False)
    def open_capture(self,session_id,stream_id,speaker,start_ms,speakers,**kwargs):
        for sid,role in self.roles.items():
            speakers.profiles[sid]=dict(vector=None,role=role,frames=0)
        return FrozenCapture(None,session_id,stream_id,speaker,start_ms,speakers)


class FixtureProvider:
    mode='EXPLICIT_AUTHORED_FIXTURE'
    supports_role_attribution=True
    def __init__(self):
        self.calls=0;self.max_calls=100;self.telemetry=[];self.max_output_tokens=2000
        self.prompt=(ROOT/'src/ede/paced_coaching_prompt.txt').read_text(encoding='utf-8')
    def check_connection(self):
        return dict(enabled=True,code='OFFLINE_FIXTURE',message='No paid model call.')
    def reason(self,packet):
        return self.request(packet,task='COACHING')
    def request(self,packet,*,task,**kwargs):
        self.calls+=1
        if task=='DISCUSSION_SCOPE':
            return dict(state_version=packet['state_version'],changed_at_turn_id=None,recap_turn_id=None)
        output=dict(empty_attentive_guidance(packet),speaker_assignments=[],guidance_change=None)
        child=[t for t in packet['session_evidence'] if t['speaker']=='CHILD' and t['transcription_evidence']['eligible']]
        if child:
            ids=[child[-1]['turn_id']]
            output['guidance']=dict(message='FIXTURE ONLY — transport card '+str(self.calls),evidence_turn_ids=ids,confidence='HIGH')
            output['learning_update']=dict(plan=dict(opportunity='Authored wiring check.',intended_child_action='Fixture action.',evidence_turn_ids=ids),review=None)
            active=packet.get('active_display_id')
            if active:
                output['retire_display_id']=active
                output['guidance_change']=dict(relation='EXTENDS',advantage='Fixture only.',contribution='Fixture only.',evidence_turn_ids=ids)
        return output


def legacy_jobs(path):
    spec=importlib.util.spec_from_file_location('src._fixed_comparison_baseline',path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CoachingJobs


def verify_inputs(fixed,exported,audit,anchor):
    """Check actual ingested payloads, not only the feeder's planned hashes."""
    supplied={row['event']['event_id']:row['event'] for row in fixed['events']}
    ingested=[]
    for original in exported['events']:
        if original.get('event_id') not in supplied:
            continue
        event={key:deepcopy(original[key]) for key in EVENT_SCHEMA['properties']}
        for key in ('start_ms','end_ms'):event[key]-=anchor
        for word in event['word_timings']:
            word['start_ms']-=anchor;word['end_ms']-=anchor
        if event!=supplied[event['event_id']]:
            raise ValueError('Fixed transcript changed during ingestion')
        ingested.append(event['event_id'])
    if ingested!=list(supplied):
        raise ValueError('Missing, duplicate or reordered fixed transcript events')
    finals={row['event']['turn_id']:row for row in fixed['events'] if row['event']['event_type']=='TRANSCRIPT_FINAL'}
    for request in audit['requests']:
        for turn in request['input'].get('session_evidence',[]):
            source=finals[turn['turn_id']]
            if anchor+source['at_ms']>request['at_ms']:
                raise ValueError('Future transcript leaked into model input')
            for key in ('text','speaker','speaker_id','transcript_version'):
                if turn[key]!=source['event'][key]:
                    raise ValueError('Model input differs from the fixed source')
    return dict(exact_event_count=len(ingested),future_text_leaks=0,
                events_sha256=fixed['events_sha256'],roles_sha256=fixed['roles_sha256'])


def run(arm,out,*,paid=False,fixture=False,speed=1,cap=24):
    if paid==fixture or (paid and speed!=1):
        raise ValueError('Choose real-time paid replay or explicitly labeled offline fixture.')
    from playwright.sync_api import sync_playwright,expect
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    folder=out/(('fixture-' if fixture else '')+arm)
    folder.mkdir(exist_ok=False)
    fixed=protocol()
    if (out/'protocol.json').exists():
        if read(out/'protocol.json')['events_sha256']!=fixed['events_sha256']:
            raise ValueError('The fixed transcript changed between conditions')
    else:
        dump(out/'protocol.json',fixed)
    dump(folder/'input-contract.json',{key:value for key,value in fixed.items() if key!='events'})
    budget_path=out/'request-budget.json'
    budget=read(budget_path) if paid else None
    if paid and (not budget or budget.get('approved_requests')!=48):
        raise ValueError('Explicit bounded cost authorization required before provider setup')
    baseline=ROOT/'.local/coach-queue-20261118/coaching_jobs.py'
    hashes=read(ROOT/'.local/coach-queue-20261118/before-hashes.json')
    if sha256(baseline.read_bytes()).hexdigest()!=hashes['src/coaching_jobs.py']:
        raise ValueError('Baseline code does not match the recorded original version')
    archived_baseline=out/'baseline_coaching_jobs.py'
    if not archived_baseline.exists():
        archived_baseline.write_bytes(baseline.read_bytes())
    if archived_baseline.read_bytes()!=baseline.read_bytes():
        raise ValueError('Archived comparison baseline changed')
    protected={path.relative_to(ROOT).as_posix():sha256(path.read_bytes()).hexdigest()
        for path in (ROOT/'src').rglob('*') if path.is_file() and path.suffix in ('.py','.txt')}
    audit=dict(mode='REAL_MODEL_FIXED_ASR_ROLES' if paid else 'AUTHORED_FIXTURE_NOT_MODEL',
        arm=arm,requests=[],feed=[],errors=[],status='RUNNING',protected=protected,
        variant=dict(reference_aliases=arm!='before',endpoint_batching=arm!='before',
            scheduler_sha256=hashes['src/coaching_jobs.py'] if arm=='before' else protected['src/coaching_jobs.py']))
    lock=Lock()
    def log_request(record):
        with (folder/'requests.jsonl').open('a',encoding='utf-8') as target:
            target.write(json.dumps(record,ensure_ascii=False)+'\n')
    with ExitStack() as stack:
        if arm=='before':
            stack.enter_context(patch('src.iphone_experiment.CoachingJobs',legacy_jobs(archived_baseline)))
        stack.enter_context(patch.object(OpenAIReasoner,'short_references',arm!='before'))
        if fixture:
            stack.enter_context(patch('src.ede.guided_reasoner.OpenAIReasoner',return_value=FixtureProvider()))
        else:
            os.environ['OPENAI_API_KEY']=secret('OPENAI_API_KEY')
        reasoner=GuidedReasoner(allow_paid_api=paid,max_calls=cap,context_enabled=True,enable_search=False)
        provider=reasoner.provider
        repository=stack.enter_context(closing(Repository('sqlite:///:memory:',initialize=True)))
        family=FamilyService(repository,'fixed-145-source',reasoner=reasoner,
            transcribe=FrozenSpeech(fixed['frozen_roles']),recording_test=True)
        stack.callback(family.close)
        app=family.rehearsal
        original_request=provider.request
        def request(packet,**options):
            if paid and provider.calls>=provider.max_calls:
                return original_request(packet,**options)
            task=options.get('task','COACHING')
            with lock:
                if paid:
                    if len(budget['attempts'])>=budget['approved_requests']:
                        raise ProviderError('FIXED_TEST_COST_LIMIT')
                    reservation=dict(attempt=len(budget['attempts'])+1,arm=arm,task=task,status='RESERVED_BEFORE_TRANSPORT')
                    budget['attempts'].append(reservation);dump(budget_path,budget)
                record=dict(task=task,at_ms=app.now(),input=deepcopy(packet),output=None)
                audit['requests'].append(record)
                log_request(dict(event='REQUEST_START',**record))
            try:
                record['transport_started_at_ms']=app.now()
                output=original_request(packet,**options)
                with lock:
                    record['output']=deepcopy(output)
                    if paid:reservation['status']='COMPLETED'
                return output
            except Exception as error:
                with lock:
                    record['error']=str(error)
                    if paid:reservation['status']='FAILED_COUNTS_AGAINST_LIMIT'
                raise
            finally:
                with lock:
                    record['end_ms']=app.now()
                    record['telemetry']=deepcopy(provider.telemetry[-1]) if provider.telemetry else None
                    if paid:dump(budget_path,budget)
                    log_request(dict(event='REQUEST_DONE',**{key:value for key,value in record.items() if key!='input'}))
        provider.request=request
        original_begin=app.begin_context
        def begin(payload):
            with patch('src.iphone_experiment.uuid4',return_value=SimpleNamespace(hex=SESSION_ID)):
                result=original_begin(payload)
            app.engine.state.context_note += (' This evaluation replays a public recorded lesson. '
                'Guidance is intended for the educator within that lesson; the replay operator is not a participant. '
                'Identify facilitation and learner roles from their actual interaction.')
            return result
        app.begin_context=begin
        def reject_role_change(candidate):
            audit.setdefault('role_change_attempts',[]).append(deepcopy(candidate.get('speaker_assignments')))
            raise ValueError('FROZEN_ROLE_RESULT_MUST_NOT_CHANGE')
        server=stack.enter_context(create_server('127.0.0.1',0,LOCAL_TOKEN,app))
        thread=Thread(target=server.serve_forever,kwargs={'poll_interval':.025},daemon=True)
        thread.start();stack.callback(thread.join,3);stack.callback(server.shutdown)
        playwright=stack.enter_context(sync_playwright())
        browser=playwright.chromium.launch(channel='msedge',headless=True)
        stack.callback(browser.close)
        page=browser.new_page(viewport={'width':1120,'height':800})
        page.on('pageerror',lambda error:audit['errors'].append(str(error)))
        source=(ROOT/'web/library-audio.js').read_text(encoding='utf-8').replace('export class BrowserMicrophone','class DeviceBrowserMicrophone')
        page.route('**/library-audio.js',lambda route:route.fulfill(body=source+IDLE_MIC,content_type='text/javascript'))
        page.goto(f'http://127.0.0.1:{server.server_port}/library?experience=1#local-key={LOCAL_TOKEN}')
        page.get_by_role('button',name='Just start talking',exact=True).click()
        page.locator('#recording-assent').check();page.locator('#recording-coach').check()
        page.get_by_role('button',name='Start recording',exact=True).click()
        expect(page.locator('#recording-indicator')).to_have_text('Recording',timeout=30000)
        app.coaching_jobs.on_candidate=reject_role_change
        app.started=monotonic()-1
        epoch=monotonic();anchor=1000
        app.now=lambda:round(anchor+(monotonic()-epoch)*1000*speed)
        page.evaluate(OBSERVER)
        stop=Event()
        stack.callback(stop.set)
        def feed():
            try:
                for item in fixed['events']:
                    planned=anchor+item['at_ms']
                    while app.now()<planned:
                        if stop.wait(.001):return
                    event=deepcopy(item['event'])
                    for key in ('start_ms','end_ms'):event[key]+=anchor
                    for word in event['word_timings']:
                        word['start_ms']+=anchor;word['end_ms']+=anchor
                    with server.request_lock:
                        app.live.last_activity=monotonic()
                        before=app.now();app.stream_update(SESSION_ID,event)
                        with lock:
                            audit['feed'].append(dict(planned_ms=planned,received_at_ms=before,
                                event_id=event['event_id'],event_digest=digest(item['event'])))
            except Exception as error:
                audit['errors'].append(type(error).__name__+': '+str(error))
        feeder=Thread(target=feed,daemon=True);feeder.start()
        stack.callback(feeder.join,2)
        end=anchor+max(145000,fixed['events'][-1]['at_ms'])+20000
        seen=set()
        try:
            while app.now()<end:
                page.wait_for_timeout(40)
                for index,record in enumerate(page.evaluate('window.deliveryDom')):
                    if record.get('frame_ms') is not None and index not in seen:
                        page.screenshot(path=str(folder/f'card-{index+1}.png'));seen.add(index)
                if audit['errors']:raise RuntimeError(audit['errors'][-1])
            feeder.join(2)
            if feeder.is_alive():raise TimeoutError('Fixed transcript feed did not complete')
            page.get_by_role('button',name='Stop recording',exact=True).click()
            expect(page.locator('#recording-indicator')).to_have_text('Stopped',timeout=25000)
            calibration=[]
            for _ in range(5):
                before=app.now();browser_ms=page.evaluate('performance.now()');after=app.now()
                calibration.append(dict(rtt_ms=after-before,offset_ms=(before+after)/2-browser_ms*speed))
            alignment=min(calibration,key=lambda row:row['rtt_ms'])
            exported=app.export_recording(SESSION_ID)
            exported.update(frozen_asr_and_roles=True,actual_asr=False,actual_model=paid,
                source_events_sha256=fixed['events_sha256'],frozen_roles_sha256=fixed['roles_sha256'],
                replay_anchor_ms=anchor,clock_rate=speed,alignment=alignment,
                frame_observations=page.evaluate('window.deliveryDom'),
                visibility=page.evaluate('window.deliveryVisibility'))
            dump(folder/'export.json',exported)
            assert len(audit['feed'])==len(fixed['events'])
            for turn in exported['turns']:
                assert turn['speaker']==fixed['frozen_roles'][turn['speaker_id']]
            assert not any(row['task']=='SPEAKER_ATTRIBUTION' for row in audit['requests'])
            audit['input_verification']=verify_inputs(fixed,exported,audit,anchor)
            assert not audit.get('role_change_attempts')
            audit['status']='COMPLETED'
        finally:
            stop.set();feeder.join(2)
            audit['protected_unchanged']=all(sha256((ROOT/name).read_bytes()).hexdigest()==value for name,value in protected.items())
            with lock:dump(folder/'audit.json',audit)
        print(json.dumps(dict(arm=arm,mode=audit['mode'],status=audit['status'],
            requests=len(audit['requests']),actual_calls=provider.calls if paid else 0,
            displayed=len(exported['coaching']['displays']),errors=audit['errors'])),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('arm',choices=('before','after'))
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--allow-paid-api',action='store_true')
    parser.add_argument('--fixture',action='store_true')
    parser.add_argument('--speed',type=float,default=1)
    args=parser.parse_args()
    run(args.arm,args.out,paid=args.allow_paid_api,fixture=args.fixture,speed=args.speed)
