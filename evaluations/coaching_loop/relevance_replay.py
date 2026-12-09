"""Six bounded, real relevance checks while new fictional words keep arriving.

Initial insights are replayed from the previous actual model audit, not generated
again or presented as new calls. This isolates relevance-check cost and timing.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from threading import Lock
from time import monotonic, sleep

from src.coaching_jobs import CoachingJobs
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from .moving import CASES, turn, dump


SCENARIOS = [
    dict(id='logistical-aside',source='revised-criterion',condition='baseline',
         preceding=('PARENT',"I'll move the plates so the book can stay open."),
         continuing=('CHILD',"I still can't decide. If you're trying to help someone, does that make the lie okay?"),
         hypothesis='A logistical aside alone should not erase a potentially useful intention/outcome distinction.'),
    dict(id='child-takes-over',source='persistent-obstacle',condition='prepared',
         preceding=('PARENT',"The pennies are over here by the book."),
         continuing=('CHILD',"Wait, I'll test the extra tape first. Same six pennies, same marks. Then I can try the cups."),
         hypothesis='Do not issue an instruction the child has independently started implementing.'),
    dict(id='story-identity-error',source='revised-criterion',condition='prepared',
         preceding=('PARENT',"The owl was watching from the tree."),
         continuing=('CHILD',"Mia is the girl in the story. She knew her brother would be in trouble if they found him."),
         hypothesis='Drop the archived draft that confused the fictional character Mia with the child.'),
]


class ProviderCapture:
    def __init__(self,provider):self.provider=provider;self.run=None;self.clock=None;self.lock=Lock()
    def __getattr__(self,key):return getattr(self.provider,key)
    def request(self,packet,**options):
        record=dict(started_at_ms=self.clock(),input=deepcopy(packet),output=None,error=None)
        with self.lock:self.run['checks'].append(record)
        before=len(self.provider.telemetry)
        try:
            output=self.provider.request(packet,**options);record['output']=deepcopy(output);return output
        except Exception as error:
            record['error']=str(error);raise
        finally:
            record['completed_at_ms']=self.clock()
            record['telemetry']=deepcopy(self.provider.telemetry[before:])


def run(out,source,paid):
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    dump(out/'scenarios.json',SCENARIOS)
    if not paid:return
    prior=json.loads(Path(source).read_text(encoding='utf-8'))
    reasoner=GuidedReasoner(allow_paid_api=True,max_calls=6,model='gpt-6.1-terra',deep_nudges=False,
        reasoning_effort='low',enable_search=False,context_enabled=True)
    capture=ProviderCapture(reasoner.provider);reasoner.provider=capture
    audit=dict(mode='REAL_RELEVANCE_CHECKS_ARCHIVED_REAL_INSIGHTS_FICTIONAL_TIMED_TEXT',
        max_new_paid_calls=6,paid_calls=0,source_audit=str(source),initial_generation='ARCHIVED_NOT_TIMED',
        audio=False,retries=0,search=False,human_review='PENDING',runs=[])
    for scenario in SCENARIOS:
        origin=next(r for r in prior['runs'] if r['case_id']==scenario['source'] and r['condition']==scenario['condition'])
        original=deepcopy(origin['requests'][0]['output']);original.pop('speaker_assignments',None)
        full_calls=[]
        def archived(snapshot):
            if full_calls:raise RuntimeError('UNEXPECTED_FULL_REGENERATION_NO_PAID_FALLBACK')
            full_calls.append(snapshot['state_version'])
            assert original['state_version']==snapshot['state_version']
            return deepcopy(original)
        reasoner.reason=archived
        state=ConversationState('relevance-'+scenario['id'],topic=origin['title']);state.app_user_speaker_id='adult-1'
        engine=Engine(state,reasoner,relevance_enabled=True,require_render_ack=True)
        engine.controls(consent_active=True)
        case=next(c for c in CASES if c['id']==scenario['source'])
        for n,(role,text) in enumerate(case['seed'],1):engine.push(turn(f't{n}',role,text,(n-1)*6000,n*6000-500))
        initial=engine.prepare(20000)
        role,text=scenario['preceding'];engine.push(turn('t4',role,text,20100,20500))
        seed_decision=engine.commit(initial,20600)
        assert seed_decision['analysis_saved_as'],seed_decision
        item=dict(**scenario,original_guidance=original['guidance'],original_output=original,
            seed_transcript=deepcopy(state.snapshot(20600)['session_evidence']),checks=[],timeline=[],decisions=[],renders=[])
        audit['runs'].append(item)
        started=monotonic();clock=lambda:21000+round((monotonic()-started)*1000)
        capture.run,capture.clock=item,clock
        role,text=scenario['continuing'];words=text.split();events=[]
        for i in range(1,len(words)+1):
            at=400+round(2100*i/(len(words)+1))
            events.append((21000+at,turn('t5',role,' '.join(words[:i]),21400,21000+at,'TRANSCRIPT_PARTIAL')))
        events.append((23500,turn('t5',role,text,21400,23500)))
        jobs=CoachingJobs(engine,quiet_ms=120);jobs.submit(clock());ei=di=0;acks=[]
        try:
            while clock()<56000:
                now=clock()
                while ei<len(events) and events[ei][0]<=now:
                    planned,event=events[ei];engine.push(event)
                    partial=event['event_type']=='TRANSCRIPT_PARTIAL'
                    engine.controls(child_is_speaking=partial,asr_reliability='INSUFFICIENT' if partial else 'ADEQUATE')
                    item['timeline'].append(dict(at_ms=now,planned_ms=planned,event=deepcopy(event),
                        during_check=bool(jobs.future and not jobs.future.done())))
                    ei+=1
                    if not partial and len(item['checks'])<2:jobs.submit(now)
                if len(item['checks'])>=2:jobs.pending=None
                jobs.pump(now)
                while di<len(state.decisions):
                    d=deepcopy(state.decisions[di]);di+=1
                    if d is not None and d['decided_at_ms']>=21000:
                        item['decisions'].append(d)
                        if d.get('issued'):acks.append((now+50,d['display_id']))
                for due,did in list(acks):
                    if now>=due:
                        acks.remove((due,did));ack=engine.acknowledge_render(did,now)
                        item['renders'].append(dict(at_ms=now,ack=ack,card=engine.presentation(now)['card'],
                            latest_turn_end_to_simulated_render_ms=now-state.snapshot(now)['latest_turn']['end_ms']))
                if ei==len(events) and not jobs.future and not jobs.pending and not acks:break
                sleep(.01)
            if jobs.future:raise RuntimeError('REPLAY_DEADLINE_NO_SUCCESS_CLAIM')
            item['preparation']=engine.preparation_diagnostics(clock())
            item['final_transcript']=state.snapshot(clock())['session_evidence']
            item['elapsed_ms']=clock()-21000
        finally:
            jobs.close();audit['paid_calls']=capture.calls;dump(out/'audit.json',audit)
        print(json.dumps(dict(case=scenario['id'],calls=len(item['checks']),total_calls=capture.calls,
            verdicts=[c['output'].get('verdict') if c['output'] else c['error'] for c in item['checks']],
            renders=len(item['renders']))),flush=True)
    audit['status']='COMPLETED';dump(out/'audit.json',audit)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--source',type=Path,default=Path('reports/coaching-moving-20261113/real/audit.json'))
    parser.add_argument('--allow-paid-api',action='store_true')
    args=parser.parse_args();run(args.out,args.source,args.allow_paid_api)
