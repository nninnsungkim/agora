"""Same-clock school lunch replay in the existing Guided parent screen.

Run once per frozen runtime in separate processes. Raw text and responses belong in
ignored .local. A paid run requires a source-specific, per-arm allowance.
"""
import argparse
import gzip
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from . import delivery
from .authentic import PublishedFixtureProvider
from .lunch_source import SOURCE, lunch_case, lunch_schedule, tape_digest
from .review_evidence import JournalProvider, durable_dump
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError


class LunchCapture(delivery.Capture):
    """End a replay on provider failure instead of resubmitting a due slot."""
    failure = None

    def check_run(self):
        if self.failure:
            raise ProviderError(self.failure)

    def request(self, value, **options):
        self.check_run()
        try:
            return super().request(value, **options)
        except ProviderError as error:
            if str(error) != 'CALL_BUDGET_EXHAUSTED':
                self.failure = str(error)
            raise


# Observe every stack item, including ones below the fold; record which a parent
# could see without scrolling. Sample the live page again ten and thirty seconds
# after a frame. No click, scroll, model call or reconstruction for the samples.
STACK_OBSERVER = r"""() => {
 const history = window.lunchScreen = {transitions:[], glances:[]};
 const seen = new Set();
 const normalize = s => s.trim().replace(/\s+/g,' ');
 function visibleRows() {
   if (document.hidden) return [];
   const rows = [];
   for (const node of document.querySelectorAll('#coaching .stack-point .talking-point')) {
     const rect = node.getBoundingClientRect();
     if (node.closest('[hidden]') || !rect.width || !rect.height ||
         getComputedStyle(node).visibility !== 'visible') continue;
     const message = node.dataset.guidanceMessage;
     if (!message || normalize(message)!==normalize(node.innerText)) continue;
     let top=0,left=0,bottom=innerHeight,right=innerWidth;
     for(let a=node.parentElement;a;a=a.parentElement){
       const style=getComputedStyle(a),box=a.getBoundingClientRect();
       if(/(auto|scroll|clip|hidden)/.test(style.overflowY)){top=Math.max(top,box.top+a.clientTop);bottom=Math.min(bottom,box.top+a.clientTop+a.clientHeight);}
       if(/(auto|scroll|clip|hidden)/.test(style.overflowX)){left=Math.max(left,box.left+a.clientLeft);right=Math.min(right,box.left+a.clientLeft+a.clientWidth);}
     }
     rows.push({id:node.dataset.displayId,message,in_viewport:Math.min(bottom,rect.bottom)>Math.max(top,rect.top) &&
       Math.min(right,rect.right)>Math.max(left,rect.left),fully_in_viewport:rect.top>=top && rect.bottom<=bottom &&
       rect.left>=left && rect.right<=right});
   }
   return rows;
 }
 let last=null, pending=false;
 function inspect() {
   pending=false;
   const stack=visibleRows();
   const key=JSON.stringify(stack);
   if(key===last)return;
   last=key;
   const frame=performance.now();
   history.transitions.push({frame_ms:frame,stack});
   for (const {id} of stack) {
     if(seen.has(id))continue;
     seen.add(id);
     if(window.lunchPaintObserved)window.lunchPaintObserved();
     for (const delta of [10000,30000]) {
       setTimeout(()=>{history.glances.push({id,delta_ms:delta,at_ms:performance.now(),
         hidden:document.hidden,stack:visibleRows()})}, delta);
     }
   }
 }
 function queue(){
   if(!pending){pending=true;requestAnimationFrame(()=>requestAnimationFrame(inspect));}
 }
 new MutationObserver(queue).observe(document.querySelector('#coaching'),
    {subtree:true,childList:true,attributes:true,characterData:true});
 window.addEventListener('scroll',queue,{passive:true,capture:true});
 window.addEventListener('resize',queue);document.addEventListener('visibilitychange',queue);queue();
}"""


def stamped_runtime():
    root = Path(delivery.__file__).resolve().parents[2]
    protected = ['src/ede/governor.py', 'src/soniox_live.py', 'src/coaching_cadence.py']
    files = sorted(p for p in (root/'src').rglob('*') if p.suffix in {'.txt','.py'})
    return dict(root=str(root), files={str(p.relative_to(root)).replace('\\','/'):
                sha256(p.read_bytes()).hexdigest() for p in files},
                protected={f:sha256((root/f).read_bytes()).hexdigest() for f in protected})


