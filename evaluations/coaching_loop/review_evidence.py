"""Isolate reviewer judgment, then exercise fresh continuing-dialogue delivery.

Eight matched reviews of exact archived inputs plus at most twelve fresh calls.
No automatic retry. --fixture uses authored output and never contacts a provider.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
from threading import RLock
from time import perf_counter, sleep
from unittest.mock import patch

from src.ede import nudge
from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from .deep_nudges import CASES
from .delivery import Capture, trial, analyze
from .moving import dump

ARCHIVE = Path('reports/deep-nudges-20261113/real/audit.json')
FROZEN = Path('reports/review-evidence-20261113')
MAX_CALLS = 20


def durable_dump(path, value):
    """Write before dispatch, flush to disk, then atomically replace the audit."""
    path=Path(path);temporary=path.with_suffix(path.suffix+'.tmp')
    with temporary.open('w',encoding='utf-8') as handle:
        json.dump(value,handle,ensure_ascii=False,indent=2)
        handle.flush();os.fsync(handle.fileno())
    # Windows/OneDrive can briefly hold the destination during atomic replace.
    # Retry the local rename only, never the provider request. Persistent failure
    # still aborts before dispatch (or remains visible after a completed call).
    for attempt in range(6):
        try:
            temporary.replace(path)
            break
        except PermissionError:
            if attempt==5:raise
            sleep(.05 * (2**attempt))


class JournalProvider:
    """A persisted dispatch is a conservative attempt, even if interrupted."""
    def __init__(self,provider,audit,save,max_calls):
        self.provider=provider;self.audit=audit;self.save=save;self.max_calls=max_calls
        self.context={};self.lock=RLock()
    def __getattr__(self,name):return getattr(self.provider,name)
    @property
    def calls(self):return len(self.audit['request_log'])
    def request(self,value,**options):
        with self.lock:
            if self.calls>=self.max_calls:raise ProviderError('CALL_BUDGET_EXHAUSTED')
            record=dict(attempt_number=self.calls+1,**self.context,task=options.get('task'),
                input=deepcopy(value),output=None,error=None,status='DISPATCHED',
                dispatched_monotonic_ms=round(perf_counter()*1000,3),completed_monotonic_ms=None)
            self.audit['request_log'].append(record)
            self.save()  # Must succeed before the potentially paid network call.
        try:
            result=self.provider.request(value,**options)
            record['output']=deepcopy(result);record['status']='COMPLETED'
            return result
        except BaseException as error:
            record['error']=str(error) or type(error).__name__
            record['status']='INTERRUPTED' if isinstance(error,(KeyboardInterrupt,SystemExit)) else 'ERROR'
            raise
        finally:
            record['completed_monotonic_ms']=round(perf_counter()*1000,3)
            with self.lock:self.save()


class DurableCapture(Capture):
    def __init__(self,provider,audit,save,request_limit):
        self._run=None;self.audit=audit;self.save=save;self.request_limit=request_limit
        super().__init__(provider)
    @property
    def run(self):return self._run
    @run.setter
    def run(self,value):
        self._run=value
        if value is not None:
            value.update(case_id=self.provider.context['case_id'],artifact_folder=self.provider.context['artifact_folder'])
            self.audit['runs'].append(value)
            self.save()  # Retain an active run before its first request.
    def request(self,value,**options):
        if len(self.run['requests'])>=self.request_limit:
            self.run.setdefault('budget_blocks',[]).append(dict(at_ms=self.clock(),task=options.get('task')))
            self.save();raise ProviderError('CALL_BUDGET_EXHAUSTED')
        try:return super().request(value,**options)
        finally:self.save()


def old_contract():
    spec = importlib.util.spec_from_file_location('src.ede._archived_nudge', FROZEN/'baseline_nudge.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def matched_inputs(archive):
    """Use exact first review inputs, never the reviewer rubric or later turns."""
    result = []
    for row in archive['runs']:
        if row['condition'] != 'deeper_nudge':
            continue
        request = next(q for q in row['requests'] if q['task'] == 'NUDGE_REVIEW')
        value = deepcopy(request['input'])
        assert value['current_context']['latest_turn_id'] == 't5'
        result.append(dict(case_id=row['case_id'], input=value,
            source_request_index=row['requests'].index(request),
            input_sha256=sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()))
    return result


def validation_context(value):
    snapshot = deepcopy(value['current_context'])
    snapshot['latest_turn'] = next(t for t in snapshot['session_evidence']
                                  if t['turn_id'] == snapshot['latest_turn_id'])
    # These source packets contain no earlier learning reviews or visible cards.
    snapshot.setdefault('display_history', [])
    snapshot.setdefault('active_guidance', None)
    return snapshot, dict(_reasoning=deepcopy(value['original_draft']))


class FixtureProvider:
    """Explicitly authored transport/lifecycle evidence, never model quality."""
    def __init__(self, **options):
        self.calls = 0
        self.max_calls = options['max_calls']
        self.telemetry = []
        self.prompt = Path(options['prompt_path']).read_text(encoding='utf-8')
        self.output_schema = options['output_schema']
        self.max_output_tokens = 2000
        self.model = 'AUTHORED_FIXTURE'

    def request(self, value, *, task, output_schema, **options):
        from time import sleep
        if self.calls >= self.max_calls:
            raise ProviderError('CALL_BUDGET_EXHAUSTED')
        self.calls += 1
        # Fresh generation intentionally spans continuing word arrivals.
        sleep(7.2 if task == 'COACHING' else .2)
        if task == 'COACHING':
            output = empty_attentive_guidance(value)
            output['speaker_assignments'] = []
            if not value.get('guidance_history'):
                output['guidance'] = dict(message='Authored test card; no model quality claim.',
                    evidence_turn_ids=['t3'], confidence='HIGH')
                output['learning_update'] = dict(plan=dict(opportunity='Fixture opportunity.',
                    intended_child_action='Fixture action.', evidence_turn_ids=['t3']), review=None)
            return output
        if task == 'RELEVANCE_CHECK':
            return dict(state_version=value['state_version'],verdict='KEEP',
                evidence_turn_ids=[value['latest_turn_id']],reason='Authored applicability fixture, not model quality.')
        snapshot, record = validation_context(value)
        if 'interaction' in output_schema['properties']:
            # Root maintains this deliberately authored helper with the contract.
            from tests.test_deep_nudges import authored_review, compact_selection
            output=authored_review(snapshot, record)
            return compact_selection(output) if 'guidance' in output_schema['properties'] else output
        response = deepcopy(value['original_draft'])
        response['state_version'] = value['state_version']
        return dict(state_version=value['state_version'],verdict='KEEP',alternative=None,
            evidence_turn_ids=[snapshot['latest_turn_id']],
            reason='Authored fixture, not an educational judgment.',response=response)


def run(out, *, paid=False, fixture=False, focused_retest=False, fresh_only=False, simple_review=False,
        case_ids=None, requests_per_case=3, reasoning_effort='low'):
    if simple_review and not fresh_only:
        raise ValueError('Simple review uses --fresh-only; no archived-review comparison')
    if (case_ids or requests_per_case != 3 or reasoning_effort != 'low') and not (simple_review and fresh_only):
        raise ValueError('Custom generation comparisons require --fresh-only --simple-review')
    if not 1 <= requests_per_case <= 4:
        raise ValueError('Use one to four requests per case')
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    if case_ids:
        unknown = set(case_ids) - {c['id'] for c in cases['cases']}
        if unknown:raise ValueError('Unknown case IDs: '+', '.join(sorted(unknown)))
        cases['cases'] = [c for c in cases['cases'] if c['id'] in case_ids]
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    old = old_contract()
    source = json.loads(ARCHIVE.read_text(encoding='utf-8'))
    generation_prompt = Path('src/ede/guided_coaching_prompt.txt').read_text(encoding='utf-8')
    if not simple_review:
        # Historical review-only comparisons require their unchanged generator.
        assert generation_prompt == (FROZEN/'generation-prompt.txt').read_text(encoding='utf-8')
    matched = matched_inputs(source)
    if focused_retest and fresh_only:raise ValueError('Choose one evaluation phase')
    run_cap=2 if focused_retest else requests_per_case
    max_calls=len(cases['cases'])*run_cap if fresh_only else 9 if focused_retest else MAX_CALLS
    selected=[] if fresh_only else [item for item in matched if item['case_id']=='toy-town-ai-claim'] if focused_retest else matched
    hashes = {p:sha256(Path(p).read_bytes()).hexdigest() for p in (
        'src/soniox_live.py','src/ede/governor.py','src/ede/guided_coaching_prompt.txt',str(CASES))}
    protocol = dict(id='review-evidence-20261113'+('-compiled-selection' if fresh_only else '-focused-retest' if focused_retest else ''),schema_version='coaching.review-evidence-eval.v1',
        model='gpt-6.1-terra',reasoning_effort=reasoning_effort,max_total_paid_requests=max_calls,
        source_archive=str(ARCHIVE),source_archive_sha256=sha256(ARCHIVE.read_bytes()).hexdigest(),
        fixed_review=dict(cases=0 if fresh_only else 1 if focused_retest else 4,requests=0 if fresh_only else 1 if focused_retest else 8,
            planned_case_ids=[item['case_id'] for item in selected],
            conditions=['current'] if focused_retest else ['prior','current'],source='exact archived draft and t5 review input',
            interpretation='No generation or display latency measured; not continuing replay.',
            condition_order=[['current']] if focused_retest else [['prior','current'] if i%2==0 else ['current','prior'] for i in range(4)]),
        continuing=dict(cases=len(cases['cases']),max_requests=len(cases['cases'])*run_cap,max_requests_per_case=run_cap,condition='current',
            trial_window_ms=24000,fixed_pause_ms=[6500,19000],
            interpretation='Fresh generation and review with independent word feed and actual browser display.'),
        audio=False,search=False,retries=0,human_review=None,child_benefit='NOT_MEASURED',
        known_cases='Development diagnostics; these cases informed the change and are not held out.',
        unchanged_hashes=hashes,cases=cases['cases'],focused_retest=focused_retest,fresh_only=fresh_only,
        model_review_shape='COMPACT_SELECTION_WITH_SERVER_ASSEMBLY')
    if focused_retest:
        protocol['retest_limits']=dict(earlier_phase_audit='../real/audit.json',earlier_recorded_calls=14,
            earlier_possible_unrecorded_calls=3,earlier_conservative_ceiling=17,
            total_user_authorization=26,this_phase_cap=9,
            interpretation='Separate revised-review phase. One current-only fixed review; no new paired baseline. Two-call fresh cap can prevent recovery after a null generation or an overtaken review. Do not merge earlier revisions into matched results.')
    if fresh_only:
        protocol['fixed_review'].update(conditions=[],condition_order=[],
            interpretation='No fixed-input or archived-draft requests in this phase.')
        protocol['authorization_note']=f'Requires a separate explicit allowance of up to {max_calls} fresh fictional-text requests; no carryover from exhausted earlier allowances.'
    if simple_review:
        protocol.update(id=out.parent.name+'-'+out.name,simple_review=True,applicability_reasoning_effort='low',
            model_review_shape='CURRENT_GENERATION_DIRECT_OR_COMPACT_APPLICABILITY',
            comparison_limits='Earlier runs are historical, not paired fresh controls. Same known cases and timing; no causal quality/speed claim.')
    dump(out/'protocol.json',protocol)
    dump(out/'matched-inputs.json',matched)
    for name,text in [('generation-prompt',generation_prompt),
                      ('prior-review-prompt',generation_prompt+'\n\n'+old.PROMPT),
                      ('current-review-prompt',nudge.PROMPT)]:
        (out/(name+'.txt')).write_text(text,encoding='utf-8')
    dump(out/'prior-review-schema.json',old.SCHEMA)
    dump(out/'current-review-schema.json',getattr(nudge,'MODEL_SCHEMA',nudge.SCHEMA))
    dump(out/'assembled-review-schema.json',nudge.SCHEMA)
    from src.ede.guided_reasoner import ATTENTIVE_GUIDED_SCHEMA
    dump(out/'generation-schema.json',ATTENTIVE_GUIDED_SCHEMA)
    if simple_review:
        from src.ede import relevance
        (out/'current-review-prompt.txt').write_text(relevance.PROMPT,encoding='utf-8')
        dump(out/'current-review-schema.json',relevance.SCHEMA)
    if not (paid or fixture):
        return out
    options=dict(allow_paid_api=True,max_calls=max_calls,model='gpt-6.1-terra',reasoning_effort=reasoning_effort,
                 enable_search=False,context_enabled=True,deep_nudges=not simple_review,evidence_review=not simple_review)
    if fixture:
        with patch('src.ede.guided_reasoner.OpenAIReasoner',FixtureProvider):
            reasoner=GuidedReasoner(**options)
    else:
        reasoner=GuidedReasoner(**options)
    raw_provider=reasoner.provider
    audit=dict(mode='AUTHORED_FIXTURE_NOT_MODEL_QUALITY' if fixture else 'REAL_REVIEW_AND_FRESH_CONTINUING',
        model='gpt-6.1-terra',reasoning_effort=reasoning_effort,max_paid_calls=max_calls,paid_calls=0,
        requests=0,fixed_reviews=[],runs=[],request_log=[],audio=False,search=False,retries=0,
        human_review=None,child_benefit='NOT_MEASURED',status='RUNNING',unchanged_hashes=hashes)
    audit_lock=RLock()

    def save():
        with audit_lock:
            audit['requests']=len(audit['request_log'])
            audit['paid_calls']=0 if fixture else len(audit['request_log'])
            audit['call_count_basis']='PERSISTED_DISPATCH_UPPER_BOUND_NOT_INVOICE'
            audit['provider_count_observed']=raw_provider.calls
            audit['uncompleted_dispatches']=sum(r['status']=='DISPATCHED' for r in audit['request_log'])
            durable_dump(out/'audit.json',audit)
    provider=JournalProvider(raw_provider,audit,save,max_calls)

    try:
        for i,item in enumerate(selected):
            for condition in (['current'] if focused_retest else ['prior','current'] if i%2==0 else ['current','prior']):
                contract=old if condition=='prior' else nudge
                prompt=generation_prompt+'\n\n'+old.PROMPT if condition=='prior' else nudge.PROMPT
                value=deepcopy(item['input'])
                row=dict(case_id=item['case_id'],condition=condition,input_sha256=item['input_sha256'],
                    output=None,error=None,validation_error=None,elapsed_ms=None,telemetry=[])
                audit['fixed_reviews'].append(row)
                provider.context=dict(stage='fixed_review',case_id=item['case_id'],condition=condition)
                started=perf_counter();before=len(provider.telemetry)
                try:
                    row['output']=provider.request(value,prompt=prompt,output_schema=getattr(contract,'MODEL_SCHEMA',contract.SCHEMA),
                        max_output_tokens=1200,task='NUDGE_REVIEW')
                    snapshot,record=validation_context(value)
                    try:
                        canonical=(contract.assemble_review(row['output'],snapshot,record)
                            if hasattr(contract,'MODEL_SCHEMA') else row['output'])
                        row['assembled_output']=deepcopy(canonical)
                        contract.validate_review(canonical,snapshot,record)
                    except (ValueError,KeyError,TypeError,AttributeError) as error:
                        row['validation_error']=str(error)
                except ProviderError as error:
                    row['error']=str(error)
                finally:
                    row['elapsed_ms']=round((perf_counter()-started)*1000,3)
                    row['telemetry']=deepcopy(provider.telemetry[before:]);save()
                print(json.dumps(dict(stage='fixed_review',case=item['case_id'],condition=condition,
                    verdict=(row['output'] or {}).get('verdict'),error=row['error'],
                    validation_error=row['validation_error'],total_calls=provider.calls)),flush=True)

        from playwright.sync_api import sync_playwright
        capture=DurableCapture(provider,audit,save,run_cap);reasoner.provider=capture
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',headless=True)
            try:
                for case in cases['cases']:
                    folder=out/(case['id']+'-current');folder.mkdir()
                    provider.context=dict(stage='continuing',case_id=case['id'],condition='current',artifact_folder=folder.name)
                    page=browser.new_page(viewport={'width':1440,'height':1050});errors=[]
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    try:
                        row=trial({**case,'trial_window_ms':24000},'current',reasoner,capture,page,folder)
                        row.update(case_id=case['id'],browser_errors=errors,artifact_folder=folder.name)
                        analyze(row)
                        row['within_review_window']=[m for m in row['delivery_metrics']
                            if m['full_opportunity_to_render_ack_ms']<=24000]
                    except Exception as error:
                        row=capture.run or {}
                        row.update(case_id=case['id'],status='FAILED',harness_error=str(error),browser_errors=errors)
                        if any(e.get('turn_id')=='t3' and e.get('event_type')=='TRANSCRIPT_FINAL' for e in row.get('events',[])):
                            analyze(row)  # Partial observations remain a failed run.
                        raise
                    finally:
                        save();page.close()
                    print(json.dumps(dict(stage='continuing',case=case['id'],calls=len(row['requests']),
                        total_calls=provider.calls,cards=len(row['delivery_metrics']))),flush=True)
            finally:
                browser.close()
        assert provider.calls<=max_calls
        assert all(sha256(Path(path).read_bytes()).hexdigest()==value for path,value in hashes.items())
        audit['status']='COMPLETED'
    except BaseException as error:
        audit['status']='INTERRUPTED' if isinstance(error,(KeyboardInterrupt,SystemExit)) else 'FAILED_NO_RETRY'
        raise
    finally:
        save()
        from .review_evidence_page import build
        build(out/'audit.json')
    return out


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--allow-paid-api',action='store_true')
    mode.add_argument('--fixture',action='store_true')
    parser.add_argument('--focused-retest',action='store_true',help='One current toy-town fixed review plus four fresh runs with two requests each; cap nine.')
    parser.add_argument('--fresh-only',action='store_true',help='Four fresh continuing runs with three requests each; cap twelve, no archived-draft calls.')
    parser.add_argument('--simple-review',action='store_true',help='Use direct generation and compact applicability; requires --fresh-only.')
    parser.add_argument('--case',dest='case_ids',action='append',help='Select an existing case without changing its words or timing.')
    parser.add_argument('--requests-per-case',type=int,default=3,choices=range(1,5))
    parser.add_argument('--reasoning-effort',choices=['low','medium'],default='low')
    args=parser.parse_args()
    print(run(args.out,paid=args.allow_paid_api,fixture=args.fixture,focused_retest=args.focused_retest,
        fresh_only=args.fresh_only,simple_review=args.simple_review,case_ids=args.case_ids,
        requests_per_case=args.requests_per_case,reasoning_effort=args.reasoning_effort))
