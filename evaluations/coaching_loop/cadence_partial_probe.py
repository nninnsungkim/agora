"""One-call browser probe using only an already-approved public source excerpt.

Three earlier real turns are preloaded with setup timestamps. The next three
real turns stream at their original relative intervals. No old cards or authored
model output. This is a focused transport check, not a complete session trial.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock

from src.ede.guided_reasoner import GuidedReasoner
from .authentic import transcript_schedule, metrics
from .delivery import trial
from .durable_guidance import audit_snapshot
from .review_evidence import JournalProvider, DurableCapture, durable_dump


def run(source_path,out,paid=False):
    if not paid:raise ValueError('Explicit paid execution flag required')
    case=json.loads(Path(source_path).read_text(encoding='utf-8'))
    if case['rights']['license']!='CC-BY-4.0' or not case['rights']['cleared_for_this_replay']:
        raise ValueError('Source not cleared')
    original=case['source_turns'];prior=[original[i-1] for i in (57,58,60)]
    live=[original[i-1] for i in (61,62,63)];start=live[0]['start_ms']
    protocol=deepcopy(case)
    protocol.update(id='completed-evidence-during-new-partial',
        prior_turns=[({'Tutor':'PARENT','Student':'CHILD'}[t['role']],t['text']) for t in prior],
        source_turns=[dict(t,start_ms=t['start_ms']-start,end_ms=t['end_ms']-start) for t in live],
        source_duration_ms=25000,trial_window_ms=26000,capture_window_ms=30000,
        screen_samples_ms=[10000,22000,25000],review_boundaries_not_sent_to_model=[],
        prior_source_turn_numbers=[57,58,60],live_source_turn_numbers=[61,62,63],
        setup_timestamps='PRELOADED_HISTORY_NOT_ORIGINAL_TIMING')
    protocol['context_note']+=' A focused diagnostic preloads three earlier source turns; their setup timestamps are artificial. No prior coaching is loaded.'
    out=Path(out);out.mkdir(parents=True,exist_ok=False);durable_dump(out/'protocol.json',protocol)
    reasoner=GuidedReasoner(allow_paid_api=True,max_calls=1,model='gpt-6.1-terra',reasoning_effort='low',
        enable_search=False,context_enabled=True,deep_nudges=False)
    audit=dict(mode='REAL_MODEL_PUBLISHED_TEXT_PARTIAL_PROBE',status='RUNNING',paid_calls=0,max_requests=1,
        request_log=[],runs=[],audio=False,search=False,retries=0,human_ratings=0,
        protected_hashes={str(p):sha256(p.read_bytes()).hexdigest() for p in Path('src').rglob('*')
                          if p.is_file() and p.suffix in ('.py','.js','.txt','.html')})
    lock=RLock()
    def save():
        with lock:
            audit['paid_calls']=len(audit['request_log']);durable_dump(out/'audit.json',audit_snapshot(audit))
    journal=JournalProvider(reasoner.provider,audit,save,1);journal.context=dict(case_id=protocol['id'],artifact_folder='.')
    capture=DurableCapture(journal,audit,save,1);reasoner.provider=capture
    def schedule(p,sid,anchor):
        rows=transcript_schedule(p,sid,anchor)
        for _,event in rows:event['turn_id']='t'+str(int(event['turn_id'][1:])+len(prior))
        return rows
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1050})
                row=trial(protocol,'authentic_replay',reasoner,capture,page,out,scheduler=schedule)
                metrics(row)
            finally:browser.close()
        audit['status']='COMPLETED'
    except BaseException:
        audit['status']='FAILED_NO_RETRY';raise
    finally:
        audit['protected_unchanged']=all(sha256(Path(k).read_bytes()).hexdigest()==v for k,v in audit['protected_hashes'].items())
        save()
        print(json.dumps(dict(status=audit['status'],paid_calls=audit['paid_calls'])),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',required=True,type=Path);parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--allow-paid-api',action='store_true')
    args=parser.parse_args();run(args.case,args.out,args.allow_paid_api)
