"""Fixed 145s Soniox replay and one-versus-two generation dispatch, with actual Edge paint."""
import argparse
from contextlib import ExitStack, closing
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from .fixed_coach import (ROOT, SESSION_ID, LOCAL_TOKEN, IDLE_MIC, FrozenSpeech, dump,
                          digest, protocol, verify_inputs)
from .investigation_generation import InvestigationGeneration, WiringProvider, make_provider
from .run import secret
from src.coaching_jobs import CoachingJobs
from src.ede.contracts import empty_attentive_guidance
from src.ede.transcript_evidence import transcript_evidence
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server

SLOTS = tuple(range(20, 141, 20))
ANCHOR = 1000
ARMS = {'single': 7, 'parallel': 14}
PROBE_LIMIT = {'single': 1, 'parallel': 2}
# Observe actual visible DOM at the second animation frame. Sample again after
# 30 source seconds, including when the original point has left the screen.
OBSERVE = """({speed}) => {
  const read = () => [...document.querySelectorAll('#coaching .talking-point')].filter(
    n => !document.hidden && n.getClientRects().length > 0).map(n => ({
      display_id:n.dataset.displayId, message:n.dataset.guidanceMessage}));
  const seen = new Set(); let prev = null;
  window.investigationFrames = []; window.investigationGlances = [];
  function sample() {
    const cards=read(), key=JSON.stringify(cards);
    if (key !== prev) { prev=key; requestAnimationFrame(() => {
      const displayed=read();
      if (JSON.stringify(displayed)!==key) return;
      const t=performance.now();
      window.investigationFrames.push({t,cards:displayed});
      for (const card of displayed) if (!seen.has(card.display_id)) {
        seen.add(card.display_id); setTimeout(() => window.investigationGlances.push(
          {display_id:card.display_id,first:t,t:performance.now(),cards:read()}), 30000/speed);
      }
    }); }
    requestAnimationFrame(sample);
  }
  sample();
}"""


class ComparisonJobs(CoachingJobs):
    """All generation on the seven fixed clocks is accounted for by one adapter."""
    def pump(self, now_ms):
        pass


class Readiness:
    calls = 0
    telemetry = ()

    def check_connection(self):
        return dict(enabled=True, code='FIXED_REPLAY', message='Fixed replay transport is ready.')


class AdmissionEnvelope:
    """Capture the ordinary preflight/fences before dispatch; commit validates fresh model output."""
    mode = 'REAL_LLM'
    contract = 'guidance.v1.5'
    durable_guidance = reference_delivery = replacement_enabled = True
    supports_guidance_stack = opportunity_led = delivery_enabled = True
    candidate_lifetime_ms = 30000
    delivery_interval_ms = 20000
    provider = Readiness()

    def reason(self, snapshot):
        if not snapshot.get('delivery_policy'):
            raise AssertionError('Unscheduled generation attempted')
        return empty_attentive_guidance(snapshot)


def evidence(turn):
    return transcript_evidence(turn, soniox_trial=True)


