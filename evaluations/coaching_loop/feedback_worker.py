"""Final-profile follow-ups through real CoachingJobs, not checkpoint inference.

Authored text and archived initial render only. No ASR, browser, artificial ACK,
new reviewer, or model retries. --prepare/--fixture never make paid requests.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Lock
from time import monotonic, sleep
from unittest.mock import patch

from src.coaching_jobs import CoachingJobs
from src.ede.engine import Engine
from src.ede.reasoner import ProviderError
from src.ede.guided_reasoner import GuidedReasoner
from .feedback_continuing import (ARCHIVE, START_MS, FixtureClock, FixtureProvider, _target_state, read,
                                  restore, save, word_schedule)
from .feedback_continuations import CASES

PER_CASE_CAP = 20
MAX_REQUESTS = 40
TAIL_MS = 30000


def common_start_ms():
    """Both restored commits must exist before either worker clock begins."""
    return max(START_MS, *(read(ARCHIVE/f"{case['id']}-{case['saved_repetition']}-decision.json")
                          ['decided_at_ms'] for case in CASES))+1


def hashes():
    return {str(p):sha256(p.read_bytes()).hexdigest() for p in Path('src').rglob('*')
            if p.is_file() and p.suffix in ('.py','.txt','.json')}


def prepare(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    protocol = dict(mode='FINAL_PROFILE_REAL_COACHING_JOBS_AUTHORED_TEXT', cases=CASES,
        max_requests=MAX_REQUESTS, per_case_cap=PER_CASE_CAP, start_ms=common_start_ms(),
        worker='Unmodified CoachingJobs; submit on final, pump continuously and normal presentation checks.',
        initial='Exact archived initial commit; controlled original render. Both fresh Jobs start after both commits exist.',
        observations='Original opportunity/c1, later reviews, preservation at every commit/final and source EOF.',
        clock='Paid runs 1.0 real time; fixture may accelerate.',
        tail_ms=TAIL_MS, checkpoints_do_not_dispatch=True, new_render_ack=False,
        audio=False, browser=False, search=False, retries=False, family_effect=False)
    path = out/'protocol.json'
    if path.exists():
        if read(path) != json.loads(json.dumps(protocol)):
            raise RuntimeError('PROTOCOL_CHANGED_NO_OVERWRITE')
        return out
    save(path, protocol)
    for case in CASES:
        engine, provenance = restore(case)
        try:
            save(out/(case['id']+'-initial.json'), dict(provenance=provenance,
                 snapshot=engine.state.snapshot(common_start_ms())))
        finally:
            engine.close()
    return out


class WorkerJournal:
    """One durable cap includes existing generation AND scope requests."""
    def __init__(self, out, cap, *, fixture=False, per_case_limit=PER_CASE_CAP):
        self.out, self.path = Path(out), Path(out)/'request-budget.json'
        if self.path.exists():
            raise RuntimeError('EXISTING_LEDGER_NO_AUTOMATIC_REPEAT')
        self.lock = Lock()
        self.ledger = dict(limit=cap, per_case_limit=per_case_limit, remaining=cap,
                           fixture=fixture, attempts=[], blocked=[], retries=0)
        self.stopped_cases = set()
        save(self.path, self.ledger)

    def attach(self, provider, case_id, clock, events):
        journal = self
        class Transport:
            def __getattr__(self, name):
                return getattr(provider, name)

            def reason(self, packet):
                return self.request(packet, task='COACHING', prompt=provider.prompt,
                    output_schema=provider.output_schema,max_output_tokens=provider.max_output_tokens)

            def request(self, packet, **options):
                task = options.get('task', 'COACHING')
                with journal.lock:
                    used = sum(row['case_id']==case_id for row in journal.ledger['attempts'])
                    reason = ('UNEXPECTED_TASK' if task not in ('COACHING','DISCUSSION_SCOPE') else
                              'CASE_STOPPED_AFTER_ERROR' if case_id in journal.stopped_cases else
                              'REQUEST_BUDGET_EXHAUSTED' if not journal.ledger['remaining'] or used>=journal.ledger['per_case_limit'] else None)
                    if reason:
                        journal.ledger['blocked'].append(dict(case_id=case_id,task=task,at_ms=clock(),reason=reason))
                        save(journal.path, journal.ledger)
                        raise ProviderError(reason)
                    number = len(journal.ledger['attempts'])+1
                    row = dict(number=number,case_id=case_id,task=task,at_ms=clock(),
                               status='RESERVED_BEFORE_SEND',events_before=len(events),
                               prompt_sha256=sha256(options.get('prompt',provider.prompt).encode()).hexdigest(),
                               max_output_tokens=options.get('max_output_tokens',provider.max_output_tokens))
                    journal.ledger['attempts'].append(row)
                    journal.ledger['remaining'] -= 1
                    save(journal.path, journal.ledger)
                    save(journal.out/f'request-{number}-input.json', packet)
                start, telemetry_start = monotonic(), len(getattr(provider,'telemetry',[]))
                try:
                    result = provider.request(packet, **options)
                    save(journal.out/f'request-{number}-output.json', result)
                    row['status'] = 'COMPLETED'
                    return result
                except BaseException as error:
                    row.update(status='FAILED_NO_RETRY',error=str(error))
                    journal.stopped_cases.add(case_id)
                    raise
                finally:
                    row.update(completed_at_ms=clock(), elapsed_ms=round((monotonic()-start)*1000,3),
                        events_after=len(events),
                        new_partials=sum(e['event_type']=='TRANSCRIPT_PARTIAL' for e in events[row['events_before']:]),
                        new_finals=sum(e['event_type']=='TRANSCRIPT_FINAL' for e in events[row['events_before']:]),
                        telemetry=deepcopy(getattr(provider,'telemetry',[])[telemetry_start:]))
                    with journal.lock:
                        save(journal.path, journal.ledger)
        return Transport()


def make_reasoner(cap, *, paid=False, time_scale=1):
    if paid:
        from evaluations.speech_pilot.run import secret
        os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
        reasoner = GuidedReasoner(allow_paid_api=True,max_calls=cap,model='gpt-6.1-terra',
            reasoning_effort='low',enable_search=False,context_enabled=True,deep_nudges=False)
    else:
        with patch.dict('os.environ',{'OPENAI_API_KEY':'OFFLINE_NOT_A_KEY'}):
            reasoner = GuidedReasoner(allow_paid_api=True,max_calls=cap,model='gpt-6.1-terra',
                reasoning_effort='low',enable_search=False,context_enabled=True,deep_nudges=False)
        fixture = FixtureProvider(reasoner.provider,time_scale)
        fixture.response_seconds = 3
        original_request = fixture.request
        def request(packet, **options):
            if options.get('task')=='DISCUSSION_SCOPE':
                fixture.delay(.2)
                return dict(state_version=packet['state_version'], changed_at_turn_id=None,recap_turn_id=None)
            return original_request(packet, **options)
        fixture.request = request
        reasoner.provider = fixture
    return reasoner


def replay(case, journal, *, paid=False, time_scale=1):
    restored, provenance = restore(case)
    state = restored.state
    initial_decision_count = len(state.decisions)
    restored.close()
    reasoner = make_reasoner(journal.ledger['limit'],paid=paid,time_scale=time_scale)
    engine = Engine(state,reasoner,require_render_ack=True,preparation_enabled=False)
    started = monotonic()
    start_ms=common_start_ms()
    clock = lambda:start_ms+round((monotonic()-started)*1000/time_scale)
    simulated = not paid and time_scale < 1
    if simulated:
        clock = reasoner.provider.clock = FixtureClock(start_ms)
    result = dict(case_id=case['id'],provenance=provenance,events=[],commits=[],preparations=[],
        timeline=[],new_render_ack=False,worker_resumed=False,worker_started_at_ms=start_ms)
    if simulated:
        result['clock'] = 'AUTHORED_LOGICAL_MILLISECONDS'
    reasoner.provider = journal.attach(reasoner.provider,case['id'],clock,result['events'])
    result['configuration'] = dict(model=reasoner.provider.model,reasoning_effort=reasoner.provider.reasoning_effort,
        prompt_sha256=sha256(reasoner.provider.prompt.encode()).hexdigest(),
        schema_sha256=sha256(json.dumps(reasoner.output_schema,sort_keys=True).encode()).hexdigest(),
        interval_ms=reasoner.delivery_interval_ms,opportunity_led=reasoner.opportunity_led)
    original_prepare, original_commit = engine.prepare_snapshot, engine.commit

    def prepare_snapshot(snapshot, **options):
        record = dict(at_ms=clock(),snapshot_version=snapshot['state_version'],
                      latest_turn_id=(snapshot.get('latest_turn') or {}).get('turn_id'),
                      evidence_ids=[t['turn_id'] for t in snapshot['session_evidence']],
                      future_evidence=[t['turn_id'] for t in snapshot['session_evidence'] if t['end_ms']>snapshot['now_ms']])
        result['preparations'].append(record)
        candidate = original_prepare(snapshot, **options)
        record.update(completed_at_ms=clock(),candidate=deepcopy(candidate))
        return candidate

    def commit(candidate, now_ms):
        before = _target_state(engine,provenance['target_opportunity_id'])
        decision = original_commit(candidate,now_ms)
        result['commits'].append(dict(at_ms=now_ms,candidate=deepcopy(candidate),decision=deepcopy(decision),
            before=before,after=_target_state(engine,provenance['target_opportunity_id'])))
        return decision

    # Observation only: same methods/arguments/results, called by real Jobs.
    engine.prepare_snapshot, engine.commit = prepare_snapshot, commit
    jobs = CoachingJobs(engine)
    schedule = [action for action in word_schedule(case) if action[1]==0]
    index, source_end, drain_deadline = 0, None, None

    def observe(kind, now):
        result['timeline'].append(dict(at_ms=now,kind=kind,
            **_target_state(engine,provenance['target_opportunity_id'])))

    def poll(now):
        jobs.pump(now)
        with engine.lock:
            engine.presentation(now)
            jobs.check_active_presentation(now)

    def in_flight():
        return bool(jobs.future or jobs.scope_probe or jobs.ready_candidate)

    try:
        while True:
            now = clock()
            # Process due speech before the next worker poll, as an event loop.
            while index<len(schedule) and schedule[index][0]<=now:
                at, _, payload = schedule[index]
                index += 1
                event = dict(payload,received_at_ms=now)
                engine.controls(child_is_speaking=event['speaker']=='CHILD' and event['event_type']=='TRANSCRIPT_PARTIAL')
                engine.push(event)
                result['events'].append(deepcopy(event))
                if event['event_type']=='TRANSCRIPT_FINAL':
                    jobs.submit(now)
                    observe('FINAL:'+event['turn_id'],now)
            poll(now)
            if source_end is None and index==len(schedule):
                source_end=now
                drain_deadline=now+TAIL_MS
                result['source_eof_at_ms']=now
                observe('SOURCE_EOF',now)
            if source_end is not None and not in_flight():
                break
            if drain_deadline is not None and now>=drain_deadline:
                result['drain_timed_out']=True
                break
            if simulated:
                next_time = schedule[index][0] if index < len(schedule) else now + 200
                clock.advance(next_time, [jobs.future, (jobs.scope_probe or {}).get('future')])
            else:
                sleep(.003 if time_scale==1 else .0005)
        # Preserve and account for every dispatched request, including slow ones.
        for future in (jobs.future,(jobs.scope_probe or {}).get('future')):
            if future:
                try:
                    future.result(timeout=120)
                except Exception as error:
                    result.setdefault('drain_errors',[]).append(type(error).__name__)
        if result.get('drain_timed_out'):
            # Do not poll again: consuming a result can dispatch another call.
            # Its output remains in the journal, but was not committed by Jobs.
            result['uncommitted_work_at_cutoff']=bool(jobs.future or jobs.scope_probe or jobs.ready_candidate)
        observe('SETTLED_END',clock())
        result.update(final_at_ms=clock(),target=_target_state(engine,provenance['target_opportunity_id']),
            final_learning_history=deepcopy(state.learning_history),
            final_display_history=deepcopy(state.display_history),decisions=deepcopy(state.decisions),
            cadence=deepcopy(jobs.cadence.slots),final_transcript=[deepcopy(state.turns[t[0]]) for t in case['turns']])
        attempts=[r for r in journal.ledger['attempts'] if r['case_id']==case['id']]
        blocks=[r for r in journal.ledger['blocked'] if r['case_id']==case['id']]
        result['status']=('INCOMPLETE_OR_FAILED_EVALUATION' if blocks or result.get('drain_timed_out') or
            not attempts or any(r['status']!='COMPLETED' for r in attempts) or
            any(d.get('error') for d in result['decisions'][initial_decision_count:])
            else 'COMPLETED')
        return result
    except Exception as error:
        result.update(status='INCOMPLETE_OR_FAILED_EVALUATION',harness_error=repr(error),
            final_at_ms=clock(),target=_target_state(engine,provenance['target_opportunity_id']),
            final_learning_history=deepcopy(state.learning_history),decisions=deepcopy(state.decisions),
            final_transcript=[deepcopy(state.turns[t[0]]) for t in case['turns'] if t[0] in state.turns])
        return result
    finally:
        # Join before close/detach; a late provider request stays in the ledger.
        jobs.pool.shutdown(wait=True)
        jobs.close()


def run(out, *, paid=False, fixture=False, cap=MAX_REQUESTS,time_scale=1):
    if paid==fixture or not 1<=cap<=MAX_REQUESTS or time_scale<=0 or (paid and time_scale!=1):
        raise ValueError('Choose paid or fixture with a valid cap; paid uses the real-time clock.')
    out=prepare(out)
    journal=WorkerJournal(out,cap,fixture=fixture,per_case_limit=max(1,min(PER_CASE_CAP,cap//len(CASES))))
    protected=hashes()
    result=dict(mode='REAL_MODEL_REAL_COACHING_JOBS' if paid else 'AUTHORED_FIXTURE_REAL_COACHING_JOBS',
        rows=[],protected_hashes=protected,paid_requests=0,fixture_requests=0,
        audio=False,browser=False,retries=False,new_render_ack=False,learning_effect=False)
    save(out/'result.json',result)
    try:
        for case in CASES:
            row=replay(case,journal,paid=paid,time_scale=time_scale)
            result['rows'].append(row)
            save(out/(case['id']+'-result.json'),row)
            result['paid_requests' if paid else 'fixture_requests']=len(journal.ledger['attempts'])
            save(out/'result.json',result)
        result['status']='COMPLETED' if all(r['status']=='COMPLETED' for r in result['rows']) else 'INCOMPLETE_OR_FAILED_EVALUATION'
    finally:
        result['paid_requests' if paid else 'fixture_requests']=len(journal.ledger['attempts'])
        result.setdefault('status','INCOMPLETE_OR_FAILED_EVALUATION')
        result['protected_unchanged']=hashes()==protected
        save(out/'result.json',result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    group=parser.add_mutually_exclusive_group(required=True)
    for name in ('prepare','fixture','paid'):
        group.add_argument('--'+name,action='store_true')
    parser.add_argument('--max-requests',type=int,default=MAX_REQUESTS)
    parser.add_argument('--time-scale',type=float,default=1)
    args=parser.parse_args()
    if args.prepare:
        prepare(args.out)
        print('PREPARED_WITHOUT_API_CALLS')
    else:
        result=run(args.out,paid=args.paid,fixture=args.fixture,cap=args.max_requests,time_scale=args.time_scale)
        print(json.dumps({k:result[k] for k in ('mode','status','paid_requests','fixture_requests','protected_unchanged')}))


if __name__=='__main__':
    main()
