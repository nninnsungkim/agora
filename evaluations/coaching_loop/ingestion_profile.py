"""Offline cost probe of an archived late-session burst; no model requests.

Reconstructs earlier transcript/decision volume, not educational results.
Pass the same audit to both versions. Never use this accelerated timing as
live source-to-display latency.
"""
import argparse
import cProfile
from copy import deepcopy
import json
from pathlib import Path
import pstats
from time import monotonic, perf_counter


def run(audit_path, out):
    from src.family.repository import Repository
    from src.family.service import FamilyService
    audit=json.loads(Path(audit_path).read_text(encoding='utf-8'))
    row=audit['runs'][0]
    events=[e for e in row['events'] if e.get('turn_id')]
    start=next(i for i,e in enumerate(events) if e['turn_id']=='t97')
    selected=events[start:start+28]
    cutoff=selected[0]['received_at_ms']
    repo=Repository('sqlite:///:memory:',initialize=True)
    service=FamilyService(repo,'offline-profile')
    try:
        service.onboard(dict(context_consent_active=True,parent_name='Tutor',child_name='Student'))
        app=service.rehearsal
        sid=app.begin_context(dict(adult_script_consent=True,topic='Offline published transcript cost probe'))['session_id']
        state=app.engine.state
        for e in events[:start]:app.engine.push({**e,'session_id':sid})
        state.decisions=deepcopy([d for d in row['decisions'] if d.get('decided_at_ms',0)<cutoff])
        state.display_history=deepcopy([d for d in row['displays'] if d['issued_at_ms']<cutoff])
        app.started=monotonic()-cutoff/1000
        app.persist()
        from src.guided_events import EVENT_SCHEMA
        durations=[];profile=cProfile.Profile()
        for e in selected:
            payload={k:deepcopy(e[k]) for k in EVENT_SCHEMA['properties'] if k in e}
            payload['session_id']=sid
            began=perf_counter()
            profile.runcall(app.stream_update,sid,payload)
            durations.append(dict(event=e['event_type'],turn=e['turn_id'],ms=(perf_counter()-began)*1000))
        out=Path(out);out.parent.mkdir(parents=True,exist_ok=True)
        out.with_suffix('.json').write_text(json.dumps(dict(mode='OFFLINE_ARCHIVED_STATE_COST_NOT_LIVE_LATENCY',
            events=durations,total_ms=sum(r['ms'] for r in durations)),indent=2),encoding='utf-8')
        with out.with_suffix('.txt').open('w',encoding='utf-8') as f:
            pstats.Stats(profile,stream=f).sort_stats('cumulative').print_stats(35)
        print(json.dumps(dict(events=len(durations),total_ms=round(sum(r['ms'] for r in durations),1))))
    finally:service.close();repo.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--audit',required=True);p.add_argument('--out',required=True)
    a=p.parse_args();run(a.audit,a.out)
