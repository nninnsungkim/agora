"""Observe the actual scheduler and Edge on the six published reading turns."""
import argparse
import json
from pathlib import Path
from threading import Lock
from time import time
from unittest.mock import patch

from . import authentic, delivery, returning_glance_book
from .parent_child_sources import protocol
from .returning_glance_fresh import LOCAL, PUBLIC, digest
from .review_evidence import durable_dump
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from src.inquiry_routes import with_inquiry_routes


def replay(paid):
    from playwright.sync_api import sync_playwright
    case=returning_glance_book.load_case()
    turns=case['turns']
    rows=[dict(original_turn_number=i,role=t['role'],text=t['text']) for i,t in enumerate(turns,1)]
    topic='Reading a book about trees'
    config=protocol('book-stream',topic,rows,{'PARENT':'PARENT','CHILD':'CHILD'},returning_glance_book.SOURCE,
        dict(url=case['source'],citation=', '.join(case['attribution']),license_url=case['license_url']),
        'A mother and child are reading a book about trees.')
    assert config['source_duration_ms']==case['end_ms']
    config.update(trial_window_ms=case['end_ms'],capture_window_ms=case['end_ms']+20_000,
        screen_samples_ms=[8000,20_000,case['end_ms']],preserve_runtime_settings=True,
        session_brief=with_inquiry_routes(dict(title=topic,language='en')))
    output=LOCAL/('book-edge' if paid else 'book-edge-offline')
    output.mkdir(exist_ok=False,parents=True)
    ledger=LOCAL/'ledger.json'
    options=dict(allow_paid_api=True,enable_search=False,max_calls=2,model='gpt-6.1-terra',reasoning_effort='low')
    if paid:
        first=json.loads(ledger.read_bytes())
        if len(first)!=10 or sum(r['case']=='book' for r in first)!=2 or any(r['status']!='RESPONSE' for r in first):
            raise RuntimeError('Prior ten reservations must be complete, including exactly two book requests.')
        reasoner=GuidedReasoner(**options)
    else:
        with patch('src.ede.guided_reasoner.OpenAIReasoner',authentic.PublishedFixtureProvider):
            reasoner=GuidedReasoner(**options)
    original=reasoner.provider
    capture=delivery.Capture(original); capture.request_limit=2
    reasoner.provider=capture
    if paid:
        send=original.request
        lock=Lock()
        def dispatch(value,**opts):
            task=opts.get('task')
            with lock:
                journal=json.loads(ledger.read_bytes())
                if len(journal)>=12 or sum(r['case']=='book' for r in journal)>=4:
                    raise ProviderError('CALL_BUDGET_EXHAUSTED')
                if task not in ('COACHING','DISCUSSION_SCOPE') or opts.get('photo') is not None:
                    raise ProviderError('Outside approved book text path')
                submitted=[e for name in ('session_evidence','previous_turns','new_turns')
                           for e in value.get(name,[])]
                permitted={f't{i}':t for i,t in enumerate(turns,1)}
                if not submitted or any(t['turn_id'] not in permitted or
                        t.get('text')!=permitted[t['turn_id']]['text'] for t in submitted):
                    raise ProviderError('Outside approved book text')
                elapsed=capture.clock()-capture.run['scheduled_opportunity_at_ms']
                if any(permitted[t['turn_id']]['at_ms']>elapsed+1 for t in submitted):
                    raise ProviderError('Submitted evidence has not occurred yet')
                number=len(journal)+1
                item=dict(attempt=number,case='book',cutoff='STREAM',task=task,submitted_ids=[t['turn_id'] for t in submitted],
                    input_sha256=digest(value), reserved_at=time(),status='RESERVED')
                journal.append(item); durable_dump(ledger,journal)
            try:
                answer=send(value,**opts)
                durable_dump(output/f'{number}-output.json',answer)
                status='RESPONSE'
                return answer
            except BaseException:
                status='FAILED_OR_INTERRUPTED_NO_RETRY'
                raise
            finally:
                with lock:
                    journal=json.loads(ledger.read_bytes())
                    journal[number-1].update(status=status,completed_at=time())
                    durable_dump(ledger,journal)
        original.request=dispatch
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(viewport=dict(width=1440,height=810))
            row=delivery.trial(config,'book',reasoner,capture,page,output,scheduler=authentic.transcript_schedule)
        finally:
            browser.close()
            if capture.run:
                durable_dump(output/'captured-run.json',capture.run)
    row.update(authentic.source_metadata(config))
    authentic.metrics(row)
    durable_dump(output/'run.json',row)
    summarize(row, case, output, paid)