def capture(engine, slot, cursor):
    snapshot = engine.state.snapshot(ANCHOR + slot * 1000)
    finals = snapshot['session_evidence']
    latest = finals[-1] if finals else None
    # Match the live scheduler: while a partial arrives, qualify the most recent
    # *completed* turn. Never substitute an older eligible turn for a failed one.
    if latest:
        snapshot['latest_turn'] = latest
        snapshot['controls']['asr_reliability'] = 'ADEQUATE' if evidence(latest)['eligible'] else 'INSUFFICIENT'
        snapshot['pending_parent_question'] = latest['speaker']=='PARENT' and '?' in latest['text']
    snapshot['delivery_policy'] = dict(mode='SCHEDULED_TALKING_POINT', fresh_contribution_required=True,
        interval_ms=20000, slot_id=slot//20, due_at_ms=ANCHOR + slot*1000, cadence_is_target=True)
    turns = [dict(turn_id=t['turn_id'], speaker=t['speaker'], speaker_id=t['speaker_id'],
                  transcript_version=t['transcript_version'], text=t['text'], start_ms=t['start_ms']-ANCHOR,
                  end_ms=t['end_ms']-ANCHOR, transcription_evidence=evidence(t)) for t in finals]
    # The model gets a stable source-prefix version. The Engine separately retains
    # its original live-state version, stack, consent, learning revision and fences.
    packet = dict(state_version=cursor, elapsed_ms=slot*1000, session_evidence=turns,
        learning_setting='A teacher facilitates a recorded lesson with an adult learner. Coach the teacher.',
        knowledge_sources=[], family_sources=[])
    template = engine.prepare_snapshot(snapshot) if latest else None
    reason = None
    if not template or not template['reasoner_dispatched'] or template['error']:
        reason = (template or {}).get('error') or (evidence(latest)['reason'] if latest else 'NO_FINAL_TURN')
    return packet, template, reason


def eligible_packet(packet):
    return dict(packet, session_evidence=[turn for turn in packet['session_evidence']
                if turn['transcription_evidence']['eligible']],
                evidence_note='Some utterances may be omitted because their transcription was unreliable. '
                              'Use only the words shown; do not infer or reconstruct missing speech.')


def reserve_probe(arm, folder, *, grants=ROOT/'.local'):
    """One pre-dispatch lease per arm of this dated supplemental paid experiment."""
    key=Path(grants)/f'investigation-eligible-source-20261123-{arm}.reserved'
    with key.open('x',encoding='utf-8') as marker:
        marker.write(f'{Path(folder).resolve()}\nMaximum {PROBE_LIMIT[arm]} provider requests.\n')


def commit_result(engine, template, row, now):
    candidate = deepcopy(template)
    if row['error']:
        candidate['error'] = row['error']
    if row['card']:
        candidate['reasoning']['guidance'] = row['card']
        candidate['reasoning']['safeguards'] = row['safeguards']
        candidate['reasoning']['learning_update'] = dict(plan=row['plan'], review=None)
    return engine.commit(candidate, now)


def normalize_browser(page, clock, speed):
    samples = []
    for _ in range(5):
        before=clock(); tick=page.evaluate('performance.now()'); after=clock()
        samples.append((after-before,(before+after)/2-tick*speed))
    jitter, offset=min(samples)
    def elapsed(t):
        return round(t*speed + offset - ANCHOR,2)
    frames=[dict(elapsed_ms=elapsed(f['t']), cards=f['cards']) for f in page.evaluate('window.investigationFrames')]
    glances=[dict(display_id=g['display_id'], first_paint_ms=elapsed(g['first']), glance_ms=elapsed(g['t']),
                  cards=g['cards']) for g in page.evaluate('window.investigationGlances')]
    return frames, glances, dict(min_round_trip_ms=jitter, offset_ms=offset)


def run(arm, out, *, fixture, paid, speed, eligible_evidence_probe=False):
    if fixture == paid or speed <= 0 or paid and speed != 1:
        raise ValueError('Choose one mode. Paid comparisons require true-time replay.')
    from playwright.sync_api import sync_playwright, expect
    import os
    folder=Path(out)/arm
    folder.mkdir(parents=True,exist_ok=False)
    protected={p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
               for p in (ROOT/'src/soniox_live.py',ROOT/'src/ede/governor.py',ROOT/'web/talking-point.mjs')}
    fixed=protocol()
    audit=dict(arm=arm,mode='AUTHORED_FIXTURE' if fixture else 'REAL_MODEL_EDGE', speed=speed,
        slots=[],decisions=[],errors=[],finals=[],protected=protected,input_verification=None,
        frames=[],glances=[],status='STARTING',source_duration_ms=fixed['source_duration_ms'],
        full_source_event_clock_end_ms=fixed['events'][-1]['at_ms'])
    if eligible_evidence_probe:
        audit['diagnostic']='60s only; model sees eligible final turns; full original evidence for Engine/Governor'
    def save():
        dump(folder/'edge.json',audit)
    save()
    if paid:
        os.environ['OPENAI_API_KEY']=secret('OPENAI_API_KEY')
    cap=PROBE_LIMIT[arm] if eligible_evidence_probe else ARMS[arm]
    provider = WiringProvider() if fixture else make_provider(allow_paid_api=True,max_calls=cap)
    with ExitStack() as stack:
        gen=InvestigationGeneration(provider,folder,max_calls=cap)
        stack.callback(gen.close)
        repo=stack.enter_context(closing(Repository('sqlite:///:memory:',initialize=True)))
        family=FamilyService(repo,'paired-investigation-trial',reasoner=AdmissionEnvelope(),
            transcribe=FrozenSpeech(fixed['frozen_roles']),recording_test=True)
        stack.callback(family.close)
        app=family.rehearsal
        begin=app.begin_context
        def frozen_id(payload):
            with patch('src.iphone_experiment.uuid4',return_value=SimpleNamespace(hex=SESSION_ID)):
                return begin(payload)
        app.begin_context=frozen_id
        stack.enter_context(patch('src.iphone_experiment.CoachingJobs',ComparisonJobs))
        server=stack.enter_context(create_server('127.0.0.1',0,LOCAL_TOKEN,app))
        serve=Thread(target=server.serve_forever,kwargs={'poll_interval':.03},daemon=True)
        serve.start();stack.callback(serve.join,2);stack.callback(server.shutdown)
        playwright=stack.enter_context(sync_playwright())
        browser=playwright.chromium.launch(channel='msedge',headless=True)
        stack.callback(browser.close)
        page=browser.new_page(viewport=dict(width=1250,height=860))
        page.on('pageerror',lambda error:audit['errors'].append(str(error)))
        source=(ROOT/'web/library-audio.js').read_text(encoding='utf-8').replace(
            'export class BrowserMicrophone','class DeviceBrowserMicrophone')
        page.route('**/library-audio.js',lambda route:route.fulfill(body=source+IDLE_MIC,content_type='text/javascript'))
        page.goto(f'http://127.0.0.1:{server.server_port}/library?experience=1#local-key={LOCAL_TOKEN}')
        page.get_by_role('button',name='Just start talking',exact=True).click(timeout=6000)
        page.locator('#recording-assent').check();page.locator('#recording-coach').check()
        page.get_by_role('button',name='Start recording',exact=True).click()
        expect(page.locator('#recording-indicator')).to_have_text('Recording',timeout=12000)
        assert app.engine.state.stack_enabled and app.engine.state.controls['soniox_native_confidence_trial']
        page.evaluate(OBSERVE,dict(speed=speed))
        epoch=monotonic()
        clock=lambda:round(ANCHOR+(monotonic()-epoch)*1000*speed)
        app.now=clock
        schedule=sorted([(r['at_ms'],'event',r) for r in fixed['events']]+[(s*1000,'slot',s) for s in SLOTS],
                        key=lambda entry:(entry[0],entry[1]))
        templates={}; stop=Event()
        def feed():
            cursor=0
            try:
                for planned,kind,value in schedule:
                    while clock()<ANCHOR+planned:
                        if stop.wait(.001):return
                    with server.request_lock:
                        app.live.last_activity=monotonic()
                        if kind=='event':
                            e=deepcopy(value['event'])
                            for k in ('start_ms','end_ms'):e[k]+=ANCHOR
                            for w in e['word_timings']:
                                for k in ('start_ms','end_ms'):w[k]+=ANCHOR
                            app.stream_update(SESSION_ID,e);cursor+=1
                            if e['event_type']=='TRANSCRIPT_FINAL':
                                t=app.engine.state.turns[e['turn_id']]
                                audit['finals'].append(dict(received_ms=round(clock()-ANCHOR,2),
                                    scheduled_ms=planned,start_ms=e['start_ms']-ANCHOR,end_ms=e['end_ms']-ANCHOR,
                                    turn_id=e['turn_id'],speaker=e['speaker'],text=e['text'],eligible=evidence(t)['eligible']))
                        else:
                            ctx,template,reason=capture(app.engine,value,cursor)
                            raw=ctx
                            if eligible_evidence_probe:
                                ctx=eligible_packet(ctx)
                                if not reason and value!=60:reason='DIAGNOSTIC_LIMIT_TO_FIRST_ELIGIBLE_SLOT'
                            audit['slots'].append(dict(slot=value,elapsed_ms=clock()-ANCHOR,source_cursor=cursor,
                                context_hash=digest(ctx),turn_ids=[t['turn_id'] for t in raw['session_evidence']],
                                skipped_reason=reason,latest_source=raw['session_evidence'][-1] if raw['session_evidence'] else None))
                            if eligible_evidence_probe:
                                audit['slots'][-1]['model_turn_ids']=[t['turn_id'] for t in ctx['session_evidence']] if not reason else []
                            if not reason:
                                if eligible_evidence_probe and paid:reserve_probe(arm,folder)
                                templates[value]=template
                                gen.dispatch(arm,value,ctx)
            except Exception as exc:
                audit['errors'].append(repr(exc))
        feeder=Thread(target=feed,daemon=True)
        feeder.start();stack.callback(feeder.join,2);stack.callback(stop.set)
        audit['status']='RUNNING'
        seen=set()
        try:
            last_commit=0
            while True:
                page.wait_for_timeout(20)
                if audit['errors']:
                    raise RuntimeError(audit['errors'][-1])
                ready=gen.drain()
                fatal=next((row['error'] for row in ready if row.get('error') and
                    any(code in row['error'].upper() for code in
                        ('AUTHENTICATION','UNAUTHORIZED','CREDIT','INSUFFICIENT_QUOTA',
                         'HTTP_401','HTTP_403','401','403','NETWORK','CONNECTION','429'))),None)
                if fatal:
                    audit['errors'].append(fatal)
                    raise RuntimeError(fatal)
                # For one response JSON gives no intrinsic ordering. Rotate which
                # lane is admitted first on successive *eligible* slots.
                ready.sort(key=lambda r:(r['completed_monotonic'],
                    (r['lane']=='question') if list(templates).index(r['slot'])%2 else (r['lane']=='counterexample')))
                with server.request_lock:
                    for row in ready:
                        now=clock()
                        disposition=commit_result(app.engine,templates[row['slot']],row,now)
                        card=row['card'] or {}
                        audit['decisions'].append(dict(slot=row['slot'],lane=row['lane'],request_id=row['request_id'],
                            ready_ms=round((row['completed_monotonic']-epoch)*1000*speed,2),committed_ms=now-ANCHOR,
                            message=card.get('message'),evidence_turn_ids=card.get('evidence_turn_ids',[]),
                            decision=disposition['decision'],reason_codes=disposition['reason_codes'],
                            display_id=disposition.get('display_id'),validation_error=disposition.get('validation_error'),
                            error=disposition.get('error')))
                        last_commit=now-ANCHOR
                for ident in page.evaluate('window.investigationFrames.flatMap(f=>f.cards.map(c=>c.display_id))'):
                    if ident not in seen:
                        seen.add(ident);page.screenshot(path=str(folder/f'card-{len(seen)}.png'))
                when=clock()-ANCHOR
                if (not feeder.is_alive() and len(audit['decisions'])==len(templates)*2 and
                        when>max(fixed['events'][-1]['at_ms']+1000,last_commit+35000) and
                        len(seen)==page.evaluate('window.investigationGlances.length')):
                    break
                if when>260000:
                    raise TimeoutError('Missing provider completion, source event or Edge glance')
            audit['frames'],audit['glances'],audit['alignment']=normalize_browser(page,clock,speed)
            with server.request_lock:
                state=app.engine.state
                audit['input_verification']=verify_inputs(fixed,dict(events=state.events),dict(requests=[]),ANCHOR)
                for slot in audit['slots']:
                    expected={r['event']['turn_id'] for r in fixed['events']
                              if r['at_ms']<=slot['slot']*1000 and r['event']['event_type']=='TRANSCRIPT_FINAL'}
                    if expected!=set(slot['turn_ids']):raise ValueError('Future/missing input at fixed slot')
                    if eligible_evidence_probe:
                        eligible_ids={t['turn_id'] for t in audit['finals'] if t['eligible']
                                      and t['scheduled_ms']<=slot['slot']*1000}
                        expected_model=eligible_ids if not slot['skipped_reason'] else set()
                        if set(slot['model_turn_ids'])!=expected_model:
                            raise ValueError('Filtered model prefix differs from original eligible turn IDs')
                audit['rendered']=[dict(display_id=r['display_id'],ack_ms=r['rendered_at_ms']-ANCHOR,
                    rendered_by=r['rendered_by']) for r in state.display_history if r.get('rendered_at_ms') is not None]
                if {r['display_id'] for r in audit['rendered']}!=seen:
                    raise ValueError('Browser paint and server render acknowledgement disagree')
                if any(t['speaker']!=fixed['frozen_roles'][t['speaker_id']] for t in state.turns.values()):
                    raise ValueError('Frozen role drift')
                audit['model_calls']=0 if fixture else provider.calls
                audit['reserved_requests']=gen.calls
                audit['status']='COMPLETED'
            print(f"{arm}: {len(seen)} painted cards, {len(audit['glances'])} later glances, {gen.calls} requests",flush=True)
        finally:
            stop.set();feeder.join(2);save()


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('arm',choices=(*ARMS,'both'))
    cli.add_argument('--out',required=True,type=Path)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--fixture',action='store_true')
    mode.add_argument('--allow-paid-api',action='store_true')
    cli.add_argument('--speed',type=float,default=1)
    cli.add_argument('--eligible-evidence-probe',action='store_true')
    args=cli.parse_args()
    arms=('parallel','single') if args.arm=='both' else (args.arm,)
    if any((args.out/arm).exists() for arm in arms):
        cli.error('Each run requires a fresh output folder; prior ledgers are immutable.')
    for arm in arms:
        run(arm,args.out,fixture=args.fixture,paid=args.allow_paid_api,speed=args.speed,
            eligible_evidence_probe=args.eligible_evidence_probe)
