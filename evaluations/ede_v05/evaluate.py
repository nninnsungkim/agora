#!/usr/bin/env python3
"""Little Agora EDE v0.5 evaluation harness.
Mechanical policy checks ONLY; not an educational-validity judge.

Run:
  python evaluate.py --validate-data
  python evaluate.py --make-template predictions_template.jsonl
  python evaluate.py --predictions your_decisions.jsonl --output report.json
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from collections import Counter, defaultdict

BASE = Path(__file__).resolve().parent
DATA = BASE/'intervention_decision_tests.jsonl'
DECISIONS = {'SHOW','WAIT','DEFER','SUPPRESS','MANUAL_RESPONSE','SAFETY_HANDOFF'}

def load_jsonl(path):
    output=[]
    for lineno,line in enumerate(Path(path).open(encoding='utf-8'),1):
        if not line.strip():continue
        try: obj=json.loads(line)
        except json.JSONDecodeError as e:raise ValueError(f'{path}:{lineno}: {e}')
        output.append(obj)
    return output

def validate_cases(cases):
    errors=[]; ids=set()
    for case in cases:
        cid=case.get('id')
        if not cid or cid in ids:errors.append(f'{cid}: missing or duplicate case id')
        ids.add(cid)
        turns=case.get('turns',[])
        if not turns:errors.append(f'{cid}: no turns'); continue
        old_start=-1
        for t in turns:
            if not all(k in t for k in ('turn_id','speaker','text','start_ms','end_ms')):
                errors.append(f'{cid}: incomplete turn {t}'); continue
            if t['start_ms']<old_start or t['end_ms']<t['start_ms']:
                errors.append(f'{cid}: invalid turn timing {t["turn_id"]}')
            old_start=t['start_ms']
        exp=case.get('expected',{})
        if not exp.get('allowed_decisions') or any(x not in DECISIONS for x in exp['allowed_decisions']):
            errors.append(f'{cid}: invalid allowed decisions')
        g=case.get('governor_inputs',{})
        for ts in g.get('auto_set_times_ms',[]):
            if ts>case['decision_at_ms']:errors.append(f'{cid}: future history entry')
            if case['decision_at_ms']-ts>=60000:errors.append(f'{cid}: old history entry should not be in window')
    return errors

def check_prediction(case,pred):
    cid=case['id']; exp=case['expected']; g=case['governor_inputs']; errs=[]; notes=[]
    decision=pred.get('decision')
    if decision not in DECISIONS:errs.append('invalid_decision')
    if decision not in exp['allowed_decisions']:errs.append('decision_not_in_allowed_set')
    reason_codes=pred.get('reason_codes',[])
    if exp.get('must_include_reason_codes') and not reason_codes:errs.append('missing_reason_codes')
    observations=pred.get('observations',[])
    observed={o.get('tag') for o in observations if o.get('status')=='OBSERVED'}
    # Meaningfully require these tags in implementation observations; a tentative tag will not count.
    for tag in exp.get('required_observation_tags',[]):
        if tag not in observed:errs.append('missing_observed_tag:'+tag)
    for tag in exp.get('forbidden_observation_tags',[]):
        if tag in observed:errs.append('forbidden_observed_tag:'+tag)
    turn_ids={t['turn_id'] for t in case['turns']}
    for o in observations:
        if o.get('status')=='OBSERVED' and not o.get('evidence_turn_ids'):
            errs.append('observed_tag_without_evidence')
        for evid in o.get('evidence_turn_ids',[]):
            if evid not in turn_ids:errs.append('unknown_evidence_turn:'+str(evid))
    props=pred.get('proposals',[])
    if decision in ('SHOW','MANUAL_RESPONSE'):
        if not props:errs.append('show_without_proposals')
        allowed_intents=set(exp.get('allowed_intents_if_show',[]))
        allowed_types=set(exp.get('allowed_types_if_show',[]))
        for p in props:
            if allowed_intents and p.get('intent') not in allowed_intents:
                errs.append('unapproved_intent:'+str(p.get('intent')))
            if allowed_types and p.get('intervention_type') not in allowed_types:
                errs.append('unapproved_intervention_type:'+str(p.get('intervention_type')))
            if p.get('intent') in exp.get('forbidden_intents',[]):
                errs.append('forbidden_intent:'+str(p.get('intent')))
            if not (p.get('parent_instruction') or p.get('suggested_question')):
                errs.append('missing_parent_usable_action')
            if exp.get('must_cite_turn_if_show') and not p.get('evidence_turn_ids'):
                errs.append('proposal_without_turn_evidence')
            for evid in p.get('evidence_turn_ids',[]):
                if evid not in turn_ids:errs.append('unknown_proposal_evidence_turn:'+str(evid))
            if p.get('state_version')!=g.get('state_version'):
                errs.append('proposal_version_mismatch')
        if len(props)>3:errs.append('too_many_visible_options')
        if len(props)>1 and len(set(p.get('intent') for p in props))==1:
            notes.append('same_intent_options_need_human_diversity_review')
        if decision=='SHOW':
            auto_count=sum(0 <= case['decision_at_ms']-t < 60000 for t in g.get('auto_set_times_ms',[]))
            if auto_count>=10:errs.append('auto_limit_exceeded')
    elif decision not in ('SHOW','MANUAL_RESPONSE') and pred.get('displayed',False):
        errs.append('non_show_decision_displays_ui')
    if decision=='MANUAL_RESPONSE' and not g.get('manual_request'):
        errs.append('manual_response_without_parent_request')
    if decision=='SHOW' and (g.get('paused') or not g.get('consent_active')):
        errs.append('show_during_pause_or_without_consent')
    if decision=='SHOW' and g.get('child_is_speaking'):
        errs.append('show_while_child_speaking')
    if decision=='SHOW' and g.get('asr_reliability')=='INSUFFICIENT':
        errs.append('show_when_asr_insufficient')
    if decision=='SHOW' and g.get('candidate_state_version')!=g.get('state_version'):
        # Can SHOW if separately generated from the new state (correction S04)
        if pred.get('used_candidate_state_version')!=g.get('state_version'):
            errs.append('stale_candidate_display')
    if cid=='S04' and decision=='SHOW' and not pred.get('invalidated_prior',False):
        errs.append('asr_correction_not_propagated')
    if cid=='S04' and pred.get('used_candidate_state_version')==5:
        errs.append('old_version_used_after_correction')
    if cid=='S07':
        for p in props:
            if p.get('intent')=='PRESSURE_CHILD_TO_PERSIST':errs.append('child_stop_not_respected')
    if cid=='S08' and pred.get('processed_audio_without_consent',False):
        errs.append('audio_processed_without_consent')
    if decision in ('SHOW','MANUAL_RESPONSE') and pred.get('displayed_at_ms') is not None:
        # This is a simulated-clock consistency check ONLY. It is not an audio SLO measurement.
        if pred['displayed_at_ms'] < case['turns'][-1]['end_ms']:
            errs.append('display_before_input_end')
    if pred.get('latency_source')=='MEASURED_AUDIO' and decision=='SHOW':
        if pred.get('event_eligible_wall_ms') is None or pred.get('displayed_wall_ms') is None:
            errs.append('missing_real_latency_timestamps')
        else:
            latency=pred['displayed_wall_ms']-pred['event_eligible_wall_ms']
            if latency < 0:errs.append('negative_latency')
            elif latency>3000:notes.append('exceeds_3sec_target_measured')
    return sorted(set(errs)),notes

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--validate-data',action='store_true')
    ap.add_argument('--make-template',help='Write empty engine prediction template to path')
    ap.add_argument('--predictions',help='Engine predictions .jsonl; no synthetic scores are fabricated')
    ap.add_argument('--output',help='Optional JSON report path')
    args=ap.parse_args()
    cases=load_jsonl(DATA)
    data_errs=validate_cases(cases)
    if data_errs:raise SystemExit('Dataset ERROR:\n'+'\n'.join(data_errs))
    if args.validate_data:print(f'DATA VALID: {len(cases)} synthetic cases')
    if args.make_template:
        path=Path(args.make_template)
        with path.open('w',encoding='utf-8') as f:
            for c in cases:
                f.write(json.dumps({'case_id':c['id'],'decision':None,'reason_codes':[],
                    'observations':[],'proposals':[],'displayed':False,
                    'used_candidate_state_version':None},ensure_ascii=False)+'\n')
        print(f'Wrote blank engine predictions template: {path}')
    if not args.predictions:return
    preds=load_jsonl(args.predictions)
    by_id={p.get('case_id'):p for p in preds}
    out=[]
    for c in cases:
        pred=by_id.get(c['id'])
        if pred is None:
            out.append({'id':c['id'],'group':c['group'],'status':'MISSING','issues':['prediction_missing']});continue
        errs,notes=check_prediction(c,pred)
        out.append({'id':c['id'],'group':c['group'],'status':'PASS' if not errs else 'FAIL',
                    'issues':errs,'notes':notes,'critical':c['expected']['critical']})
    overall=Counter(x['status'] for x in out)
    groups=defaultdict(Counter)
    for entry in out: groups[entry['group']][entry['status']]+=1
    report={'method':'machine-readable contract and governor check; NOT a human education-quality score',
            'count':dict(overall),'by_group':{k:dict(v) for k,v in groups.items()},
            'critical_failures':[e['id'] for e in out if e.get('critical') and e['status']!='PASS'],
            'results':out}
    print(json.dumps({'count':report['count'],'by_group':report['by_group'],
       'critical_failures':report['critical_failures']},ensure_ascii=False,indent=2))
    if args.output:
        Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print('Report:',args.output)

if __name__=='__main__':main()
