"""Wall-clock conversation replay; the feed never waits for model completion."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock
from time import monotonic, sleep

from src.coaching_jobs import CoachingJobs
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState


BASE_MS = 20000
CASES = [
    dict(id='independent-discovery', title='Which ramp made the car go farther?',
         focus='A useful experimental distinction becomes unnecessary when the child discovers it.',
         seed=[('CHILD', 'The orange car went all the way to the rug. The blue one stopped here.'),
               ('PARENT', 'The orange one was on the higher ramp, right?'),
               ('CHILD', 'Yeah. So higher is better. I want to put it on the chair next.')],
         speech=[(1000, 3000, 'PARENT', 'Hang on. Those cars feel different in my hand.'),
                 (3500, 8000, 'CHILD', "Oh. That one is heavier. Wait, use the orange one on both ramps. Don't move the books."),
                 (9000, 13500, 'CHILD', "I'm marking where it stops. This is the low one. Okay, now the high one, same car.")]),
    dict(id='revised-criterion', title='The fox and the owl',
         focus='Follow the developing moral criterion; distinguish meaningful parent feedback from another demand.',
         seed=[('CHILD', 'The fox is the villain because he lied.'),
               ('PARENT', 'Mia lied to hide her brother from the soldiers. Is lying enough to make someone the villain?'),
               ('CHILD', "No. Mia was keeping him safe. The fox wanted the rabbit blamed. It's what the lie does to someone.")],
         speech=[(1000, 3000, 'PARENT', 'And the owl? She never actually lied.'),
                 (3500, 8000, 'CHILD', 'She could see the rabbit getting blamed. She just sat there. That still counts, I think.'),
                 (9000, 13500, 'CHILD', "But if she didn't know, that's different. You can't blame her for something she couldn't see.")]),
    dict(id='persistent-obstacle', title='The bridge still bends',
         focus='Keep an unresolved distinction available without repeating it after the family already uses it.',
         seed=[('CHILD', 'The tape stopped it sliding. The middle still bent at six pennies.'),
               ('PARENT', 'Were the cups on the pencil marks?'),
               ('CHILD', 'Yeah. I checked. Should I put more tape on, or move the cups in?')],
         speech=[(1000, 3000, 'PARENT', "There's tape here. Show me where you mean."),
                 (3500, 8000, 'CHILD', "At the ends, like yesterday. But the ends aren't moving. It's just the middle going down."),
                 (9000, 13500, 'CHILD', "I could tape all the way underneath. I don't know if that does anything. I keep ending up with more tape.")]),
]


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n',encoding='utf-8')


def turn(tid,role,text,start,end,kind='TRANSCRIPT_FINAL'):
    return dict(event_type=kind,turn_id=tid,speaker=role,text=text,
        speaker_id='adult-1' if role=='PARENT' else 'child-1',
        start_ms=start,end_ms=end,source='TIMED_TEXT',input_kind='SYNTHETIC_TEXT',
        timing_source='AUTHORED_WORD_SCHEDULE_REAL_WALL_CLOCK',role_source='AUTHORED_FIXTURE',
        asr_confidence=1,speaker_confidence=1)


def scheduled_events(case):
    events=[]
    for n,(start,end,role,text) in enumerate(case['speech'],4):
        words=text.split()
        for index in range(1,len(words)+1):
            at=start+round((end-start)*index/(len(words)+1))
            events.append((at,turn(f't{n}',role,' '.join(words[:index]),BASE_MS+start,
                                  BASE_MS+at,'TRANSCRIPT_PARTIAL')))
        events.append((end,turn(f't{n}',role,text,BASE_MS+start,BASE_MS+end)))
    return events


class Capture:
    def __init__(self, provider, lock):
        self.provider,self.lock=provider,lock
        self.run=None
        self.clock=None

    def __getattr__(self,key): return getattr(self.provider,key)

    def reason(self,context):
        record=dict(started_at_ms=self.clock(),context=deepcopy(context),output=None,error=None)
        with self.lock:
            self.run['requests'].append(record)
            self.run['timeline'].append(dict(kind='REQUEST_STARTED',at_ms=record['started_at_ms'],
                state_version=context['state_version'],preparation_count=len(context.get('prepared_opportunities',[]))))
        telemetry_start=len(self.provider.telemetry)
        try:
            result=self.provider.reason(context)
            with self.lock: record['output']=deepcopy(result)
            return result
        except Exception as exc:
            with self.lock: record['error']=str(exc)
            raise
        finally:
            with self.lock:
                record['completed_at_ms']=self.clock()
                record['telemetry']=deepcopy(self.provider.telemetry[telemetry_start:])
                self.run['timeline'].append(dict(kind='REQUEST_COMPLETED',at_ms=record['completed_at_ms'],
                    state_version=context['state_version'],error=record['error']))


def replay(case,enabled,reasoner,capture,audit,out,lock):
    state=ConversationState('moving-'+case['id']+('-prepared' if enabled else '-baseline'),topic=case['title'])
    state.app_user_speaker_id='adult-1'
    engine=Engine(state,reasoner,preparation_enabled=enabled,relevance_enabled=False,require_render_ack=True)
    engine.controls(consent_active=True)
    for n,(role,text) in enumerate(case['seed'],1):
        engine.push(turn(f't{n}',role,text,(n-1)*6000,n*6000-500))
    result=dict(case_id=case['id'],title=case['title'],focus=case['focus'],
        condition='prepared' if enabled else 'baseline',requests=[],timeline=[],decisions=[],renders=[],
        scope='FICTIONAL_TIMED_TEXT_REAL_MODEL_SIMULATED_UI_ACK',human_review='PENDING')
    audit['runs'].append(result)
    started=monotonic()
    now=lambda: BASE_MS+round((monotonic()-started)*1000)
    capture.run,capture.clock=result,now
    jobs=CoachingJobs(engine,quiet_ms=120)
    events=scheduled_events(case)
    event_index=decision_index=0
    pending_acks=[]
    jobs.submit(now())
    deadline=BASE_MS+events[-1][0]+25000
    def available(): return len(result['requests'])<4 and capture.calls<24
    try:
        while now()<deadline:
            clock=now()
            while event_index<len(events) and BASE_MS+events[event_index][0]<=clock:
                offset,event=events[event_index]
                engine.controls(child_is_speaking=event['speaker']=='CHILD' and event['event_type']=='TRANSCRIPT_PARTIAL')
                engine.push(event)
                engine.controls(asr_reliability='ADEQUATE' if event['event_type']=='TRANSCRIPT_FINAL' else 'INSUFFICIENT')
                with lock: result['timeline'].append(dict(kind='TRANSCRIPT',at_ms=clock,
                    scheduled_at_ms=BASE_MS+offset,event=deepcopy(event),state_version=state.version,
                    while_request_in_flight=bool(jobs.future)))
                event_index+=1
                if event['event_type']=='TRANSCRIPT_FINAL' and available():jobs.submit(clock)
            if not available(): jobs.pending=None
            jobs.pump(clock)
            while decision_index<len(state.decisions):
                decision=deepcopy(state.decisions[decision_index]);decision_index+=1
                result['decisions'].append(dict(decision=decision,conversation_at_decision=state.snapshot(clock)['session_evidence']))
                with lock: result['timeline'].append(dict(kind='DECISION',at_ms=clock,
                    decision=decision['decision'],reason_codes=decision['reason_codes'],
                    state_version=decision['state_version'],used_candidate_state_version=decision['used_candidate_state_version'],
                    analysis_saved_as=decision.get('analysis_saved_as'),
                    preparation_used_ids=decision.get('preparation_used_ids',[]),
                    issued=bool(decision.get('issued')),guidance=decision.get('guidance')))
                if decision.get('issued'):pending_acks.append((clock+50,decision['display_id']))
                with lock:
                    audit['paid_attempts']=capture.calls
                    dump(out/'audit.json',audit)
            for due,display_id in list(pending_acks):
                if clock<due:continue
                pending_acks.remove((due,display_id))
                try:
                    ack=engine.acknowledge_render(display_id,clock,client_kind='UNSPECIFIED')
                    snap=state.snapshot(clock)
                    record=dict(at_ms=clock,display_id=display_id,ack=ack,
                        turn_end_to_simulated_render_ms=clock-snap['latest_turn']['end_ms'],
                        latest_turn_at_render=deepcopy(snap['latest_turn']),controls_at_render=deepcopy(snap['controls']),
                        conversation_at_render=snap['session_evidence'],card=engine.presentation(clock)['card'])
                    result['renders'].append(record)
                    with lock:result['timeline'].append(dict(kind='SIMULATED_RENDER_ACK',at_ms=clock,display_id=display_id))
                except ValueError:
                    with lock:result['timeline'].append(dict(kind='RENDER_REJECTED',at_ms=clock,display_id=display_id))
            if event_index==len(events) and not jobs.future and not jobs.pending and not pending_acks:break
            sleep(.01)
        if jobs.future:
            # Drain the request before another session reuses this provider.
            jobs.future.result(timeout=20)
            jobs.pump(now())
            result['drain_status']='DEADLINE_REACHED_NO_SUCCESS_CLAIM'
        result['final_conversation']=state.snapshot(now())['session_evidence']
        result['preparation']=engine.preparation_diagnostics(now())
        result['speech_events_during_requests']=sum(e.get('while_request_in_flight',False) for e in result['timeline'])
        result['max_feed_lateness_ms']=max(e['at_ms']-e['scheduled_at_ms'] for e in result['timeline'] if e['kind']=='TRANSCRIPT')
        result['elapsed_ms']=now()-BASE_MS
    finally:jobs.close()
    audit['paid_attempts']=capture.calls
    with lock:dump(out/'audit.json',audit)
    print(json.dumps(dict(case=case['id'],condition=result['condition'],attempts=len(result['requests']),
        total_paid_attempts=capture.calls,renders=len(result['renders']),
        speech_events_during_requests=result['speech_events_during_requests'])),flush=True)


def run(out,allow_paid):
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    dump(out/'cases.json',CASES)
    if not allow_paid:
        print('Schedule exported only; zero model calls.');return
    reasoner=GuidedReasoner(allow_paid_api=True,max_calls=24,model='gpt-6.1-terra',
        reasoning_effort='low',enable_search=False,context_enabled=True,deep_nudges=False)
    lock=Lock();capture=Capture(reasoner.provider,lock);reasoner.provider=capture
    (out/'prompt.txt').write_text(capture.prompt,encoding='utf-8')
    audit=dict(schema_version='coaching.moving-evaluation.v1',max_paid_attempts=24,paid_attempts=0,
        model=capture.model,reasoning_effort='low',mode='REAL_MODEL_MOVING_FICTIONAL_TEXT',
        audio=False,live_search=False,retries=0,human_review='PENDING',child_benefit='NOT_MEASURED',
        schedule='Fixed wall-clock word events; responses never postpone the next word.',
        display='Simulated render ACK 50ms after actual Governor issuance.',runs=[])
    unchanged={str(p):sha256(p.read_bytes()).hexdigest() for p in
               (Path('src/soniox_live.py'),Path('src/ede/governor.py'))}
    dump(out/'audit.json',audit)
    for index,case in enumerate(CASES):
        for enabled in ([False,True] if index%2==0 else [True,False]):
            if capture.calls>=24:break
            replay(case,enabled,reasoner,capture,audit,out,lock)
            if sum(bool(r['error']) for run in audit['runs'] for r in run['requests'])>=2:
                audit['stop_reason']='TWO_ERRORS_NO_RETRY';break
        if audit.get('stop_reason'):break
    audit.setdefault('stop_reason','COMPLETED')
    audit['soniox_governor_hashes']=unchanged
    assert all(sha256(Path(p).read_bytes()).hexdigest()==h for p,h in unchanged.items())
    dump(out/'audit.json',audit)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--allow-paid-api',action='store_true')
    args=parser.parse_args();run(args.out,args.allow_paid_api)
