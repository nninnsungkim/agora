"""Matched continuing-dialogue comparison through the actual parent browser.

Fictional text only. The fixed feed never waits for model completion. Maximum
24 provider attempts, 3 per run; the reviewer rubric is never sent to the model.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from .delivery import Capture, trial, analyze
from .moving import dump

CASES=Path(__file__).with_name('deep_nudge_cases.json')
BASELINE=Path('reports/deep-nudges-20261113/baseline-guided_coaching_prompt.txt')


class FixtureProvider:
    """Authored mechanics, not AI coaching performance."""
    def __init__(self,**kw):
        self.calls=0;self.telemetry=[];self.max_output_tokens=2000
        self.prompt=Path(kw['prompt_path']).read_text(encoding='utf-8')
        self.output_schema=kw['output_schema'];self.model='AUTHORED_FIXTURE'
    def request(self,value,*,task,**kw):
        from time import sleep
        self.calls+=1
        sleep(1 if task in ('NUDGE_REVIEW','RELEVANCE_CHECK') else 7.2)
        if task=='NUDGE_REVIEW':
            response=value['original_draft'].copy();response['state_version']=value['state_version']
            result=dict(state_version=value['state_version'],verdict='KEEP',alternative=None,
                interaction=dict(demonstrated=None,intended=None,unresolved=None),wait_basis=None,
                contribution=dict(already_available='Authored fixture context.',
                    addition='Authored test contribution, not a semantic judgment.',
                    message_excerpt=response['guidance']['message'],child_work_remaining='Fixture inquiry.'),
                evidence_turn_ids=[value['current_context']['latest_turn_id']],
                reason='Authored wiring check, not an educational judgment.',response=response)
            properties=kw['output_schema']['properties']
            if 'interaction' not in properties:
                return {k:v for k,v in result.items() if k not in ('interaction','contribution','wait_basis')}
            if 'guidance' in properties:
                from tests.test_deep_nudges import compact_selection
                return compact_selection(result)
            return result
        if task=='RELEVANCE_CHECK':
            return dict(state_version=value['state_version'],verdict='KEEP',
                evidence_turn_ids=[value['latest_turn_id']],reason='Authored wiring check.')
        result=empty_attentive_guidance(value);result['speaker_assignments']=[]
        if not value.get('guidance_history'):
            result['guidance']=dict(message='Authored test card; no model quality claim.',evidence_turn_ids=['t3'],confidence='HIGH')
            result['learning_update']=dict(plan=dict(opportunity='Fixture opportunity.',intended_child_action='Fixture action.',evidence_turn_ids=['t3']),review=None)
        return result


def run(out,*,paid=False,fixture=False):
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    protocol=json.loads(CASES.read_text(encoding='utf-8'));dump(out/'protocol.json',protocol)
    prompts=dict(baseline=BASELINE.read_text(encoding='utf-8'),
        deeper_nudge=Path('src/ede/guided_coaching_prompt.txt').read_text(encoding='utf-8'))
    for key,text in prompts.items():(out/(key+'-prompt.txt')).write_text(text,encoding='utf-8')
    if not (paid or fixture):return
    from playwright.sync_api import sync_playwright
    options=dict(allow_paid_api=True,max_calls=24,model='gpt-6.1-terra',reasoning_effort='low',
                 enable_search=False,context_enabled=True)
    if fixture:
        with patch('src.ede.guided_reasoner.OpenAIReasoner',FixtureProvider):reasoner=GuidedReasoner(**options)
    else:reasoner=GuidedReasoner(**options)
    capture=Capture(reasoner.provider);reasoner.provider=capture
    hashes={str(p):sha256(p.read_bytes()).hexdigest() for p in (Path('src/soniox_live.py'),Path('src/ede/governor.py'))}
    audit=dict(mode='AUTHORED_FIXTURE_NOT_MODEL_QUALITY' if fixture else 'REAL_FRESH_MODEL_BROWSER_DELIVERY',
        model='gpt-6.1-terra',reasoning_effort='low',paid_calls=0,requests=0,runs=[],max_paid_calls=24,
        source='FIXED_FICTIONAL_TEXT_NO_AUDIO',live_search=False,retries=0,human_review='PENDING',
        child_benefit='NOT_MEASURED',unchanged_hashes=hashes)
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            for i,case in enumerate(protocol['cases'][:1] if fixture else protocol['cases']):
                for condition in (['baseline','deeper_nudge'] if i%2==0 else ['deeper_nudge','baseline']):
                    reasoner.deep_nudges=condition=='deeper_nudge'
                    reasoner.candidate_lifetime_ms=30000 if reasoner.deep_nudges else 10000
                    capture.provider.prompt=prompts[condition]
                    folder=out/(case['id']+'-'+condition);folder.mkdir()
                    page=browser.new_page(viewport={'width':1440,'height':1050});errors=[]
                    page.on('pageerror',lambda e:errors.append(str(e)))
                    try:
                        row=trial({**case,'trial_window_ms':24000},condition,reasoner,capture,page,folder)
                        row.update(case_id=case['id'],browser_errors=errors,artifact_folder=folder.name)
                        analyze(row);row['within_review_window']=[m for m in row['delivery_metrics']
                            if m['full_opportunity_to_render_ack_ms']<=24000]
                        audit['runs'].append(row)
                    except Exception as error:
                        row=capture.run or {};row.update(case_id=case['id'],status='FAILED',harness_error=str(error))
                        audit['runs'].append(row);audit['status']='FAILED_NO_RETRY'
                        raise
                    finally:
                        audit['requests']=capture.calls;audit['paid_calls']=0 if fixture else capture.calls
                        dump(out/'audit.json',audit);page.close()
                    print(json.dumps(dict(case=case['id'],condition=condition,calls=len(row['requests']),
                        total=capture.calls,cards=len(row['delivery_metrics']))),flush=True)
        finally:browser.close()
    assert capture.calls<=24
    assert all(sha256(Path(p).read_bytes()).hexdigest()==h for p,h in hashes.items())
    audit['status']='COMPLETED';dump(out/'audit.json',audit)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',required=True,type=Path)
    mode=p.add_mutually_exclusive_group();mode.add_argument('--allow-paid-api',action='store_true');mode.add_argument('--fixture',action='store_true')
    a=p.parse_args();run(a.out,paid=a.allow_paid_api,fixture=a.fixture)
