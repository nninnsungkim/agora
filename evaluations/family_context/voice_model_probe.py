"""Six-request actual-model check of the family voice context loop.

Only the previously approved public classroom transcript is sent. No new audio,
fictional dialogue, authored reference answer, search, retries or role inference.
This functional snapshot probe is not a continuing-conversation latency test.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic

from evaluations.speech_pilot.fixed_coach import FrozenSpeech, protocol, dump, read
from evaluations.speech_pilot.run import secret
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from src.family.compiler import LLMCompiler
from src.family.companion import CompanionPilot
from src.family.evidence import reliable_source
from src.family.repository import Repository, ref
from src.family.service import FamilyService
from src.session_starters import SessionWorkshop
from src.family.models import sessions
from sqlalchemy import update

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'reports/family-voice-model-20261121'
SOURCE_CONTEXT=(
    'Integration evaluation using a public recorded class with an adult educator '
    'and adult learner, stored in a fictional family. PARENT and CHILD identify '
    'facilitator and learner roles here, not actual age or kinship. '
    'The recording operator is not a participant. No real family profile is established.')


class Attempts:
    def __init__(self,out):
        self.out=out;self.path=out/'request-budget.json';self.lock=Lock()
        self.value=read(self.path)
        if self.value['approved_requests']!=6 or self.value['attempts']:
            raise ValueError('A fresh, explicitly authorized six-request ledger is required')
        self.stage=None

    def wrap(self,provider,component):
        original=provider.request
        def request(packet,**options):
            with self.lock:
                if len(self.value['attempts'])>=6:raise ProviderError('SIX_CALL_PROBE_LIMIT')
                attempt=len(self.value['attempts'])+1
                row=dict(attempt=attempt,stage=self.stage,component=component,
                         task=options.get('task','COACHING'),status='RESERVED_BEFORE_TRANSPORT')
                self.value['attempts'].append(row);dump(self.path,self.value)
                record=dict(stage=self.stage,component=component,input=deepcopy(packet),options=deepcopy(options))
                if component=='compiler':
                    packet=dict(packet,evaluation_context=SOURCE_CONTEXT)
                    record['input']=deepcopy(packet)
                dump(self.out/f'request-{attempt}-input.json',record)
            started=monotonic()
            try:
                output=original(packet,**options)
                row['status']='COMPLETED'
                dump(self.out/f'request-{attempt}-output.json',dict(output=output,telemetry=provider.telemetry[-1]))
                return output
            except Exception as error:
                row['status']='FAILED_COUNTS_AGAINST_LIMIT';row['error']=str(error)
                raise
            finally:
                row['elapsed_ms']=round((monotonic()-started)*1000)
                with self.lock:dump(self.path,self.value)
        provider.request=request


def stored_state(family):
    data=family.library()
    return {key:data[key] for key in ('version','people','sources','claims','entities','links','jobs')}


def ingest_saved(app,sid,events,clock):
    for row in events:
        clock[0]=round(1000+row['at_ms'])
        event=deepcopy(row['event']);event['session_id']=sid
        for key in ('start_ms','end_ms'):event[key]+=1000
        for word in event['word_timings']:
            word['start_ms']+=1000;word['end_ms']+=1000
        app.ingest(sid,event,include_diagnostics=False)


def set_replay_origin(family,app,sid,events):
    """Fast replay is historical: do not date its later turns in the future."""
    last_end=max(row['event']['end_ms'] for row in events)
    timestamp=(datetime.now(timezone.utc)-timedelta(milliseconds=last_end+61000)).isoformat()
    with family.repo.transaction() as connection:
        connection.execute(update(sessions).where(sessions.c.family_id==family.family_id,sessions.c.id==sid)
                           .values(created_at=timestamp))
    app.context_session=family.repo.session(family.family_id,sid)


def compile_once(family,attempts,stage,out):
    attempts.stage=stage
    before=len(attempts.value['attempts'])
    if not family.worker.run_once():raise ValueError('Expected one pending compilation')
    state=stored_state(family)
    dump(out/(stage+'-state.json'),state)
    print(json.dumps(dict(stage=stage,new_calls=len(attempts.value['attempts'])-before,
        jobs=[dict(status=j['status'],error=j['error']) for j in state['jobs']],claims=len(state['claims']))),flush=True)
    if any(j['status'] in ('FAILED','RETRY') for j in state['jobs']):
        raise ValueError('Compilation failed; no automatic retry will run')
    return state


def coach_once(app,attempts,stage,out):
    attempts.stage=stage
    app.refresh_context()
    snapshot=app.engine.state.snapshot(app.now())
    dump(out/(stage+'-snapshot.json'),snapshot)
    candidate=app.engine.prepare_snapshot(snapshot)
    decision=app.engine.commit(candidate,app.now())
    dump(out/(stage+'-candidate.json'),candidate)
    dump(out/(stage+'-decision.json'),decision)
    print(json.dumps(dict(stage=stage,decision=decision['decision'],guidance=decision.get('guidance'),
                          error=candidate.get('error'),validation_error=candidate.get('validation_error')),ensure_ascii=True),flush=True)
    # A server issue is not a browser paint or a measured parent exposure.
    return dict(snapshot=snapshot,decision=decision,candidate=candidate)


def run(out=OUT):
    out=Path(out)
    if (out/'result.json').exists():raise ValueError('Do not overwrite or replay a completed model probe')
    attempts=Attempts(out)
    fixed=protocol()
    original_hashes={p.relative_to(ROOT).as_posix():sha256(p.read_bytes()).hexdigest()
        for p in (ROOT/'src').rglob('*') if p.is_file() and p.suffix in ('.py','.txt')}
    os.environ['OPENAI_API_KEY']=secret('OPENAI_API_KEY')
    os.environ['EDE_TIMEOUT_SECONDS']='90'
    compiler=LLMCompiler(allow_paid_api=True,max_calls=6)
    reasoner=GuidedReasoner(allow_paid_api=True,max_calls=6,context_enabled=True,enable_search=False)
    attempts.wrap(compiler.provider,'compiler');attempts.wrap(reasoner.provider,'session_and_coach')
    result=dict(mode='ACTUAL_MODEL_SAVED_PUBLIC_TRANSCRIPT',status='RUNNING',new_audio=False,
                new_roles=False,actual_browser_delivery=False,dialogue_timing='FUNCTIONAL_SNAPSHOTS_NOT_REALTIME',
                events_sha256=fixed['events_sha256'],errors=[])
    try:
        with TemporaryDirectory(prefix='agora-public-family-model-') as directory:
            repo=Repository('sqlite:///'+(Path(directory)/'family.db').as_posix(),initialize=True)
            family=FamilyService(repo,'fictional-public-classroom-model-probe',family_voice=True,
                transcribe=FrozenSpeech(fixed['frozen_roles']),compiler=compiler)
            try:
                people=family.onboard(dict(context_consent_active=True,
                    parent_name='Public adult educator',child_name='Public adult learner'))['people']
                child=next(p['id'] for p in people if p['kind']=='CHILD')
                family.companion=CompanionPilot(family,child)
                app=family.rehearsal
                sid=app.begin_context(dict(adult_script_consent=True,child_assent=True,input_kind='ADULT_AUDIO',
                    child_id=child,topic='Florida and making a case',share_recording_transcript=False))['session_id']
                clock=[1000];app.now=lambda:clock[0]
                set_replay_origin(family,app,sid,fixed['events'])
                ingest_saved(app,sid,fixed['events'],clock)
                app.control(sid,'end')
                original=stored_state(family)
                assert len(original['sources'])==24
                assert sum(reliable_source(s) for s in original['sources'])==17
                result['original_final_count']=24;result['original_eligible_count']=17
                dump(out/'original-state.json',original)
                compiled=compile_once(family,attempts,'1-original-compile',out)

                app.session_starters=SessionWorkshop(reasoner.provider)
                attempts.stage='2-original-session-creation'
                inbox=family.companion.reply(dict(text='Florida',request_id='public-source-real-generation'))
                dump(out/'2-generated-inbox.json',inbox)
                chosen=next(m['choices'][0] for m in reversed(inbox['messages']) if m.get('choices'))
                result['generated_choices']=next(m['choices'] for m in reversed(inbox['messages']) if m.get('choices'))

                # Supply only the actual opening exchange in the second replay.
                # Automatic scheduling is paused for this bounded snapshot probe.
                app.reasoner=reasoner
                current=app.begin_context(dict(adult_script_consent=True,child_assent=True,input_kind='ADULT_AUDIO',
                    child_id=child,starter={'id':chosen['id']},share_recording_transcript=True))['session_id']
                app.coaching_jobs.submit=lambda *args,**kwargs:None
                app.coaching_jobs.pump=lambda *args,**kwargs:None
                app.engine.state.context_note=SOURCE_CONTEXT
                cutoff=max(r['at_ms'] for r in fixed['events'] if r['event']['event_type']=='TRANSCRIPT_FINAL'
                           and r['event']['end_ms']<=46080)
                current_events=[r for r in fixed['events'] if r['at_ms']<=cutoff]
                set_replay_origin(family,app,current,current_events)
                ingest_saved(app,current,current_events,clock)
                wall=monotonic();origin=clock[0];app.now=lambda:round(origin+(monotonic()-wall)*1000)
                first=coach_once(app,attempts,'3-original-coaching',out)

                # Revise only an ALREADY ELIGIBLE source, preserving every word.
                # This checks revision propagation, not acoustic correction quality.
                by_id={s['id']:s for s in original['sources']}
                cited=[r for claim in compiled['claims'] for r in claim['source_refs']]
                target=next((by_id[r['source_id']] for r in cited if r['source_id'] in by_id
                             and reliable_source(by_id[r['source_id']])),None)
                target=target or next(s for s in original['sources'] if reliable_source(s))
                changed=family.note(dict(record_id=target['id'],revision=target['revision'],text=target['text']))
                assert changed['revision']==target['revision']+1 and changed['text']==target['text']
                result['revision_probe']=dict(source_id=target['id'],old_revision=target['revision'],
                    new_revision=changed['revision'],text_unchanged=True,originally_eligible=True)
                corrected=compile_once(family,attempts,'4-revision-compile',out)
                app.refresh_context()
                dump(out/'4-revised-coaching-context.json',app.engine.state.snapshot(app.now()))
                assert all(r['revision']==changed['revision'] for claim in corrected['claims']
                           for r in claim['source_refs'] if r['source_id']==target['id'])

                family.erase(dict(record_id=target['id'],revision=changed['revision']))
                deleted=compile_once(family,attempts,'5-deletion-compile',out)
                assert all(r['source_id']!=target['id'] for claim in deleted['claims'] for r in claim['source_refs'])
                second=coach_once(app,attempts,'6-after-deletion-coaching',out)
                assert all(r['source_id']!=target['id'] for entry in second['snapshot']['context_source_manifest']
                           for r in entry['source_refs'])
                for name,record in [('original',first),('after_deletion',second)]:
                    snapshot=record['snapshot']
                    result[name]=dict(guidance=record['candidate']['reasoning'].get('guidance'),
                        governor_decision=record['decision']['decision'],
                        governor_reasons=record['decision']['reason_codes'],
                        context_records=len(snapshot['family_context']),historical_sources=len(snapshot['historical_evidence']),
                        context_cited=record['candidate']['reasoning']['safeguards'].get('context_source_ids',[]),
                        error=record['candidate'].get('error'),validation_error=record['candidate'].get('validation_error'))
                result['status']='COMPLETED'
            finally:
                family.close();repo.close()
    except Exception as error:
        result['status']='FAILED';result['errors'].append(type(error).__name__+': '+str(error))
        raise
    finally:
        result['attempts']=len(attempts.value['attempts'])
        result['production_unchanged']=all(sha256((ROOT/path).read_bytes()).hexdigest()==digest
                                         for path,digest in original_hashes.items())
        dump(out/'result.json',result)
        print(json.dumps(result,ensure_ascii=True),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-api',action='store_true')
    parser.add_argument('--out',type=Path,default=OUT)
    options=parser.parse_args()
    if not options.allow_paid_api:parser.error('Explicit paid-call authorization is required')
    run(options.out)
