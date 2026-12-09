"""Offline regression and historical quality review, using existing evaluators.

No paid mode exists here. Saved provider responses exercise the current parser
and Engine; they are not fresh model samples or learning-outcome evidence.
"""
import argparse
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
import io
import json
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from .feedback_audit import read, seed
from .feedback_cases import CASES
from .metadata_isolation_audit import analyze, original_snapshot
from .quality_archive import build_package, quality_summary, write_package

ROOT=Path(__file__).resolve().parents[2]
REGISTRY=Path(__file__).with_name('benchmark_registry.json')


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
                            separators=(',',':')).encode('utf-8')).hexdigest()


def file_path(name):
    path=(ROOT/name).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError('ARCHIVE_PATH_OUTSIDE_PROJECT')
    return path


def save(path,value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def runtime_hashes():
    return {str(p.relative_to(ROOT)):sha256(p.read_bytes()).hexdigest()
            for folder in ('src','web') for p in (ROOT/folder).rglob('*')
            if p.is_file() and p.suffix in ('.py','.txt','.json','.js','.mjs','.html','.css')}


def validate_registry(registry):
    if registry.get('schema_version')!='coaching.benchmark.registry.v1':
        raise ValueError('UNSUPPORTED_BENCHMARK_REGISTRY')
    for source in registry['sources']:
        if sha256(file_path(source['path']).read_bytes()).hexdigest()!=source['sha256']:
            raise ValueError('ARCHIVE_HASH_CHANGED: '+source['path'])
    reserve=read(file_path(registry['validation_reserve']))
    conversations=registry['development_conversations']+reserve['known_development_conversations']+reserve['conversations']
    identifiers, owners={},{}
    for row in conversations:
        cid, split=row['conversation_id'],row['split']
        if cid in identifiers or split not in ('development','validation'):
            raise ValueError('DUPLICATE_OR_UNKNOWN_CONVERSATION_SPLIT')
        identifiers[cid]=row
        keys=list(row['leakage_keys'])
        if row.get('content_sha256'):keys.append('content:'+row['content_sha256'])
        for key in keys:
            if key in owners and owners[key]!=split:
                raise ValueError('CROSS_SPLIT_SOURCE_OR_PARTICIPANT_LEAKAGE')
            owners[key]=split
        if split=='validation':
            raw=file_path(row['source_path']).read_bytes()
            if sha256(raw).hexdigest()!=row['source_sha256'] or digest(json.loads(raw))!=row['content_sha256']:
                raise ValueError('RESERVED_SOURCE_CHANGED')
            if row['status']!='RESERVED_NOT_RUN' or row['license']!='CC-BY-4.0':
                raise ValueError('VALIDATION_RESERVATION_NOT_READY')
            if 'cc-by-4.0' not in file_path(row['license_evidence_path']).read_text(encoding='utf-8').lower():
                raise ValueError('MISSING_LICENSE_EVIDENCE')
    ids=set()
    for row in registry['feedback_archive']+registry['followup_archive']:
        if row['id'] in ids:raise ValueError('DUPLICATE_ARCHIVE_ID')
        ids.add(row['id'])
        if identifiers.get(row['conversation_id'],{}).get('split')!='development':
            raise ValueError('USED_ARCHIVE_MUST_BE_DEVELOPMENT')
    return dict(status='PASS',development_conversations=sum(c['split']=='development' for c in conversations),
        validation_conversations=sum(c['split']=='validation' for c in conversations),
        validation_status='RESERVED_NOT_RUN',cross_split_leaks=0,
        validation_language_and_suitability='PENDING_REVIEW',
        limitations=['Reserved source is actual K-12 math tutoring, not parent-child inquiry.',
                    'No local run reference found; global prior exposure is not established.'])


def validate_experiment(plan,registry):
    """Declare what a later model test could establish; never authorize calls."""
    validate_registry(registry)
    if plan.get('schema_version')!='coaching.experiment.v1':
        raise ValueError('UNSUPPORTED_EXPERIMENT_PLAN')
    if plan.get('dataset_sha256')!=digest(registry):
        raise ValueError('EXPERIMENT_DATASET_VERSION_MISMATCH')
    if not plan.get('hypothesis') or not plan.get('primary_metric') or not plan.get('success_criteria'):
        raise ValueError('DECLARE_HYPOTHESIS_METRIC_AND_SUCCESS_BEFORE_RUNNING')
    reserve=read(file_path(registry['validation_reserve']))
    rows=registry['development_conversations']+reserve['known_development_conversations']+reserve['conversations']
    by_id={r['conversation_id']:r for r in rows}
    selected=plan.get('conversation_ids',[])
    split=plan.get('split')
    if (not selected or len(set(selected))!=len(selected) or split not in ('development','validation') or
            any(by_id.get(cid,{}).get('split')!=split for cid in selected)):
        raise ValueError('EXPERIMENT_SPLIT_MISMATCH')
    factors={'model','prompt','context','output_contract','scheduler','retrieval'}
    old,new=plan.get('baseline',{}),plan.get('candidate',{})
    if set(old)!=factors or set(new)!=factors:
        raise ValueError('EXPERIMENT_CONFIG_INCOMPLETE')
    changed=sorted(key for key in factors if old[key]!=new[key])
    if not changed or changed!=sorted(plan.get('changed_factors',[])):
        raise ValueError('DECLARED_FACTOR_DIFFERS_FROM_ACTUAL_CONFIG')
    design=plan.get('design')
    if design not in ('single_factor','system_comparison') or (design=='single_factor' and len(changed)!=1):
        raise ValueError('SINGLE_FACTOR_EXPERIMENT_CHANGED_MULTIPLE_FACTORS')
    guards=plan.get('protected_runtime',{})
    for path in ('src/soniox_live.py','src/ede/governor.py'):
        if guards.get(path)!=sha256(file_path(path).read_bytes()).hexdigest():
            raise ValueError('PROTECTED_RUNTIME_PLAN_MISMATCH')
    return dict(status='PLAN_VALID_NOT_EXECUTED',changed_factors=changed,split=split,
        attribution='Single declared factor' if design=='single_factor' else 'System comparison; no isolated-factor causal claim.',
        paid_execution_authorized=False,model_calls=0)


class NetworkFence:
    def __init__(self):self.attempts=[]
    def __enter__(self):
        self.stack=ExitStack()
        def blocked(*args,**kwargs):
            self.attempts.append('NETWORK_DISABLED_FOR_OFFLINE_REGRESSION')
            raise RuntimeError(self.attempts[-1])
        for target in ('socket.create_connection','socket.getaddrinfo','socket.socket.connect',
                       'socket.socket.connect_ex','src.ede.reasoner.urlopen'):
            self.stack.enter_context(patch(target,side_effect=blocked))
        return self
    def __exit__(self,*args):return self.stack.__exit__(*args)


class SavedResponse:
    supports_role_attribution=False
    def __init__(self,output):self.output=output;self.calls=0
    def reason(self,context):
        self.calls+=1
        return deepcopy(self.output)
    def request(self,context,**options):
        if options.get('task')!='COACHING':raise RuntimeError('UNEXPECTED_ARCHIVED_MODEL_TASK')
        return self.reason(context)


def archived_reasoner(output):
    transport=SavedResponse(output)
    # Never construct a credential-bearing provider, even when a key exists.
    with patch('src.ede.guided_reasoner.OpenAIReasoner',return_value=transport):
        reasoner=GuidedReasoner(allow_paid_api=False,enable_search=False,context_enabled=True,deep_nudges=False)
    reasoner.mode='ARCHIVED_PROVIDER_REPLAY_NOT_NEW_AI'
    return reasoner,transport


def review_record(spec,snapshot,output,decision):
    return dict(id=spec['id'],conversation_id=spec['conversation_id'],split='development',
        evidence_kind=spec['evidence_kind'],input_snapshot=snapshot,model_output=output,
        engine_result=decision,recorded_model=spec['recorded_model'],
        provenance={k:v for k,v in spec.items() if k.endswith('_path') or k.endswith('_sha256')})


def replay_feedback(spec):
    case=next(c for c in CASES if c['id']==spec['case_id'])
    old=seed(case);state=old.state;old.close()
    output=read(file_path(spec['output_path']));untouched=deepcopy(output)
    expected=read(file_path(spec['decision_path']))
    reasoner,transport=archived_reasoner(output)
    engine=Engine(state,reasoner,require_render_ack=True,preparation_enabled=False)
    try:
        snapshot=engine.state.snapshot(26000)
        saved=read(file_path(spec['snapshot_path']))
        candidate=engine.prepare_snapshot(snapshot)
        decision=engine.commit(candidate,expected['decided_at_ms'])
        request_number=int(Path(spec['output_path']).stem.split('-')[1])
        recorded=[r for r in read(file_path(str(Path(spec['decision_path']).parent/'result.json')))['rows']
                  if r['case']==spec['case_id'] and r['request_number']==request_number]
        if len(recorded)!=1:raise ValueError('AMBIGUOUS_ARCHIVED_FOLLOWUP_STATE')
        stored=state.learning_history[0]['reviews'] if state.learning_history else None
        fields=('decision','reason_codes','guidance','error','validation_error','metadata_issues')
        checks=dict(exact_original_snapshot=snapshot==saved,single_saved_response=transport.calls==1,
            raw_response_unchanged=output==untouched,
            decision_matches_recorded=all(decision.get(k)==expected.get(k) for k in fields),
            parsed_guidance_unchanged=candidate['reasoning']['guidance']==output.get('guidance'),
            stored_reviews_match_recorded=stored==recorded[0]['stored_reviews'],
            no_causal_benefit_invented=all(r['causal_effect']=='NOT_ESTABLISHED'
                for p in state.learning_history for r in p['reviews']))
        return dict(id=spec['id'],status='PASS' if all(checks.values()) else 'FAIL',checks=checks,
            effective_decision=decision['decision'],metadata_issues=decision.get('metadata_issues',[])),\
            review_record(spec,saved,output,expected)
    finally:engine.close()


def replay_followup(spec):
    snapshot=read(file_path(spec['snapshot_path']));original_snapshot_copy=deepcopy(snapshot)
    output=read(file_path(spec['output_path']));untouched=deepcopy(output)
    reasoner,transport=archived_reasoner(output)
    effective=reasoner.reason(snapshot)
    raw_review=(output.get('learning_update') or {}).get('review')
    review=(effective.get('learning_update') or {}).get('review')
    checks=dict(single_saved_response=transport.calls==1,raw_response_unchanged=output==untouched,
        snapshot_unchanged=snapshot==original_snapshot_copy,followup_review_preserved=review==raw_review,
        original_c1_preserved='c1' in (review or {}).get('child_response_turn_ids',[]))
    return dict(id=spec['id'],status='PASS' if all(checks.values()) else 'FAIL',checks=checks,
        scope='PARSER_ONLY_NOT_NEW_WORKER_REPLAY'),review_record(spec,snapshot,output,read(file_path(spec['decision_path'])))


def existing_guard_tests(modules):
    suite=unittest.TestLoader().loadTestsFromNames(modules)
    stream=io.StringIO()
    result=unittest.TextTestRunner(stream=stream,verbosity=1).run(suite)
    return dict(status='PASS' if result.wasSuccessful() else 'FAIL',tests_run=result.testsRun,
        failures=len(result.failures),errors=len(result.errors),skipped=len(result.skipped)),stream.getvalue()


def run(out,registry_path=REGISTRY):
    out=Path(out)
    if out.exists() and any(out.iterdir()):raise ValueError('EXISTING_BENCHMARK_OUTPUT_NO_OVERWRITE')
    out.mkdir(parents=True,exist_ok=True)
    registry=read(registry_path);protected=runtime_hashes()
    result=dict(schema_version='coaching.benchmark.report.v1',mode='OFFLINE_SAVED_REAL_RESPONSES',
        new_paid_calls=0,new_model_outputs=0,network_attempts=0,current_model_quality_measured=False,
        registry_sha256=sha256(Path(registry_path).read_bytes()).hexdigest())
    result['registry_canonical_sha256']=digest(registry)
    records=[]
    with NetworkFence() as fence:
        result['dataset']=validate_registry(registry)
        tests,log=existing_guard_tests(registry['regression_modules'])
        (out/'stability-tests.txt').write_text(log,encoding='utf-8')
        rows=[]
        for spec in registry['feedback_archive']+registry['followup_archive']:
            row,record=(replay_feedback(spec) if spec in registry['feedback_archive'] else replay_followup(spec))
            rows.append(row);records.append(record)
        audit_path=file_path(registry['metadata_audit']['path'])
        metadata=analyze(audit_path)
        save(out/'metadata-regression.json',metadata)
        original_audit=read(audit_path)
        for run_record in original_audit['runs']:
            for n,request in enumerate(run_record['requests'],1):
                matches=[d for d in run_record['decisions'] if d.get('used_candidate_state_version')==request['input']['state_version']
                         and d.get('reasoner_elapsed_ms') is not None]
                if len(matches)!=1:raise ValueError('AMBIGUOUS_ARCHIVED_DECISION')
                records.append(dict(id=f"conundrum-{run_record['case_id']}-{n}",
                    conversation_id='conundrum:'+run_record['case_id'],split='development',
                    evidence_kind='AUTHORED_ENGLISH_TEXT',input_snapshot=original_snapshot(run_record,request),
                    model_output=deepcopy(request['output']),engine_result=deepcopy(matches[0]),
                    recorded_model=original_audit['model'],provenance=dict(archive_path=str(audit_path.relative_to(ROOT)),
                        archive_sha256=registry['metadata_audit']['sha256'],case_id=run_record['case_id'],request=n)))
        metadata_ok=all(not row['effective_validation_error'] and row['guidance_unchanged']
                        and row['original_output_unchanged'] for row in metadata['rows'])
        result['stability']=dict(status='PASS' if tests['status']=='PASS' and metadata_ok and
            all(r['status']=='PASS' for r in rows) else 'FAIL',existing_tests=tests,archived_replays=rows,
            metadata_response_count=len(metadata['rows']),metadata_checks_passed=metadata_ok,
            archived_response_count=len(records),scope='Current parsing/commit/guards; no fresh model or new browser run.')
        package=build_package(records,out.name,result['registry_sha256'])
        result['coaching_quality']=quality_summary(package)
        save(out/'quality-package.json',package)
        save(out/'quality-summary.json',result['coaching_quality'])
        result['quality_artifacts']=write_package(package,out)
        result['network_attempts']=len(fence.attempts)
    result['protected_runtime_unchanged']=runtime_hashes()==protected
    if result['network_attempts'] or not result['protected_runtime_unchanged']:
        result['stability']['status']='FAIL'
    result['protected_hashes']=protected
    result['next_stage']=dict(status='AWAITING_HUMAN_QUALITY_REVIEW',
        automatic_paid_execution=False,validation_status='RESERVED_NOT_RUN',
        rule='A stability PASS is not a coaching-quality PASS. Use a declared single-factor experiment before a fresh model diagnostic.')
    save(out/'report.json',result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path)
    parser.add_argument('--registry',type=Path,default=REGISTRY)
    parser.add_argument('--quality-package',type=Path)
    parser.add_argument('--ratings',type=Path)
    parser.add_argument('--quality-output',type=Path)
    parser.add_argument('--experiment',type=Path,help='Validate a declared later comparison; never execute a model.')
    args=parser.parse_args()
    if args.experiment:
        print(json.dumps(validate_experiment(read(args.experiment),read(args.registry)),ensure_ascii=False))
    elif args.quality_package:
        if not args.ratings or not args.quality_output:parser.error('Quality scoring needs --ratings and --quality-output.')
        if args.quality_output.exists():parser.error('Quality outputs cannot be overwritten.')
        summary=quality_summary(read(args.quality_package),read(args.ratings))
        save(args.quality_output,summary)
        print(json.dumps(summary,ensure_ascii=False))
    else:
        if not args.out:parser.error('--out is required.')
        result=run(args.out,args.registry)
        print(json.dumps(dict(stability=result['stability']['status'],quality=result['coaching_quality']['status'],
            archived_responses=result['stability']['archived_response_count'],new_paid_calls=0),ensure_ascii=False))


if __name__=='__main__':main()
