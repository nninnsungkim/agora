"""Continuing speech and stable parent guidance in the actual browser UI.

Defaults to 12 separately authorized fictional-text requests, six per conversation.
An explicit --requests-per-case can reserve up to eight per case; it is not authorization.
No microphone, live search, private records, retries or injected model answers.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock
from time import sleep
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from .delivery import trial, analyze
from .review_evidence import JournalProvider, DurableCapture, durable_dump

CASES=Path(__file__).with_name('durable_guidance_cases.json')


def audit_snapshot(value):
    """Copy each live container before traversing concurrent feed/ACK updates."""
    if isinstance(value,dict):
        return {key:audit_snapshot(item) for key,item in value.copy().items()}
    if isinstance(value,list):
        return [audit_snapshot(item) for item in value.copy()]
    return value


class FixtureProvider:
    """A fast authored lifecycle test, never a model-quality result."""
    def __init__(self,**kw):
        self.calls=0;self.telemetry=[];self.max_output_tokens=2000
        self.prompt=Path(kw['prompt_path']).read_text(encoding='utf-8')
        self.output_schema=kw['output_schema'];self.model='AUTHORED_FIXTURE_NOT_AI'
    def request(self,value,*,task,**kw):
        self.calls+=1;sleep(.12)
        if task=='RELEVANCE_CHECK':
            return dict(state_version=value['state_version'],verdict='KEEP',
                evidence_turn_ids=[value['latest_turn_id']],reason='Authored mechanics check only.')
        r=empty_attentive_guidance(value);r['speaker_assignments']=[];r['guidance_change']=None
        tid=value['latest_turn_id'];active=value.get('active_display_id')
        history=value.get('guidance_history',[])
        changed=int(tid[1:])>=10
        if not history or changed and len(history)==1:
            r['guidance']=dict(message=('Try a different requirement.\n\nLet your child decide how to test whether the new idea meets it.' if changed
                else 'Choose something you could test.\n\nLet your child pick what changes and what stays the same.'),
                evidence_turn_ids=[tid],confidence='HIGH')
            r['learning_update']=dict(plan=dict(opportunity='Synthetic lifecycle probe.',
                intended_child_action='Choose what to investigate.',evidence_turn_ids=[tid]),review=None)
            if active:
                r['retire_display_id']=active
                r['guidance_change']=dict(relation='EXTENDS',evidence_turn_ids=[tid],
                    contribution='Authored extension of the same investigation; not a model judgment.',
                    advantage='Authored new investigation beyond the current help; not a model judgment.')
        elif active and (int(tid[1:])>=14 or 5<=int(tid[1:])<10):
            # Deliberately attempt a weaker replacement while words continue.
            # The declared relationship is a fixture, not semantic evaluation.
            r['guidance']=dict(message='Talk some more about the idea your child just mentioned.',
                evidence_turn_ids=[tid],confidence='HIGH')
            r['retire_display_id']=active
            r['guidance_change']=dict(relation='ALTERNATIVE',evidence_turn_ids=[tid],
                contribution='Authored recap leaves the previous investigation unresolved.',advantage=None)
            r['learning_update']=dict(plan=dict(opportunity='Authored recap candidate, intentionally held.',
                intended_child_action='Repeat an already proposed idea.',evidence_turn_ids=[tid]),review=None)
        return r


def run(out,*,paid=False,fixture=False,cases_path=CASES,requests_per_case=6):
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    protocol=json.loads(Path(cases_path).read_text(encoding='utf-8'))
    if not 1<=requests_per_case<=8 or len(protocol['cases'])!=2:
        raise ValueError('Use two cases and one to eight explicitly authorized requests per case.')
    max_requests=2*requests_per_case
    durable_dump(out/'protocol.json',protocol)
    if not (paid or fixture):return
    from playwright.sync_api import sync_playwright
    options=dict(allow_paid_api=True,max_calls=max_requests,model='gpt-6.1-terra',reasoning_effort='low',
        enable_search=False,context_enabled=True,deep_nudges=False,
        review_interval_ms=1500 if fixture else 15000)
    if fixture:
        with patch('src.ede.guided_reasoner.OpenAIReasoner',FixtureProvider):reasoner=GuidedReasoner(**options)
    else:reasoner=GuidedReasoner(**options)
    audit=dict(mode='AUTHORED_FIXTURE_NOT_MODEL_QUALITY' if fixture else 'REAL_MODEL_FICTIONAL_TEXT_BROWSER',
        status='RUNNING',model=reasoner.provider.model,reasoning_effort='low',
        max_requests=max_requests,requests_per_case=requests_per_case,paid_calls=0,request_log=[],runs=[],
        review_interval_ms=reasoner.review_interval_ms,audio=False,search=False,retries=0,
        reference_delivery=reasoner.reference_delivery,
        human_ratings=0,parent_reading='NOT_MEASURED',child_outcomes='NOT_MEASURED',
        protected_hashes={str(p):sha256(p.read_bytes()).hexdigest() for p in
            [Path('src/soniox_live.py'),Path('src/ede/governor.py'),Path('src/ede/presentation.py'),Path('src/ede/contracts.py')]})
    (out/'generation-prompt.txt').write_text(reasoner.provider.prompt,encoding='utf-8')
    save_lock=RLock()
    def save():
        with save_lock:
            audit['paid_calls']=0 if fixture else len(audit['request_log'])
            durable_dump(out/'audit.json',audit_snapshot(audit))
    journal=JournalProvider(reasoner.provider,audit,save,max_requests)
    capture=DurableCapture(journal,audit,save,requests_per_case);reasoner.provider=capture
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            for original in protocol['cases']:
                case=deepcopy(original)
                if fixture:
                    if case.get('opening'):
                        case['opening']=[[round(a/10),round(b/10),r,t] for a,b,r,t in case['opening']]
                    case['continuation']=[[round(a/10),round(b/10),r,t] for a,b,r,t in case['continuation']]
                    for k in ('trial_window_ms','capture_window_ms'):case[k]=round(case[k]/10)
                    case['capture_window_ms']+=6000  # Real browser ACK lease is not time-scaled.
                    case['screen_samples_ms']=[round(v/10) for v in case['screen_samples_ms']]
                folder=out/case['id'];folder.mkdir()
                journal.context=dict(case_id=case['id'],artifact_folder=case['id'])
                page=browser.new_page(viewport={'width':1440,'height':1050});errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                try:
                    row=trial(case,'durable_guidance',reasoner,capture,page,folder)
                    analyze(row);row['browser_errors']=errors
                    row['retained']=sum(e['action']=='RETAIN' for e in row['presentation_events'])
                    row['changes']=[e for e in row['presentation_events'] if e['action'] in ('REPLACE','CLEAR')]
                    print(json.dumps(dict(case=case['id'],requests=len(row['requests']),
                        rendered=len(row['delivery_metrics']),retained=row['retained'],status=row['status'])),flush=True)
                finally:save();page.close()
        except BaseException:
            audit['status']='FAILED_OR_INTERRUPTED_NO_RETRY';save();raise
        finally:browser.close()
    assert len(audit['request_log'])<=max_requests
    assert all(sha256(Path(p).read_bytes()).hexdigest()==h for p,h in audit['protected_hashes'].items())
    audit['provider_telemetry']=deepcopy(journal.provider.telemetry)
    if fixture:
        if not all(len(r['delivery_metrics'])>=2 and r['retained'] and any(
                d['reason_codes']==['UNRESOLVED_INSIGHT_RETAINED'] for d in r['decisions']) for r in audit['runs']):
            audit['status']='FAILED_FIXTURE_LIFECYCLE_ASSERTION';save()
            raise AssertionError('FIXTURE_LIFECYCLE_NOT_OBSERVED')
    audit['status']='COMPLETED';save()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--out',required=True,type=Path)
    modes=parser.add_mutually_exclusive_group();modes.add_argument('--fixture',action='store_true');modes.add_argument('--allow-paid-api',action='store_true')
    parser.add_argument('--cases',type=Path,default=CASES)
    parser.add_argument('--requests-per-case',type=int,default=6,choices=range(1,9))
    args=parser.parse_args();run(args.out,paid=args.allow_paid_api,fixture=args.fixture,
        cases_path=args.cases,requests_per_case=args.requests_per_case)
