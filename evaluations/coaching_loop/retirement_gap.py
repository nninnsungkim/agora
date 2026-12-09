"""Real model + actual browser: removal without a successor on authored input.

Reuses the existing replay, provider journal and browser observer. No mock mode,
archived output, forced null, control change or production modification.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock

from src.ede.guided_reasoner import GuidedReasoner
from .authentic import metrics
from .delivery import trial, transcript_schedule
from .durable_guidance import audit_snapshot
from .review_evidence import DurableCapture, JournalProvider, durable_dump

CASE=Path(__file__).with_suffix('.json')


def prepared_protocol():
    case=json.loads(CASE.read_text(encoding='utf-8'))
    case['source_turns']=[dict(start_ms=a,end_ms=b,role=r.title(),text=t)
        for a,b,r,t in [*case['opening'],*case['continuation']]]
    case['source']=dict(kind=case['input_kind'],path=str(CASE),recorded_conversation=False)
    return case


def run(out,max_requests):
    if not 1<=max_requests<=8:raise ValueError('Use the announced maximum of8 requests.')
    case=prepared_protocol();out=Path(out);out.mkdir(parents=True,exist_ok=False)
    protected={str(p):sha256(p.read_bytes()).hexdigest() for p in Path('src').rglob('*')
        if p.is_file() and p.suffix in ('.py','.js','.txt','.html')}
    reasoner=GuidedReasoner(allow_paid_api=True,max_calls=max_requests,model='gpt-6.1-terra',
        reasoning_effort='low',enable_search=False,context_enabled=True,deep_nudges=False,
        review_interval_ms=15000)
    audit=dict(mode='REAL_MODEL_BROWSER_AUTHORED_INPUT',status='RUNNING',paid_calls=0,
        max_requests=max_requests,request_log=[],runs=[],model=reasoner.provider.model,
        reasoning_effort='low',source=case['source'],protected_hashes=protected,
        audio=False,search=False,retries=0,archived_outputs=False,forced_outputs=False,
        control_changes=False,human_ratings=0,learning_effect='NOT_MEASURED')
    durable_dump(out/'protocol.json',case)
    (out/'generation-prompt.txt').write_text(reasoner.provider.prompt,encoding='utf-8')
    lock=RLock()
    def save():
        with lock:
            audit['paid_calls']=len(audit['request_log'])
            durable_dump(out/'audit.json',audit_snapshot(audit))
    journal=JournalProvider(reasoner.provider,audit,save,max_requests)
    journal.context=dict(case_id=case['id'],artifact_folder='.')
    capture=DurableCapture(journal,audit,save,max_requests);reasoner.provider=capture
    from playwright.sync_api import sync_playwright
    save()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1050})
                errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                row=trial(case,'retirement_gap',reasoner,capture,page,out,scheduler=transcript_schedule)
                metrics(row);row['browser_errors']=errors
            finally:browser.close()
        audit['status']='COMPLETED'
    except BaseException:
        audit['status']='FAILED_OR_INTERRUPTED_NO_RETRY';raise
    finally:
        if audit['runs'] and audit['runs'][0].get('events'):
            row=audit['runs'][0]
            if not row.get('delivery_metrics'):metrics(row)
            if row.get('feed_errors'):audit['status']='FAILED_SOURCE_FEED'
            if len(row.get('final_transcript',[]))!=len(case['source_turns']):audit['status']='INCOMPLETE_SOURCE_REPLAY'
        audit['provider_telemetry']=deepcopy(journal.provider.telemetry)
        audit['protected_unchanged']=all(sha256(Path(p).read_bytes()).hexdigest()==h for p,h in protected.items())
        save()
        print(json.dumps(dict(status=audit['status'],paid_calls=audit['paid_calls'],
            rendered=len(audit['runs'][0].get('delivery_metrics',[])) if audit['runs'] else 0)),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',required=True,type=Path)
    p.add_argument('--max-requests',type=int,default=8)
    p.add_argument('--allow-paid-api',required=True,action='store_true')
    args=p.parse_args();run(args.out,args.max_requests)