def preserve_partial_screen(audit, page, browser_errors):
    """Save only frames and timers actually observed before a trial failed."""
    if page is None or 'screen' in audit:
        return
    audit['browser_errors_before_failure'] = list(browser_errors)
    try:
        screen = page.evaluate('window.lunchScreen')
        if isinstance(screen, dict) and all(isinstance(screen.get(k),list)
                                            for k in ('transitions','glances')):
            audit['screen'] = screen
            audit['partial_screen_before_close'] = True
    except Exception as error:
        # A dead page must not mask the original provider or transport failure.
        audit['partial_screen_capture_error'] = type(error).__name__


def real_cards(row, screen, source):
    anchor = row['scheduled_opportunity_at_ms']
    offset = row['clock_calibration']['offset_ms']
    finals = {e['turn_id']:e for e in row['events'] if e.get('event_type')=='TRANSCRIPT_FINAL'}
    source_by_id = {f"t{t['original_turn_number']}":t for t in source}
    def evidence(tid):
        s = source_by_id.get(tid,{})
        return {key:s.get(key) for key in ('speaker_role','source_word_anchor_ms','magazine_reading','text')} | {'id':tid}
    results=[]
    for card in row['displays']:
        did=card['display_id']
        message=card['guidance']['message']
        frames=[(v, item) for v in screen['transitions'] for item in v['stack']
                if item['id']==did and item['message']==message]
        if not frames: continue
        first,item=frames[0]
        frame=first['frame_ms']+offset
        ack=next((e['at_ms'] for e in row['presentation_events'] if
                  e.get('action')=='RENDER_CONFIRMED' and e.get('display_id')==did),None)
        basis=(card.get('reference_delivery') or {}).get('based_on_state_version',card.get('state_version'))
        matches=[q for q in row['requests'] if q['task']=='COACHING' and
                 ((q.get('output') or {}).get('guidance') or {}).get('message')==message
                 and q.get('completed_at_ms',float('inf')) <= card['issued_at_ms']+5]
        request=next((q for q in matches if q['input'].get('state_version')==basis),None)
        if request is None and len(matches)==1: request=matches[0]
        q=(request or {}).get('input',{})
        latest=finals.get(q.get('latest_turn_id'),{})
        glances=[]
        for dt in (10000,30000):
            obs=next((g for g in screen['glances'] if g['id']==did and g['delta_ms']==dt),None)
            if obs is None:
                glances.append(dict(delta_ms=dt,status='NOT_CAPTURED')); continue
            now=obs['at_ms']+offset
            own=next((v for v in obs['stack'] if v['id']==did),None)
            glances.append(dict(delta_ms=dt,video_s=round((now-anchor)/1000,3),
                timer_error_ms=round(now-frame-dt,1),status='HIDDEN_PAGE' if obs['hidden'] else
                'VISIBLE_IN_VIEWPORT' if own and own['in_viewport'] else
                'RENDERED_BELOW_FOLD' if own else 'NO_LONGER_DISPLAYED',
                displayed_ids=[v['id'] for v in obs['stack']],
                later_finals=[v['turn_id'] for v in finals.values() if
                              frame < v['received_at_ms'] <= now],
                human_reading='NOT_MEASURED',educational_value='UNRATED'))
        citations=[evidence(tid) for tid in card['guidance']['evidence_turn_ids']]
        results.append(dict(display_id=did, message=message,video_s=round((frame-anchor)/1000,3),
            within_episode=frame<=anchor+1_008_000, initially_in_viewport=item['in_viewport'],
            exact_model_generation=request is not None,browser_ack_ms=ack,
            ack_offset_s=round((ack-anchor)/1000,3) if ack is not None else None,
            from_final_receipt_ms=round(frame-latest['received_at_ms'],1) if latest else None,
            latest_at_generation=q.get('latest_turn_id'), evidence=citations,
            glances=glances))
    return results


def short_fixture(case):
    """Same source parser and event transport; compressed prefix for wiring only."""
    case=deepcopy(case)
    case['source_turns']=case['source_turns'][:8]
    for i,t in enumerate(case['source_turns']):
        t.update(start_ms=i*3000, end_ms=(i+1)*3000,release_ms=(i+1)*3000)
    case['source']['tape_sha256']=tape_digest(case['source_turns'])
    case.update(source_duration_ms=24000,trial_window_ms=56000,capture_window_ms=76000)
    return case