def summarize(row, case, output, paid):
    turns=case['turns']
    finals=[t for t in row['events'] if t.get('event_type')=='TRANSCRIPT_FINAL']
    original_words=[(t['text'],t['role']) for t in turns]
    assert [(t['text'],t['speaker']) for t in finals]==original_words
    origin=row['scheduled_opportunity_at_ms']
    for request in row['requests']:
        packet=request['input']
        actual={t['turn_id']:t for t in finals}
        for collection in ('session_evidence','previous_turns','new_turns'):
            assert all(actual[t['turn_id']]['received_at_ms'] <= request['started_at_ms']+1
                       for t in packet.get(collection,[]))
    def relative(at_ms):
        return at_ms-origin if at_ms is not None else None

    result=dict(mode='FRESH_MODEL_EDGE' if paid else 'AUTHORED_OUTPUT_INPUT_AND_EDGE_CHECK',
        duration_ms=case['end_ms'],source_duration_measured=False,origin_ms=origin,
        real_scheduler=True, role_source='Published role labels', mic=False, search=False, paid=paid,
        source=case['source'], source_sha256=case['source_sha256'], full_source_exact=True, zero_future_final_leak=True,
        actual_finals=[dict(id=f"b{i}",at_ms=t['received_at_ms']-origin) for i,t in enumerate(finals,1)],
        decisions=[dict(task=r['task'],at_ms=r['started_at_ms']-origin,until_ms=r['completed_at_ms']-origin,
            error=r.get('error'), latest=(r['input'] or {}).get('latest_turn_id'),
            output_text=(((r.get('output') or {}).get('guidance') or {}).get('message'))) for r in row['requests']],
        cards=row['delivery_metrics'], protected_runtime_settings=row['runtime_settings'],
        governor_decisions=[dict(at_ms=relative(d['decided_at_ms']),decision=d['decision'],reasons=d['reason_codes'])
                            for d in row['decisions']],
        scope_checks=[dict(slot=s['slot_id'],trigger_turn_ids=c.get('new_turn_ids'),
            reasons=c.get('triggers'),started_ms=relative(c.get('check_started_at_ms')),
            finished_ms=relative(c.get('check_completed_at_ms')),status=c.get('status'),
            changed_at=c.get('changed_at_turn_id'),recap_at=c.get('recap_turn_id'),error=c.get('error'))
            for s in row['delivery_slots'] for c in s.get('scope_checks',[])],
        jobs_blocked_before_dispatch=[dict(task=b['task'],at_ms=relative(b['at_ms']),
            within_excerpt=relative(b['at_ms'])<=case['end_ms']) for b in row.get('budget_blocks',[])],
        genuine_wait_decisions=sum(d['decision']=='WAIT' for d in row['decisions']),
        budget_blocked_jobs=len(row.get('budget_blocks',[])), paint_clock_calibration_ms=row['clock_calibration'],
        screen_samples=[dict(at_ms=r['actual_offset_ms'],display_id=r['display_id']) for r in row.get('screen_samples',[])],
        parent_read=None, parent_use=None, disclosure='The production scheduler uses a 20-second target. The existing harness offsets the session clock by 20 seconds before feeding the first word. Relative times start with the excerpt. The two reserved requests restrict later work. Post-excerpt time is observation only.')
    for card in result['cards']:
        observed=next((d for d in row['dom'] if d['text']==card['message'] and d.get('frame_ms') is not None),None)
        card['actual_paint_at_ms']=None if not observed else round(observed['frame_ms']+row['clock_calibration']['offset_ms']-origin)
        card['within_excerpt']=None if card['actual_paint_at_ms'] is None else card['actual_paint_at_ms']<=case['end_ms']
    durable_dump(PUBLIC.with_name('book-continuous.json') if paid else output/'summary.json',result)
    print('Completed: finals',len(finals),'provider calls',len(row['requests']),'cards',len(result['cards']),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--allow-paid-api',action='store_true')
    mode.add_argument('--summarize-archive',action='store_true',help='Rebuild the public summary from the finished real run, offline.')
    args=parser.parse_args()
    if args.summarize_archive:
        output=LOCAL/'book-edge'
        summarize(json.loads((output/'run.json').read_bytes()),returning_glance_book.load_case(),output,True)
    else:
        replay(args.allow_paid_api)
