"""Published-dialogue replay through the unchanged coach and customer browser.

Published intervals or explicitly estimated replay intervals; partial-word
arrivals are estimated. Never an ASR test.
Raw input/output lives in ignored .local; aggregate reports can be exported.
"""
import argparse
import faulthandler
from copy import deepcopy
from hashlib import sha256
import json
import re
from pathlib import Path
from threading import RLock
from time import perf_counter_ns, sleep
from unittest.mock import patch

from src.ede.guided_reasoner import GuidedReasoner
from .delivery import trial, event
from .durable_guidance import audit_snapshot, FixtureProvider
from .review_evidence import JournalProvider, DurableCapture, durable_dump


DEFAULT_SOURCE_TAG = 'TUTORMOMENTS_PUBLISHED_TEXT_REPLAY'
DEFAULT_ROLES = {'Tutor': 'PARENT', 'Student': 'CHILD'}


class PublishedFixtureProvider(FixtureProvider):
    """Explicit lifecycle fixture for the current scope contract, not judgment."""
    def request(self, value, *, task, **options):
        if task == 'PRESESSION_PREPARATION':
            self.calls += 1
            return dict(investigations=[dict(distinction=f'Authored fixture distinction {i}',
                compare=f'Imagine authored comparison {i}.',leave_to_child='Choose what to test.',
                skip_when='Already considered.') for i in range(3)])
        if task == 'DISCUSSION_SCOPE':
            self.calls += 1
            return dict(state_version=value['state_version'],changed_at_turn_id=None,recap_turn_id=None)
        result = super().request(value,task=task,**options)
        if value.get('prepared_investigations'):
            result['prepared_investigation_id'] = None
        return result


def source_role(protocol, label):
    """Use published participant labels, not presumed age, pitch or turn order."""
    mapped = (protocol.get('role_mapping') or {}).get(label)
    if mapped in ('PARENT', 'CHILD', 'OTHER'):
        return mapped
    # Existing TutorMoments manifests describe the interface-slot mapping in
    # prose. Preserve those manifests and the legacy default unchanged.
    legacy = DEFAULT_ROLES.get(label)
    if legacy and (mapped is None or (isinstance(mapped, str) and mapped.startswith(legacy+' '))):
        return legacy
    raise ValueError('MISSING_OR_INVALID_SOURCE_ROLE_MAPPING')


def estimated_source_times(protocol):
    return protocol.get('source_timing') == 'NOT_PROVIDED_ESTIMATED_REPLAY'


def source_metadata(protocol):
    """Audit-only provenance, never teaching labels or future transcript input."""
    estimated = estimated_source_times(protocol)
    return dict(source=deepcopy(protocol.get('source', {})),
        role_mapping=deepcopy(protocol.get('role_mapping', DEFAULT_ROLES)),
        original_speaker_labels=list(dict.fromkeys(t['role'] for t in protocol['source_turns'])),
        timing_basis='REPLAY_ESTIMATE_EXPLICIT' if estimated else
            protocol.get('source_timing', 'PUBLISHED_SOURCE_INTERVALS'),
        word_arrivals='ESTIMATED', asr_test=False,
        source_duration_ms=None if estimated else protocol['source_duration_ms'],
        replay_duration_ms=protocol['source_duration_ms'],
        source_duration_status='NOT_ESTABLISHED_FROM_TRANSCRIPT' if estimated else 'PUBLISHED_SOURCE_INTERVALS',
        sample_scope=protocol.get('sample_scope', 'PUBLISHED_CONVERSATION'))


