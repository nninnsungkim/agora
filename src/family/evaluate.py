"""Matched authored-history comparison. Default produces inputs only, never fake model results."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from .repository import Repository, stable
from .service import FamilyService
from .compiler import LLMCompiler
from ..ede.guided_reasoner import GuidedReasoner
from ..ede.engine import Engine
from ..ede.state import ConversationState
from ..ede.context import coaching_context
from ..human_review import review_package, write_review_html
from evaluations.family_context.fixtures import FAMILIES


class CallBudget:
    def __init__(self,maximum):self.maximum=maximum;self.calls=0
    def wrap(self,provider):
        budget=self
        class Bound:
            def reason(self,value):
                if budget.calls>=budget.maximum: raise RuntimeError('FAMILY_EVAL_CALL_BUDGET_EXHAUSTED')
                budget.calls+=1;return provider.reason(value)
            def __getattr__(self,name):return getattr(provider,name)
        return Bound()


def run(output,*,real=False,allow_paid_api=False,max_calls=8,family_count=3):
    if real and not allow_paid_api:raise ValueError('Actual model requests require --allow-paid-api.')
    if not 1<=max_calls<=30 or not 1<=family_count<=3:raise ValueError('Bound calls to 1–30 and families to 1–3.')
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    repository=Repository('sqlite:///:memory:',initialize=True);budget=CallBudget(max_calls);rows=[];search_results=[];compile_jobs=[];compiler_outputs=[];telemetry=[]
    for family in FAMILIES[:family_count]:
        compiler=LLMCompiler(allow_paid_api=allow_paid_api,max_calls=max_calls) if real else None
        if real:
            compiler.provider.max_output_tokens=2000
            compiler.provider=budget.wrap(compiler.provider)
        service=FamilyService(repository,family['id'],compiler=compiler)
        try:
            data=service.onboard(dict(context_consent_active=True,parent_name=family['parent'],child_name=family['child']))
            parent=next(p['id'] for p in data['people'] if p['kind']=='PARENT');child=next(p['id'] for p in data['people'] if p['kind']=='CHILD')
            service.note(dict(text=family['philosophy'],kind='PHILOSOPHY',subject_id=parent,event_id='philosophy'))
            service.note(dict(text=family['observation'],kind='GROWTH_OBSERVATION',subject_id=child,event_id='observation'))
            for index,turns in enumerate(family['sessions'][:3]):
                sid=stable(family['id'],'history',str(index));repository.begin(family['id'],sid,parent,child,family['topic'])
                for number,(role,text) in enumerate(turns):
                    turn=dict(turn_id='h'+str(number),speaker=role,text=text,transcript_status='FINAL',transcript_version=1,
                        input_kind='SYNTHETIC_TEXT',source='AUTHORED_ENGLISH_TEXT',asr_confidence=1)
                    repository.put_source(family['id'],external_key=sid+':'+str(number),text_value=text,kind='TRANSCRIPT',
                        subject_id=parent if role=='PARENT' else child,session_id=sid,data=turn,
                        occurred_at=f'2026-10-{10+index:02d}T12:00:00+00:00',queue=False)
                repository.enqueue(family['id'],'session:'+sid)
            if real:
                for _ in range(5):
                    service.worker.run_once()
                    compiler_outputs.append(deepcopy(compiler.last_output))
                telemetry.extend(deepcopy(compiler.provider.telemetry))
            for query in family['queries']:
                found=repository.search(family['id'],query)
                search_results.append(dict(family=family['id'],query=query,returned_source_or_claim_count=len(found),
                    family_scope_pass=all(r['record']['family_id']==family['id'] for r in found),
                    note='Coverage of authored keywords, not semantic retrieval accuracy.'))
            state=ConversationState(stable(family['id'],'current'),topic=family['topic'])
            state.set_controls(consent_active=True,context_consent_active=True)
            for index,(role,text) in enumerate(family['sessions'][3]):
                state.append(dict(turn_id='t'+str(index),speaker=role,speaker_id=role.lower(),text=text,
                    start_ms=index*1000,end_ms=index*1000+900,input_kind='SYNTHETIC_TEXT',asr_confidence=1))
            combined=service.pack(child,family['topic'])
            retrieval=deepcopy(combined);retrieval['records']=[r for r in retrieval['records'] if r['record_id'].startswith('src:')]
            raw_ids={r['record_id'] for r in retrieval['records']}
            retrieval['source_manifest']=[r for r in retrieval['source_manifest'] if r['context_source_id'] in raw_ids]
            raw_sources={r['source_id'] for record in retrieval['source_manifest'] for r in record['source_refs']}
            retrieval['evidence']=[r for r in retrieval['evidence'] if r['id'] in raw_sources]
            hits=repository.search(family['id'],family['topic'],limit=8)
            for hit in hits:
                if hit['kind']!='source':continue
                source=hit['record'];cid='src:'+source['id'];refs=[dict(source_id=source['id'],revision=source['revision'])]
                if not any(r['record_id']==cid for r in retrieval['records']):retrieval['records'].append(dict(record_id=cid,text=source['text'],source_refs=refs))
                if not any(r['context_source_id']==cid for r in retrieval['source_manifest']):retrieval['source_manifest'].append(dict(context_source_id=cid,source_refs=refs))
                if not any(r['id']==source['id'] for r in retrieval['evidence']):retrieval['evidence'].append(source)
            retrieval['version']=sha256(json.dumps(retrieval,sort_keys=True).encode()).hexdigest()
            for condition in ('CURRENT_ONLY','RETRIEVAL_ONLY','COMPILE_AND_RETRIEVAL'):
                candidate_state=deepcopy(state)
                reasoner=GuidedReasoner(allow_paid_api=True,max_calls=max_calls,context_enabled=True,enable_search=False) if real else None
                if real:
                    reasoner.provider.max_output_tokens=700
                    reasoner.provider=budget.wrap(reasoner.provider)
                engine=Engine(candidate_state,reasoner)
                try:
                    if condition!='CURRENT_ONLY':engine.set_family_context(retrieval if condition=='RETRIEVAL_ONLY' else combined)
                    snapshot=candidate_state.snapshot(4000)
                    prediction=model_output=None
                    if real:
                        candidate=engine.prepare(4000);prediction=engine.commit(candidate,4000)
                        model_output=candidate['reasoning'] if not candidate['error'] else None
                    rows.append(dict(case=family['id']+'-'+condition,input_snapshot=snapshot,model_output=model_output,
                        prediction=prediction or {},condition=condition,input_context=coaching_context(snapshot)))
                finally:engine.close()
                if real:telemetry.extend(deepcopy(reasoner.provider.telemetry))
            compile_jobs.extend(service.library()['jobs'])
        finally:service.close()
    repository.close()
    summary=dict(input_kind='AUTHORED_ENGLISH_TEXT',mode='REAL_MODEL_ON_FICTIONAL_TEXT' if real else 'INPUT_PACK_ONLY_NO_MODEL',
        actual_model_attempts=budget.calls,completed_model_responses=sum(r['model_output'] is not None for r in rows),
        human_reviews=0,participant_outcome_measurements=0,rows=len(rows),families=family_count,
        source_sessions=family_count*3,current_sessions=family_count,
        search_questions=len(search_results),search_results=search_results,compiler_jobs=compile_jobs,
        limitations=['Draft authored cases; no actual child speech.','No model output in input-only mode.',
            'Recall/quality/latency benefits require matched real responses and explicit human review.',
            'COMPILE_AND_RETRIEVAL without successful compiler jobs is not a tested compiled-memory treatment.'])
    (output/'rows.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'compiler-outputs.json').write_text(json.dumps(compiler_outputs,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'telemetry.json').write_text(json.dumps(telemetry,ensure_ascii=False,indent=2),encoding='utf-8')
    package=review_package([output/'rows.json'])
    for row,record in zip(package['rows'],rows):
        row['provided_family_context']=record['input_snapshot'].get('family_context',[])
        row['historical_evidence']=record['input_snapshot'].get('historical_evidence',[])
        row['development_label']='Matched authored family history'
    (output/'review.json').write_text(json.dumps(package,ensure_ascii=False,indent=2),encoding='utf-8')
    if real and not (output/'review.html').exists():write_review_html(package,output/'review.html')
    print(json.dumps({k:summary[k] for k in ('mode','actual_model_attempts','completed_model_responses','human_reviews','rows','search_questions')},indent=2))
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True);parser.add_argument('--real-model',action='store_true')
    parser.add_argument('--allow-paid-api',action='store_true');parser.add_argument('--max-calls',type=int,default=8)
    parser.add_argument('--families',type=int,default=3)
    args=parser.parse_args();run(args.out,real=args.real_model,allow_paid_api=args.allow_paid_api,max_calls=args.max_calls,family_count=args.families)


if __name__=='__main__':main()
