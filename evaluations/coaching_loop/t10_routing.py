"""One bounded admission experiment on the current Windows parent screen.

The current control constructs ordinary CoachingJobs. The experimental subclass
is evaluated here only. All family speech in this probe is authored English text.
"""
import argparse
from contextlib import nullcontext
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from threading import RLock
from time import sleep
from unittest.mock import patch

from src.coaching_jobs import CoachingJobs
from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.prepared_cards import MOON_ROUTE, choose_investigation
from src.session_starters import SessionWorkshop
from . import delivery
from .review_evidence import DurableCapture, JournalProvider, durable_dump

CASES = Path(__file__).with_name('t10_routing_cases.json')
WINDOW_MS = 1200


class SettleFirstGeneration(CoachingJobs):
    first_basis = None
    release_at = None

    def _pump_paced(self, now_ms):
        state = self.engine.state
        latest = state.latest_turn()
        if not self.release_at and not self.future and self.last_started_at_ms is None and latest:
            first = self.first_basis
            if first and (now_ms >= first[1] + WINDOW_MS or state.version != first[0]):
                self.release_at = now_ms
            elif first:
                return
            elif latest['speaker'] == 'CHILD' and latest['transcript_status'] == 'FINAL':
                snapshot = state.snapshot(now_ms)
                # Reuse the production match, all source guards and normal dispatch.
                already_handled = self._completed_basis(latest,state,self.engine.discussion_boundary) == self.last_completed_basis
                if not already_handled and not choose_investigation(snapshot, self.prepared_investigations):
                    self.first_basis = (state.version, now_ms)
                    return
        super()._pump_paced(now_ms)


class Fixture:
    """Injected latency and data for transport validation only."""
    def __init__(self, **options):
        self.prompt = Path(options['prompt_path']).read_text(encoding='utf-8')
        self.output_schema = options['output_schema']
        self.max_output_tokens = 2000
        self.telemetry = []
        self.model = 'AUTHORED'

    def request(self, value, *, task, output_schema, **options):
        sleep(1.5 if task == 'COACHING' else .05)
        if task == 'DISCUSSION_SCOPE':
            return {key: value['state_version'] if key=='state_version' else
                    [] if prop.get('type')=='array' else None
                    for key,prop in output_schema['properties'].items()}
        output = empty_attentive_guidance(value)
        output.update(speaker_assignments=[], guidance_change=None)
        props = output_schema['properties']
        if 'stack_updates' in props:
            output.pop('retire_display_id', None)
            if 'guidance_change' not in props:
                output.pop('guidance_change')
            output['stack_updates'] = None
        if 'prepared_investigation_id' in props:
            output['prepared_investigation_id'] = None
        turn = next(t['turn_id'] for t in reversed(value['session_evidence']) if t['speaker'] == 'CHILD')
        output['guidance'] = dict(message='Which observation would help you choose?', evidence_turn_ids=[turn], confidence='HIGH')
        output['learning_update'] = dict(plan=dict(opportunity='Wiring test.',
            intended_child_action='Choose an observation.', evidence_turn_ids=[turn]), review=None)
        return output


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def brief():
    return SessionWorkshop()._remember('Choose a route on the Moon.', **deepcopy(MOON_ROUTE),
                                       origin='COMPANION_SESSION_STARTER')['brief']


def events(protocol, sid, anchor):
    case = protocol['case']
    def turn(num, role, words, start, end):
        return delivery.event(sid, 't'+str(num), role, words, anchor+start, anchor+end)
    child = turn(2, 'CHILD', case['child'], 1200, 2700)
    result = [(anchor+900, turn(1, 'PARENT', protocol['parent'], 0, 900)), (anchor+2700,child)]
    if 'previous_prepared' in case:
        result[-1] = (anchor+2100, turn(2,'CHILD',case['previous_prepared'],1000,2100))
        result.append((anchor+9200,turn(3,'CHILD',case['child'],4400,9200)))
    if 'correction' in case:
        result.append((anchor+3550, dict(child, text=case['correction'], transcript_version=2,
            event_type='TRANSCRIPT_CORRECTED', event_id='correction-'+sid)))
    if 'followup' in case:
        result.append((anchor+3550,turn(3,'PARENT',case['followup'],3000,3550)))
    return result