def transcript_schedule(protocol, sid, anchor):
    schedule=[]
    for i,turn in enumerate(protocol['source_turns'],1):
        start,end=turn['start_ms'],turn['end_ms']
        if not 0<=start<=end or not turn['text'].strip():
            raise ValueError('INVALID_SOURCE_INTERVAL')
        # Exact source substrings preserve fillers, punctuation and spacing;
        # interpolation changes delivery times only, never the transcript.
        words=list(re.finditer(r'\S+', turn['text']))
        role=source_role(protocol, turn['role'])
        prefixes=[] if start==end else [(start+round((end-start)*n/(len(words)+1)),
                         turn['text'][:words[n-1].end()]) for n in range(1,len(words)+1)]
        for revision,(at,text) in enumerate([*prefixes,(end,turn['text'])],1):
            partial=revision<=len(prefixes)
            payload=event(sid,f't{i}',role,text,anchor+start,anchor+at,
                          revision=revision,partial=partial)
            # SYNTHETIC_TEXT is the existing non-audio transport enum, not an
            # assertion that this published conversation was authored for us.
            payload.update(source=(protocol.get('source') or {}).get('tag', DEFAULT_SOURCE_TAG),
                timing_source='SERVER_ESTIMATE',asr_confidence=None,speaker_confidence=None,
                speaker_id=turn.get('speaker_id') or 'source-'+turn['role'].lower())
            schedule.append((anchor+at,payload))
    # Interleave overlapping source intervals; preserve each turn's revisions.
    return sorted(schedule,key=lambda row:row[0])


def metrics(row):
    anchor=row['scheduled_opportunity_at_ms']
    finals=[e for e in row['events'] if e.get('event_type')=='TRANSCRIPT_FINAL']
    results=[]
    for card in row['displays']:
        ack=card.get('rendered_at_ms')
        if ack is None:continue
        decision=next(d for d in row['decisions'] if d.get('display_id')==card['display_id'])
        version=decision.get('candidate_origin_state_version',decision.get('used_candidate_state_version'))
        request=next((q for q in row['requests'] if q['task']=='COACHING'
            and q['input']['state_version']==version
            and (q.get('output') or {}).get('guidance')==card['guidance']),None)
        if request is None:
            request=next((q for q in row['requests'] if q['task']=='COACHING'
                and (q.get('output') or {}).get('guidance')==card['guidance']),None)
        latest=(request or {}).get('input',{}).get('latest_turn_id')
        trigger=next((e for e in finals if e['turn_id']==latest and
            e.get('received_at_ms',float('inf'))<=request['started_at_ms']),None) if request else None
        dom=next((d for d in row['dom'] if d['text']==card['guidance']['message']
            and d['server_dom_ms']>=card['issued_at_ms']-3),None)
        results.append(dict(display_id=card['display_id'],at_s=round((ack-anchor)/1000,3),
            message=card['guidance']['message'],evidence_turn_ids=card['guidance']['evidence_turn_ids'],
            source_snapshot_latest_turn=latest,
            source_final_receipt_to_render_ms=ack-trigger['received_at_ms'] if trigger else None,
            source_turn_end_to_render_ms=ack-trigger['end_ms'] if trigger and
                row.get('timing_basis') != 'REPLAY_ESTIMATE_EXPLICIT' else None,
            estimated_replay_end_to_render_ms=ack-trigger['end_ms'] if trigger and
                row.get('timing_basis') == 'REPLAY_ESTIMATE_EXPLICIT' else None,
            request_to_render_ms=ack-request['started_at_ms'] if request else None,
            generation_ms=request['completed_at_ms']-request['started_at_ms'] if request else None,
            review_wait_ms=request['started_at_ms']-trigger['received_at_ms'] if trigger else None,
            dom_paint_observed=bool(dom and dom.get('frame_ms') is not None),
            new_finals_during_generation=sum(request['started_at_ms']<e['received_at_ms']<request['completed_at_ms']
                for e in finals if e.get('received_at_ms') is not None) if request else None,
            new_finals_before_display=sum(request['started_at_ms']<e['received_at_ms']<ack
                for e in finals if e.get('received_at_ms') is not None) if request else None))
    row['delivery_metrics']=results
    row['feed_max_lateness_ms']=max(f['sent_ms']-f['planned_ms'] for f in row['feed'])
    planned={f['event']['event_id']:f['planned_ms'] for f in row['feed']}
    arrival_lag=[e['received_at_ms']-planned[e['event_id']] for e in row['events']
        if e.get('event_id') in planned and e.get('received_at_ms') is not None]
    row['ingestion_max_lateness_ms']=max(arrival_lag) if arrival_lag else None
    row['transcript_events_during_requests']=sum(f['during_request'] for f in row['feed'])
    row['retained']=sum(e['action']=='RETAIN' for e in row['presentation_events'])


