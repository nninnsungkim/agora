"""Offline SQLite timings for real text ingress and one frozen family packet per session."""
from math import ceil
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch
import json

from src.family.models import sources
from src.family.repository import Repository, now
from src.family.service import FamilyService
from tests.test_family_context import authored_event


def measure(n):
    repo=Repository('sqlite:///:memory:',initialize=True)
    service=FamilyService(repo,'fixture')
    try:
        service.onboard(dict(context_consent_active=True,parent_name='Casey',child_name='Maya',child_id='maya'))
        at=now()
        if n:
            with repo.transaction() as conn:
                conn.execute(sources.insert(),[dict(id=f'n{i}',family_id='fixture',external_key=f'n{i}',
                    session_id=None,subject_id='maya',kind='PARENT_NOTE',text=f'Maya compared two fossil footprints in box {i}.',
                    revision=1,occurred_at=at,recorded_at=at,deleted=False,data={}) for i in range(n)])
        pack_ms=[]
        for _ in range(9):
            start=perf_counter_ns()
            service.pack('maya','Fossil footprints')
            pack_ms.append((perf_counter_ns()-start)/1e6)
        app=service.rehearsal
        with patch.object(service,'pack',wraps=service.pack) as packs:
            sid=app.begin_context(dict(adult_script_consent=True,child_id='maya',topic='Fossil footprints'))['session_id']
            pack_version=app.engine.state.family_context_version
            input_ms=[]
            for i in range(35):
                utterance=authored_event(sid,str(i),f'I can see another footprint in box {i}.','CHILD' if i%2 else 'PARENT')
                utterance.update(start_ms=1000*i,end_ms=1000*i+500)
                start=perf_counter_ns()
                app.ingest(sid,utterance,include_diagnostics=False)
                input_ms.append((perf_counter_ns()-start)/1e6)
                app.view(sid,include_diagnostics=False)
            assert packs.call_count==1 and app.engine.state.family_context_version==pack_version
            return dict(existing_sources=n,pack_median_ms=round(median(pack_ms),2), session_pack_calls=packs.call_count,
                turns=len(input_ms),ingest_median_ms=round(median(input_ms),2),
                ingest_p95_ms=round(sorted(input_ms)[ceil(.95*len(input_ms))-1],2))
    finally:
        service.close()
        repo.close()


if __name__=='__main__':
    print(json.dumps([measure(n) for n in (0,50,200,500,1000)],indent=2))