FRAME_OBSERVER = """() => {
  window.routingFrames = {}; let pending = new Set();
  function check() {
    for (const el of document.querySelectorAll('#coaching [data-display-id][data-guidance-message]')) {
      const id=el.dataset.displayId, lead=el.querySelector('.talking-point-lead') || el;
      if (id in window.routingFrames || pending.has(id) || !lead.isConnected) continue;
      const visible = () => {const r=lead.getBoundingClientRect(); return !document.hidden &&
        r.width>0 && r.height>0 && r.top>=0 && r.bottom<=innerHeight && !lead.closest('[hidden]');};
      if (!visible()) continue;
      pending.add(id);
      requestAnimationFrame(()=>requestAnimationFrame(()=>{
        if (lead.isConnected && visible()) window.routingFrames[id]={
          time:performance.now(), text:lead.innerText, full:el.dataset.guidanceMessage};
        pending.delete(id);
      }));
    }
  }
  new MutationObserver(check).observe(document.body,{childList:true,subtree:true,attributes:true,characterData:true});check();
}"""


def normalized_events(case, config):
    scheduled = events(dict(parent=config['parent'],case=case), 'excluded-session', 0)
    return [(at, {k:e[k] for k in ('event_type','turn_id','transcript_version','speaker','text','start_ms','end_ms')}) for at,e in scheduled]


def summarize(row, frames, arrivals, arm, case):
    offset = row['clock_calibration']['offset_ms']
    anchor = row['scheduled_opportunity_at_ms']
    finals = [e for e in row['events'] if e.get('event_type') in ('TRANSCRIPT_FINAL','TRANSCRIPT_CORRECTED')]
    assert [(e['turn_id'],e['text'],e['speaker']) for e in finals] == [
        (e['turn_id'],e['text'],e['speaker']) for _,e in arrivals]
    cards = []
    for d in row['displays']:
        frame = frames.get(d['display_id'])
        frame_ms = round(frame['time'] + offset - anchor) if frame else None
        at_display = [e['text'] for e in finals if frame and e['received_at_ms'] <= frame_ms+anchor]
        target_ms=9200 if 'previous_prepared' in case else 3550 if 'correction' in case else 2700
        cards.append(dict(message=d['guidance']['message'], lead=frame['text'] if frame else None,
            prepared_id=d.get('prepared_investigation_id'), source=d.get('guidance_source'),
            issued_ms=d['issued_at_ms']-anchor, frame_ms=frame_ms,
            target_to_frame_ms=frame_ms-target_ms if frame_ms is not None else None,
            ready_ms=((d.get('delivery_timing') or {}).get('generation_completed_at_ms') or d['issued_at_ms'])-anchor,
            ready_source='MODEL_COMPLETION' if (d.get('delivery_timing') or {}).get('generation_completed_at_ms') else 'OBSERVED_ISSUE_UPPER_BOUND',
            transcript_at_frame=at_display, rendered=d.get('rendered_by')=='BROWSER'))
    calls = []
    for request in row['requests']:
        packet = request['input']
        for t in packet.get('session_evidence', []):
            assert any(t['turn_id']==e['turn_id'] and t['text']==e['text'] and
                       e['received_at_ms']<=request['started_at_ms'] for e in finals)
        output = request.get('output') or {}
        calls.append(dict(task=request['task'], started_ms=request['started_at_ms']-anchor,
            ready_ms=request['completed_at_ms']-anchor, error=request.get('error'),
            selected=output.get('prepared_investigation_id'), message=(output.get('guidance') or {}).get('message'),
            basis=[(t['turn_id'],t['text']) for t in packet.get('session_evidence',[])],
            usage=[t.get('usage') for t in request['telemetry']], telemetry=request['telemetry']))
    return dict(case=case['id'], arm=arm, fixed_events_sha256=digest(arrivals), cards=cards, calls=calls,
        feed=[dict(turn_id=r['event']['turn_id'], kind=r['event']['event_type'], during_call=r['during_request'],
                   schedule_slip_ms=r['sent_ms']-r['planned_ms']) for r in row['feed']],
        blocked=row.get('budget_blocks',[]), slots=row['delivery_slots'], presentation=row['presentation_events'],
        decisions=row['decisions'], future_leaks=0, screen_errors=row['browser_errors'])


