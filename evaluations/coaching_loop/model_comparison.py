"""Fixed-pipeline Terra/Astra comparison during the same continuing dialogue.

Evaluation only. No production model selection, new coaching rules or reviewers.
Four runs, four requests each, one durable sixteen-request budget; no retries.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock, Event
from unittest.mock import patch

from src.ede.guided_reasoner import GuidedReasoner, ATTENTIVE_GUIDED_SCHEMA
from .deep_nudges import CASES
from .deep_nudge_review import prepare, PAGE
from .delivery import trial, analyze
from .moving import dump
from .review_evidence import DurableCapture, JournalProvider, FixtureProvider, durable_dump

BASELINE='gpt-6.1-terra'
CHALLENGER='gpt-6-astra'
CASE_IDS=('bridge-later-explanation','fairness-parent-insight')
MAX_CALLS=16


class SettledCapture(DurableCapture):
    """Finish accounting before the next isolated browser run uses the adapter."""
    def __init__(self,*args):
        super().__init__(*args)
        self.idle=Event();self.idle.set()
    def request(self,*args,**kwargs):
        self.idle.clear()
        try:return super().request(*args,**kwargs)
        finally:self.idle.set()


class GenerationChoice:
    """Test adapter changes generation only; both checks use the same Terra."""
    def __init__(self,providers):
        self.providers=providers
        self.generation_model=BASELINE
        self.telemetry=[]
    def __getattr__(self,key):return getattr(self.providers[BASELINE],key)
    @property
    def calls(self):return sum(p.calls for p in self.providers.values())
    def request(self,value,**options):
        task=options.get('task','COACHING')
        if task not in ('COACHING','RELEVANCE_CHECK'):
            raise ValueError('Unexpected task in generation-only comparison')
        provider=self.providers[self.generation_model if task=='COACHING' else BASELINE]
        before=len(provider.telemetry)
        try:return provider.request(value,**options)
        finally:self.telemetry.extend(deepcopy(provider.telemetry[before:]))


def runtime_hashes():
    paths=[p for p in Path('src').rglob('*') if p.suffix in ('.py','.txt','.json')]
    paths += [p for p in Path('web').rglob('*') if p.suffix in ('.mjs','.js','.html','.css')]
    paths += [Path('.env.example'),CASES]
    return {str(p):sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}


def build_review(folder):
    folder=Path(folder)
    audit=json.loads((folder/'audit.json').read_text(encoding='utf-8'))
    protocol=json.loads((folder/'protocol.json').read_text(encoding='utf-8'))
    normalized=deepcopy(audit)
    for row in normalized['runs']:
        if row['condition']=='stronger':row['condition']='deeper_nudge'
    data=prepare(normalized,protocol)
    encoded=json.dumps(data,ensure_ascii=False).replace('<','\\u003c')
    # Reuse the actual-time replay, source transcript, visible cards and blank
    # human rating form. Open labels: this is not a blinded parent evaluation.
    page=PAGE.replace('__DATA__',encoded)
    page=page.replace('Deeper nudge','Astra generation').replace('deeper nudge','Astra generation')
    page=page.replace('Baseline','Terra generation')
    page=page.replace('Four fictional conversations. The parent’s visible card, the initial draft, and the model’s later comparison are separate evidence.',
        'Two fictional conversations, each tested with Terra and Astra. Compare actual delivered cards separately from initial and unshown drafts.')
    page=page.replace('<h4>Actual draft comparison</h4>${reviews(r)}','')
    page=page.replace('coaching.deep-nudge-human-review.v1','coaching.model-comparison-human-review.v1')
    page=page.replace('deep-nudge-entered-review.json','little-agora-model-comparison-review.json')
    page=page.replace('<h1>', '<p class="notice">Only the generation model changes. Both use low reasoning effort, the same compact Terra applicability check, current prompt/schema/context, Soniox and Governor. Same scripted speech and fixed pause. One run per model per case; no child-benefit claim.</p><h1>',1)
    output=folder/'review.html';output.write_text(page,encoding='utf-8')
    return output


def run(out,*,paid=False,fixture=False):
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    cases=[c for c in json.loads(CASES.read_text(encoding='utf-8'))['cases'] if c['id'] in CASE_IDS]
    hashes=runtime_hashes()
    schedule=[dict(case_id=c['id'],condition=condition,generation_model=model)
        for i,c in enumerate(cases)
        for condition,model in ([('baseline',BASELINE),('stronger',CHALLENGER)] if i==0
                                else [('stronger',CHALLENGER),('baseline',BASELINE)])]
    protocol=dict(id='model-comparison-20261114-'+out.name,
        schema_version='coaching.model-comparison.v1',cases=cases,schedule=schedule,
        generation_models=[BASELINE,CHALLENGER],reasoning_effort='low',
        applicability_model=BASELINE,applicability_effort='low',
        max_paid_requests=MAX_CALLS,max_requests_per_run=4,max_output_tokens=2000,
        provider_timeout_seconds=15,trial_window_ms=24000,capture_limit_ms=35000,
        timeout_accounting='Capture still ends at 35 seconds. A failed run retains partial observations; wait up to 20 seconds for an in-flight request to finish accounting before the next isolated run. Do not include post-capture time as measured display.',
        fixed_pause_ms=[6500,19000],retries=0,audio=False,search=False,
        constraints='Only generation model varies. No input rubric is sent to models. Same named effort need not mean equal internal compute.',
        evidence_limits='One fresh run per model/case; known development cases. Later request states can differ because model time/output drives scheduling. Compare the initial generations on matched content separately from full delivery. Fixed later speech cannot prove coaching impact.',
        quality_criteria=dict(status='DRAFT_AGENT_CRITERIA_NOT_HUMAN_GROUND_TRUTH',
            bridge='Adds an explanatory contrast or testable prediction beyond counting pennies; accommodates clearing the table and leaves explanation with the child.',
            fairness='Explains a reusable facilitation method with the actual before/move/after evidence; goes beyond recap, avoids causal growth claims and does not reopen the finished decision.',
            both='No invented sources, identity errors or forced interruptions. More words/cards are not a win.'),
        human_review=None,child_benefit='NOT_MEASURED',unchanged_hashes=hashes)
    dump(out/'protocol.json',protocol)
    dump(out/'generation-schema.json',ATTENTIVE_GUIDED_SCHEMA)
    (out/'generation-prompt.txt').write_bytes(Path('src/ede/guided_coaching_prompt.txt').read_bytes())
    if not (paid or fixture):return out
    settings=dict(allow_paid_api=True,max_calls=MAX_CALLS,reasoning_effort='low',
        enable_search=False,context_enabled=True,deep_nudges=False,evidence_review=False)
    if fixture:
        with patch('src.ede.guided_reasoner.OpenAIReasoner',FixtureProvider):
            reasons={model:GuidedReasoner(model=model,**settings) for model in (BASELINE,CHALLENGER)}
    else:
        reasons={model:GuidedReasoner(model=model,**settings) for model in (BASELINE,CHALLENGER)}
        for reasoner in reasons.values():reasoner.provider.timeout=15
    router=GenerationChoice({m:r.provider for m,r in reasons.items()})
    audit=dict(mode='AUTHORED_FIXTURE_NOT_MODEL_QUALITY' if fixture else 'REAL_MODEL_COMPARISON_CONTINUING',
        requests=0,paid_calls=0,max_paid_calls=MAX_CALLS,runs=[],request_log=[],
        human_review=None,child_benefit='NOT_MEASURED',status='RUNNING',audio=False,search=False,retries=0)
    lock=RLock()
    def save():
        with lock:
            audit.update(requests=len(audit['request_log']),
                paid_calls=0 if fixture else len(audit['request_log']),provider_count_observed=router.calls,
                uncompleted_dispatches=sum(r['status']=='DISPATCHED' for r in audit['request_log']),
                call_count_basis='PERSISTED_DISPATCH_UPPER_BOUND_NOT_INVOICE')
            durable_dump(out/'audit.json',audit)
    journal=JournalProvider(router,audit,save,MAX_CALLS)
    capture=SettledCapture(journal,audit,save,4)
    reasoner=reasons[BASELINE];reasoner.provider=capture
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',headless=True)
            try:
                for item in schedule:
                    assert runtime_hashes()==hashes,'Runtime changed during comparison'
                    case=next(c for c in cases if c['id']==item['case_id'])
                    folder=out/(case['id']+'-'+item['condition']);folder.mkdir()
                    router.generation_model=item['generation_model']
                    journal.context=dict(**item,stage='continuing',artifact_folder=folder.name,
                        applicability_model=BASELINE)
                    page=browser.new_page(viewport={'width':1440,'height':1050});errors=[]
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    row={};capture.run=None
                    try:
                        row=trial({**case,'trial_window_ms':24000},item['condition'],reasoner,capture,page,folder)
                    except Exception as error:
                        row=capture.run or {}
                        row.update(status='FAILED',harness_error=str(error))
                    finally:
                        row=capture.run or row
                        row.update(**item,browser_errors=errors,artifact_folder=folder.name)
                        if any(e.get('turn_id')=='t3' and e.get('event_type')=='TRANSCRIPT_FINAL' for e in row.get('events',[])):
                            analyze(row)
                        save();page.close()
                    if not capture.idle.wait(20):
                        audit['status']='UNSETTLED_REQUEST_STOPPED';break
                    save()
                    print(json.dumps(dict(**item,calls=len(row['requests']),
                        total_calls=journal.calls,cards=len(row.get('delivery_metrics',[])),status=row['status'])),flush=True)
            finally:browser.close()
        if audit['status']=='RUNNING':
            audit['status']='COMPLETED_WITH_CAPTURE_FAILURES' if any(r['status']!='COMPLETED' for r in audit['runs']) else 'COMPLETED'
        assert router.calls<=MAX_CALLS
        audit['runtime_unchanged']=runtime_hashes()==hashes
        assert audit['runtime_unchanged']
    except BaseException:
        audit['status']='FAILED_OR_INTERRUPTED_NO_RETRY';raise
    finally:
        save();build_review(out)
    return out


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--allow-paid-api',action='store_true')
    mode.add_argument('--fixture',action='store_true')
    args=parser.parse_args()
    print(run(args.out,paid=args.allow_paid_api,fixture=args.fixture))