class HeldCoachingResponse:
    """Delay delivery after the provider has finished the original snapshot."""
    def __init__(self, provider, delay_ms, holds):
        self.provider = provider
        self.delay_ms = delay_ms
        self.holds = holds

    def __getattr__(self, name):
        return getattr(self.provider, name)

    def request(self, packet, **options):
        task = options.get('task')
        result = self.provider.request(packet, **options)
        if task == 'COACHING':
            started = perf_counter_ns()
            sleep(self.delay_ms / 1000)
            woken = perf_counter_ns()
            self.holds.append(dict(task=task, state_version=packet['state_version'],
                latest_turn_id=packet.get('latest_turn_id'), requested_ms=self.delay_ms,
                started_monotonic_ns=started, woken_monotonic_ns=woken))
        return result


def run(case_path,out,*,paid=False,fixture=False,max_requests=45,window=None,
        coaching_delay_ms=None, full_fixture=False, fixture_provider=PublishedFixtureProvider,
        trial_runner=None):
    if paid==fixture:raise ValueError('Choose real paid mode or explicitly authored fixture mode.')
    if coaching_delay_ms is not None and (type(coaching_delay_ms) is not int or not 0<=coaching_delay_ms<=8000):
        raise ValueError('COACHING_DELAY_MUST_BE_0_TO_8000_MS')
    case=json.loads(Path(case_path).read_text(encoding='utf-8'))
    if case['rights']['license']!='CC-BY-4.0' or not case['rights']['cleared_for_this_replay']:
        raise ValueError('SOURCE_NOT_CLEARED')
    short_diagnostic=(case.get('sample_scope')=='SHORT_PUBLISHED_EXCERPT_DIAGNOSTIC'
                      and estimated_source_times(case))
    if type(case['source_duration_ms']) is not int or case['source_duration_ms']<=0:
        raise ValueError('INVALID_REPLAY_DURATION')
    if case['source_duration_ms']<600000 and not short_diagnostic:
        raise ValueError('SOURCE_UNDER_TEN_MINUTES')
    if window:
        start,end=window
        if not 0<=start<end<=case['source_duration_ms']:raise ValueError('INVALID_FOCUSED_WINDOW')
        case['original_source_duration_ms']=case['source_duration_ms']
        case['focused_window_ms']=[start,end]
        case['source_turns']=[dict(t,start_ms=t['start_ms']-start,end_ms=t['end_ms']-start)
            for t in case['source_turns'] if start<=t['start_ms'] and t['end_ms']<=end]
        if not case['source_turns']:raise ValueError('EMPTY_FOCUSED_WINDOW')
        case['source_duration_ms']=end-start
        case['trial_window_ms']=end-start+30000
        case['capture_window_ms']=end-start+65000
        case['screen_samples_ms']=[20000,100000,end-start]
        case['review_boundaries_not_sent_to_model']=[]
        case['source']={**case['source'],'start_seconds':case['source']['start_seconds']+start/1000,
                        'end_seconds':case['source']['start_seconds']+end/1000}
        case['context_note']+=' This focused replay starts partway through the published excerpt; earlier conversation is unavailable.'
    if not 1<=max_requests<=50:raise ValueError('REQUEST_CAP_OUT_OF_RANGE')
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    protected={str(p):sha256(p.read_bytes()).hexdigest() for p in Path('src').rglob('*')
               if p.is_file() and p.suffix in ('.py','.js','.txt','.html')}
    durable_dump(out/'protocol.json',case)
    if fixture and not full_fixture:
        # Exercise an opening prefix at real speed. The complete source
        # schedule is checked offline and real replay always uses every turn.
        # Compressing a full 10-minute source 30x overloads the HTTP feeder and
        # is not a legitimate test of live-speed delivery.
        case['source_turns']=case['source_turns'][:8]
        fixture_end=case['source_turns'][-1]['end_ms']
        case['trial_window_ms']=fixture_end+20000
        case['capture_window_ms']=fixture_end+65000
        case['screen_samples_ms']=[fixture_end//2,fixture_end+10000]
    if coaching_delay_ms is not None:
        # Match the drain window across arms, regardless of the selected delay.
        case['capture_window_ms'] = max(case.get('capture_window_ms',0),case['trial_window_ms']+25000)
    options=dict(allow_paid_api=True,max_calls=max_requests,model='gpt-6.1-terra',
        reasoning_effort='low',enable_search=False,context_enabled=True,deep_nudges=False,
        review_interval_ms=15000)
    if fixture:
        with patch('src.ede.guided_reasoner.OpenAIReasoner',fixture_provider):reasoner=GuidedReasoner(**options)
    else:reasoner=GuidedReasoner(**options)
    source_tag=(case.get('source') or {}).get('tag',DEFAULT_SOURCE_TAG)
    real_mode=('REAL_MODEL_PUBLISHED_TUTORING_TEXT' if source_tag==DEFAULT_SOURCE_TAG else
               'REAL_MODEL_PUBLISHED_PARENT_CHILD_TEXT' if source_tag=='PUBLISHED_PARENT_CHILD_TEXT_REPLAY' else
               'REAL_MODEL_PUBLISHED_TRANSCRIPT_TEXT')
    audit=dict(mode='AUTHORED_OUTPUT_FIXTURE' if fixture else real_mode,
        status='RUNNING',max_requests=max_requests,paid_calls=0,request_log=[],runs=[],
        protected_hashes=protected,rights=case['rights'],
        model=reasoner.provider.model,reasoning_effort='low',audio=False,retries=0,search=False,
        human_ratings=0,learning_effect='NOT_MEASURED',**source_metadata(case))
    (out/'generation-prompt.txt').write_text(reasoner.provider.prompt,encoding='utf-8')
    save_lock=RLock()
    def save():
        with save_lock:
            audit['paid_calls']=0 if fixture else len(audit['request_log'])
            durable_dump(out/'audit.json',audit_snapshot(audit))
    journal=JournalProvider(reasoner.provider,audit,save,max_requests)
    journal.context=dict(case_id=case['id'],artifact_folder='.')
    provider = journal
    if coaching_delay_ms is not None:
        audit['coaching_delay_ms'] = coaching_delay_ms
        holds = audit['coaching_response_holds'] = []
        provider = HeldCoachingResponse(journal, coaching_delay_ms, holds)
    capture=DurableCapture(provider,audit,save,max_requests);reasoner.provider=capture
    from playwright.sync_api import sync_playwright
    save()
    trace=(out/'thread-diagnostics.txt').open('w',encoding='utf-8')
    faulthandler.dump_traceback_later(90,repeat=True,file=trace)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1050})
                errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                replay = trial_runner or trial
                row=replay(case,'authentic_replay',reasoner,capture,page,out,scheduler=transcript_schedule)
                row.update(source_metadata(case))
                metrics(row);row['browser_errors']=errors
            finally:browser.close()
        audit['status']='COMPLETED'
    except BaseException:
        audit['status']='FAILED_OR_INTERRUPTED_NO_RETRY';raise
    finally:
        faulthandler.cancel_dump_traceback_later();trace.close()
        if audit['runs'] and audit['runs'][0].get('events'):
            row=audit['runs'][0]
            row.update(source_metadata(case))
            if not row.get('delivery_metrics'):metrics(row)
            if row['feed_errors']:audit['status']='FAILED_SOURCE_FEED'
            if len(row['final_transcript'])!=len(case['source_turns']):audit['status']='INCOMPLETE_SOURCE_REPLAY'
            if row.get('server_errors'):audit['status']='COMPLETED_WITH_SERVER_ERROR'
        audit['provider_telemetry']=deepcopy(journal.provider.telemetry)
        audit['protected_unchanged']=all(sha256(Path(p).read_bytes()).hexdigest()==h for p,h in protected.items())
        save()
        print(json.dumps(dict(case=case['id'],status=audit['status'],paid_calls=audit['paid_calls'],
            rendered=len(audit['runs'][0].get('delivery_metrics',[])) if audit['runs'] else 0)),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',required=True,type=Path);parser.add_argument('--out',required=True,type=Path)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--fixture',action='store_true');group.add_argument('--allow-paid-api',action='store_true')
    parser.add_argument('--max-requests',type=int,default=45)
    parser.add_argument('--window',nargs=2,type=int,metavar=('START_MS','END_MS'))
    args=parser.parse_args();run(args.case,args.out,paid=args.allow_paid_api,fixture=args.fixture,max_requests=args.max_requests,window=args.window)