def run(out, paid):
    from playwright.sync_api import sync_playwright
    from evaluations.speech_pilot.run import secret
    out.mkdir(parents=True,exist_ok=False)
    config=json.loads(CASES.read_text(encoding='utf-8'))
    runtime_paths = [Path('src/coaching_jobs.py'),Path('src/coaching_cadence.py'),Path('src/ede/engine.py'),
        Path('src/ede/guided_reasoner.py'),Path('src/ede/context.py'),Path('src/ede/contracts.py'),Path('src/ede/governor.py'),
        Path('src/ede/paced_coaching_prompt.txt'),Path('src/ede/prepared_cards.py')]
    hashes = {str(p):sha256(p.read_bytes()).hexdigest() for p in runtime_paths}
    audit=dict(mode='REAL_MODEL' if paid else 'AUTHORED_TRANSPORT', limit=10, request_log=[], runs=[])
    results=[]
    write_lock=RLock()
    def save():
        # JournalProvider reserves before the HTTP request. It also preserves raw responses.
        with write_lock:
            durable_dump(out/'ledger.json',{k:v for k,v in audit.items() if k!='runs'})
    durable_dump(out/'protocol.json',dict(hashes=hashes,protocol=config,
        experiment_source_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        scope='First slot only; no hardware audio or ASR, no private data, no retries, no web search.'))
    if paid:
        os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
    with patch('src.ede.guided_reasoner.OpenAIReasoner',Fixture) if not paid else nullcontext():
        native=GuidedReasoner(allow_paid_api=paid, max_calls=10, enable_search=False, context_enabled=True)
    provider = native.provider
    journal = JournalProvider(provider,audit,save,10)
    save()
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            for i,case in enumerate(config['cases']):
                arms=('current','settle') if i%2==0 else ('settle','current')
                arrivals=normalized_events(case,config)
                for arm in arms:
                    assert all(sha256(Path(path).read_bytes()).hexdigest()==h for path,h in hashes.items()), 'Generation or release code changed during paired trial'
                    folder=out/(case['id']+'-'+arm)
                    folder.mkdir()
                    seen_jobs=[]
                    def configured_jobs(engine,*args,**kw):
                        # delivery.trial opens the customer text screen. Seed the same selected
                        # server brief before jobs construction exactly as on the selection path.
                        engine.state.session_brief=brief()
                        jobs=(CoachingJobs if arm=='current' else SettleFirstGeneration)(engine,*args,**kw)
                        seen_jobs.append(jobs)
                        return jobs
                    journal.context=dict(case_id=case['id'],arm=arm,artifact_folder=folder.name)
                    cap=DurableCapture(journal,audit,save,case['max_requests'][arm])
                    native.provider=cap
                    protocol=dict(id=case['id'],parent=config['parent'],case=case,topic=MOON_ROUTE['title'],
                        preserve_runtime_settings=True,trial_window_ms=(22400 if paid else 5350) + (6500 if 'previous_prepared' in case else 0),
                        capture_window_ms=90000 if paid else 20000)
                    page=browser.new_page(viewport=dict(width=1440,height=900))
                    observer='() => {('+delivery.OBSERVER+')();('+FRAME_OBSERVER+')();}'
                    try:
                        with patch('src.iphone_experiment.CoachingJobs',configured_jobs), patch.object(delivery,'OBSERVER',observer):
                            row=delivery.trial(protocol,arm,native,cap,page,folder,scheduler=events)
                        assert len(seen_jobs)==1 and (type(seen_jobs[0]) is CoachingJobs)==(arm=='current')
                        frames=page.evaluate('window.routingFrames')
                        result=summarize(row,frames,arrivals,arm,case)
                        jobs=seen_jobs[0]
                        if arm=='settle':
                            origin=row['scheduled_opportunity_at_ms']
                            result['settle_started_ms']=jobs.first_basis[1]-origin if jobs.first_basis else None
                            result['settle_released_ms']=jobs.release_at-origin if jobs.release_at else None
                    finally:
                        page.close()
                        if cap.run:
                            durable_dump(folder/'trial.json',cap.run)
                    results.append(result)
                    durable_dump(out/'results.json',results)
                    print(case['id'],arm,len(result['calls']),[(c['frame_ms'],c['lead']) for c in result['cards']],flush=True)
                    if any(r['error'] for r in result['calls']):
                        raise RuntimeError('Provider error; stopped before another paid request.')
        finally:
            browser.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--paid',action='store_true')
    args=parser.parse_args()
    run(args.out,args.paid)