def run(source_path, out, condition, max_requests, paid, *, window=None, continuous=False):
    from playwright.sync_api import sync_playwright
    from evaluations.speech_pilot.run import secret
    out=out.resolve()
    if continuous and window: raise ValueError('One continuous session requires an empty history.')
    ceiling=768 if continuous else 80
    if not 1<=max_requests<=ceiling: raise ValueError(f'Expected 1–{ceiling} attempts in one arm')
    if '.local' not in out.parts: raise ValueError('Store source and raw responses in .local')
    case=lunch_case(source_path)
    runtime=stamped_runtime()
    if window:
        case=window.protocol(case, max_requests)
    if paid:
        os.environ['OPENAI_API_KEY']=secret('OPENAI_API_KEY')
    elif not window:
        case=short_fixture(case)
    # The audio-socket fixture expires during the opening music on this
    # final-only tape. Use the same text intake that parents can use in Guided.
    case.update(console_progress=True, transport='TEXT_HTTP')
    case['preserve_runtime_settings']=continuous
    if paid and not window:
        case.update(trial_window_ms=case['source_duration_ms']+31_000,
                    capture_window_ms=case['source_duration_ms']+100_000)
    out.mkdir(parents=True,exist_ok=False)
    durable_dump(out/'runtime.json',runtime)
    options=dict(allow_paid_api=True,max_calls=max_requests,model='gpt-6.1-terra',
                 reasoning_effort='low',enable_search=False,context_enabled=True,deep_nudges=False)
    if paid:
        reasoner=GuidedReasoner(**options)
    else:
        class Fixture(PublishedFixtureProvider):
            def request(self, value, *, task, **opts):
                res=super().request(value,task=task,**opts)
                if task=='COACHING':
                    res.pop('guidance_change',None)
                    res.pop('retire_display_id',None)
                    res['stack_updates']=[]
                return res
        with patch('src.ede.guided_reasoner.OpenAIReasoner',Fixture):
            reasoner=GuidedReasoner(**options)
    assert reasoner.delivery_interval_ms==20000 and reasoner.supports_guidance_stack
    audit=dict(arm=condition,paid=paid,request_log=[],status='RUNNING',cap=max_requests,
               model=reasoner.provider.model,requested_effort='low',tape_sha256=case['source']['tape_sha256'],
               audio=False, retries=0, search=False)
    def ledger():
        # Use the established JournalProvider lock/reserve-before-HTTP semantics.
        # Keep its synchronous write tiny even as the session packet grows.
        durable_dump(out/'request-budget.json',dict(arm=condition,paid=paid,cap=max_requests,
            attempts=[{k:r.get(k) for k in ('attempt_number','task','status','error',
              'dispatched_monotonic_ms','completed_monotonic_ms')} for r in audit['request_log']]))
    ledger()
    if continuous:
        from .lunch_full import ContinuousCapture
        from evaluations.speech_pilot.investigation_generation import RequestTelemetry
        reasoner.provider.telemetry=RequestTelemetry(reasoner.provider.telemetry)
    journal=JournalProvider(reasoner.provider,audit,ledger,max_requests)
    capture=(ContinuousCapture if continuous else window.capture if window else LunchCapture)(journal)
    capture.request_limit=max_requests
    reasoner.provider=capture
    merged=f"() => {{ ({delivery.OBSERVER})(); ({STACK_OBSERVER})(); }}"
    start=monotonic()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',headless=True)
            page=None
            errors=[]
            try:
                page=browser.new_page(viewport=dict(width=1440,height=1050))
                page.on('pageerror',lambda err:errors.append(str(err)))
                anchor_holder={}
                def schedule(case,sid,anchor):
                    anchor_holder['ms']=anchor
                    return (window.schedule if window else lunch_schedule)(case,sid,anchor)
                def await_last_glance():
                    if 'ms' in anchor_holder:
                        case['trial_window_ms']=max(case['trial_window_ms'],
                            capture.clock()-anchor_holder['ms']+30_500)
                page.expose_function('lunchPaintObserved',await_last_glance)
                last_checkpoint=0.
                def tick():
                    nonlocal last_checkpoint
                    capture.check_run()
                    if not continuous or monotonic()-last_checkpoint<4: return
                    last_checkpoint=monotonic()
                    clock=capture.clock
                    if not clock or not anchor_holder: return
                    # Snapshot on the Playwright owner thread; no persistent transcript copy.
                    screen=page.evaluate('window.lunchScreen')
                    if screen:
                        durable_dump(out/'live.json',dict(screen=screen,
                            anchor=anchor_holder['ms'],calibration=capture.run.get('clock_calibration'),
                            elapsed_ms=clock()-anchor_holder['ms'],source_finals=len(capture.run['feed']),
                            paid_attempts=len(audit['request_log'])))
                with patch.object(delivery,'OBSERVER',merged):
                    row=delivery.trial(case,condition,reasoner,capture,page,out,
                        scheduler=schedule,check_run=tick,
                        load_history=window.load_history if window else None)
                screen=page.evaluate('window.lunchScreen')
                row['browser_errors']=errors
                audit.update(run=row,screen=screen)
                cards=real_cards(row,screen,case['source_turns'])
                start_ms=row['scheduled_opportunity_at_ms']
                expected=[(f"t{t['original_turn_number']}",t['text'],t['speaker_role'],t['end_ms']) for t in case['source_turns']]
                actual=[(e['turn_id'],e['text'],e['speaker'],e['end_ms']-start_ms) for e in row['events'] if e.get('event_type')=='TRANSCRIPT_FINAL']
                actual_finals={e['turn_id']:e for e in row['events'] if e.get('event_type')=='TRANSCRIPT_FINAL'}
                future=[]
                for i,req in enumerate(row['requests']):
                    for e in req['input'].get('session_evidence',[]):
                        final=actual_finals.get(e['turn_id'])
                        if (not final or final['text']!=e['text'] or final['received_at_ms']>req['started_at_ms']+1):
                            future.append([i,e['turn_id']])
                unmatched=[d['display_id'] for d in row['displays'] if d.get('rendered_at_ms') is not None
                           and d['display_id'] not in {c['display_id'] for c in cards}]
                errors_out=errors+row['server_errors']+row['feed_errors']
                status='COMPLETED' if expected==actual and not (future or errors_out or unmatched) else 'INCOMPLETE_EVIDENCE'
                if not paid and not any(c['browser_ack_ms'] is not None and
                        all(g['status']=='VISIBLE_IN_VIEWPORT' for g in c['glances']) for c in cards):
                    status='MISSING_FIXTURE_CARD_OR_GLANCE'
                audit['status']=status
                result=dict(mode='ACTUAL_MODEL_AND_EDGE' if paid else 'AUTHORED_BROWSER_FIXTURE',arm=condition,
                    status=status,tape_sha256=audit['tape_sha256'],finals=len(actual),expected_finals=len(expected),
                    exact_final_tape=actual==expected,future_or_changed_final_evidence=future,
                    budget=len(audit['request_log']),budget_blocks=len(row.get('budget_blocks',[])),
                    tasks=dict(Counter(q['task'] for q in row['requests'])),errors=errors_out,
                    provider_errors=[q['error'] for q in row['requests'] if q.get('error')],
                    unmatched_browser_acks=unmatched,model=reasoner.provider.model,
                    rate_target_ms=reasoner.delivery_interval_ms,clock_uncertainty_ms=row['clock_calibration']['uncertainty_ms'],
                    max_feeder_lateness_ms=max(f['sent_ms']-f['planned_ms'] for f in row['feed']),
                    wall_seconds=round(monotonic()-start,2),cards=cards,
                    updates=[dict(task=q['task'],input_latest=q['input'].get('latest_turn_id'),
                                  video_s=(q['started_at_ms']-start_ms)/1000,
                                  updates=(q['output'] or {}).get('stack_updates',[]))
                             for q in row['requests'] if (q['output'] or {}).get('stack_updates')],
                    stack_events=[e for e in row['presentation_events'] if e.get('action')=='CLEAR'],
                    snapshots_were_live=True,human_reading='NOT_MEASURED')
                if window:
                    result.update(window.summary(row, case))
                durable_dump(out/'result.json',result)
                print(json.dumps({k:v for k,v in result.items() if k in
                      ('arm','status','budget','expected_finals','finals','unmatched_browser_acks','provider_errors','tasks')}),flush=True)
            finally:
                preserve_partial_screen(audit, page, errors)
                browser.close()
    except BaseException as error:
        audit['status']='FAILED_NO_RETRY'
        audit['error']=f'{type(error).__name__}: {error}'
        raise
    finally:
        if capture.run is not None: audit.setdefault('run',capture.run)
        with gzip.open(out/'audit.json.gz','wt',encoding='utf-8') as f:
            json.dump(audit,f,ensure_ascii=False,separators=(',',':'))
        ledger()
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=SOURCE)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--arm',required=True,choices=['before','after','fixture'])
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--allow-paid-api',action='store_true')
    mode.add_argument('--fixture',action='store_true')
    parser.add_argument('--max-requests',type=int,required=True)
    args=parser.parse_args()
    run(args.source,args.out,args.arm,args.max_requests,args.allow_paid_api)

