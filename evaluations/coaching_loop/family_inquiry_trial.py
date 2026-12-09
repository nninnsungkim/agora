"""Matched development comparison using four frozen, previously submitted checkpoints."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from time import perf_counter, time
from unittest.mock import patch
from src.ede import guided_reasoner

from src.ede.guided_reasoner import GuidedReasoner
from .family_inquiry_candidate import anchor_provider
from .returning_glance_fresh import LOCAL as ARCHIVE, PUBLIC as PRIOR_RESULTS
from .returning_glance_fresh import ROOT, checkpoint, digest, load_cases, prefix
from .review_evidence import durable_dump


CASES = {
    ('tree', 't27'): '0ef59f6f9b08ee405b3f25851018344fec7435524e5f99ac6a76b26059510307',
    ('lunch', 't96'): 'e665f5f70143aaeee85324900b5b68511a6a99a8a0a0a52f4e17f504349af327',
    ('lunch', 't151'): 'e9d3666e0c38675abf6e5d840ee95e4ed3ab74d84c7238c3d6730197880b3f58',
    ('book', 'b3'): 'fc1f959a7ced141e71b6b7b2f73853531d8851476201ccb8e46fd956ab48f4ca',
}
PRIVATE = ROOT / '.local/family-inquiry-trial-20261126'
REPORT = ROOT / 'reports/coaching-iteration-20261126/model-comparison.json'
RUNTIME_ROOT = Path(guided_reasoner.__file__).resolve().parents[2]
PROGRESS_PRIVATE = ROOT / '.local/answer-consequence-20261126'
PROGRESS_REPORT = ROOT / 'reports/answer-consequence-20261126/model-comparison.json'


def read(path):
    return json.loads(Path(path).read_bytes())


def ordered_digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def baseline_schema(schema, anchored, field='family_inquiry_anchor'):
    normalized = deepcopy(schema)
    if anchored:
        keys = list(normalized['properties'])
        if keys.index('context_update') != keys.index(field) + 1:
            raise ValueError('The experimental field must immediately precede the inquiry summary.')
        del normalized['properties'][field]
        normalized['required'].remove(field)
    return normalized


def main(paid=False, replay_saved=False, variant='family-anchor'):
    if paid and replay_saved:
        raise ValueError('Choose one run mode.')
    # Verify all eight production requests, including the last case, before spending.
    # This also keeps CLI and import-based offline replay from mutating the real key.
    with patch.dict(os.environ, {'OPENAI_API_KEY':'offline-only'}):
        contracts = run(variant, paid=False, replay_saved=replay_saved)
    if paid:
        run(variant, paid=True, replay_saved=False, expected_contracts=contracts)
    return contracts


def run(variant, *, paid, replay_saved, expected_contracts=None):
    if variant == 'answer-consequence':
        from .answer_consequence_candidate import wrap_provider
        field = 'inquiry_progress'
        private, report = PROGRESS_PRIVATE, PROGRESS_REPORT
    elif variant == 'family-anchor':
        field, wrap_provider, private, report = 'family_inquiry_anchor', anchor_provider, PRIVATE, REPORT
    else:
        raise ValueError(f'Unknown experimental variant: {variant}')
    prior = read(PRIOR_RESULTS)
    protocol = read(ARCHIVE/'protocol.json')
    if protocol != prior['protocol'] or any(sha256((RUNTIME_ROOT/p).read_bytes()).hexdigest() != h
                                            for p,h in protocol['protected_sha256'].items()):
        raise ValueError('Archived protocol or protected production components changed.')
    if (protocol['requested_model'],protocol['effort'],protocol['search'],protocol['retries']) != (
            'gpt-6.1-terra','low',False,False):
        raise ValueError('The archived model conditions have changed.')
    saved = {}
    manifest = None
    if replay_saved:
        manifest = read(report.parent/'capture-manifest.json')
        if sha256(report.read_bytes()).hexdigest() != manifest['comparison_sha256']:
            raise ValueError('Published comparison changed.')
        saved = {(p['case'], p['cutoff']): p for p in read(report)['pairs']}
        if set(saved) != set(CASES):
            raise ValueError('Incomplete saved comparison.')
    ledger = {(r['case'], r['cutoff']): r for r in read(ARCHIVE/'ledger.json')}
    cases = {case['id']: (case, topic, dict((end, begin) for begin, end in limits))
             for case, topic, limits in load_cases()}
    attempts, comparisons = [], []
    contracts = {}
    raw_hashes = {}
    if paid:
        if expected_contracts is None or len(expected_contracts) != 2 * len(CASES):
            raise ValueError('A complete offline preflight is required before dispatch.')
        if report.exists() or (report.parent/'capture-manifest.json').exists():
            raise FileExistsError('This comparison was already recorded. Use --replay-saved.')
        private.mkdir(parents=True, exist_ok=False)
        report.parent.mkdir(parents=True, exist_ok=True)
        durable_dump(private/'preflight.json',expected_contracts)
    for (case_id, end), response_hash in CASES.items():
        case, topic, begins = cases[case_id]
        matched = prefix(case, begins[end], end)
        old = next(d for c in prior['cases'] if c['id'] == case_id
                   for d in c['decisions'] if d['cutoff_id'] == end)
        reservation = ledger[case_id, end]
        key = f'{case_id}-{end}'
        archive_path = ARCHIVE/(key+'-response.json')
        if sha256(archive_path.read_bytes()).hexdigest() != response_hash:
            raise ValueError('Archived response changed.')
        archived_response = read(archive_path)
        archived_input = read(ARCHIVE/(key+'-input.json'))
        pair = {'case': case_id, 'cutoff': end, 'cutoff_ms': old['cutoff_ms'],
                'source':case['source'], 'split':'DEVELOPMENT', 'input_sha256':reservation['input_sha256']}
        for anchored in (False, True):
            coach = GuidedReasoner(model='gpt-6.1-terra', reasoning_effort='low', enable_search=False,
                                   max_calls=1, allow_paid_api=True)
            engine, snap = checkpoint(coach, topic, matched, case_id)
            send = coach.provider.request
            captures = []

            def dispatch(packet, **options):
                schema = options['output_schema']
                stripped = baseline_schema(schema, anchored, field)
                if (options['task'] != 'COACHING' or options.get('photo') is not None or captures
                        or ordered_digest(packet) != ordered_digest(archived_input)
                        or digest(packet) != reservation['input_sha256']
                        or [t['turn_id'] for t in packet['session_evidence']] != reservation['submitted_ids']
                        or sha256(options['prompt'].encode()).hexdigest() != reservation['prompt_sha256']
                        or digest(stripped) != reservation['schema_sha256']
                        or coach.provider.model != protocol['requested_model']
                        or (options.get('reasoning_effort') or coach.provider.reasoning_effort) != protocol['effort']
                        or not coach.provider.compact_input or not coach.provider.short_references
                        or options['max_output_tokens'] != 2000):
                    raise ValueError('Checkpoint failed its matched-input contract.')
                arm = key + ('-candidate' if anchored else '-baseline')
                contracts[arm] = dict(schema_sha256=digest(schema), ordered_schema_sha256=ordered_digest(schema),
                    ordered_input_sha256=ordered_digest(packet), prompt_sha256=reservation['prompt_sha256'],
                    model=coach.provider.model, effort=coach.provider.reasoning_effort, stream=coach.provider.stream,
                    max_output_tokens=options['max_output_tokens'])
                if anchored:
                    baseline_contract = contracts[key+'-baseline']
                    stripped_contract = {**contracts[arm], 'schema_sha256':digest(stripped),
                                         'ordered_schema_sha256':ordered_digest(stripped)}
                    if stripped_contract != baseline_contract:
                        raise ValueError('Unexpected difference between request arms.')
                if expected_contracts is not None and contracts[arm] != expected_contracts[arm]:
                    raise ValueError('Request no longer matches the completed preflight.')
                if manifest and 'contracts' in manifest and contracts[arm] != manifest['contracts'][arm]:
                    raise ValueError('Replayed request differs from capture.')
                capture = {}
                captures.append(capture)
                if replay_saved and anchored:
                    response_file = private/(key+'-response.json')
                    if (sha256(response_file.read_bytes()).hexdigest() != manifest['response_sha256'][response_file.name]
                            or digest(options['output_schema']) != manifest['schema_sha256']):
                        raise ValueError('Recorded response or experimental schema changed.')
                    capture['output'] = read(response_file)
                    return deepcopy(capture['output'])
                if not (paid and anchored):
                    capture['output'] = deepcopy(archived_response)
                    if anchored:
                        capture['output'][field] = None
                    return deepcopy(capture['output'])
                if len(attempts) >= len(CASES):
                    raise RuntimeError('Authorized requests exhausted.')
                attempt = {'case': key, 'status': 'RESERVED', 'started_at':time()}
                attempts.append(attempt)
                durable_dump(private/'ledger.json',attempts)
                try:
                    sent = perf_counter()
                    capture['output'] = send(packet, **options)
                    capture['transport_ms'] = round(1000*(perf_counter()-sent))
                    response_file = private/(key+'-response.json')
                    durable_dump(response_file,capture['output'])
                    raw_hashes[response_file.name] = sha256(response_file.read_bytes()).hexdigest()
                    attempt['status'] = 'RESPONSE'
                    return deepcopy(capture['output'])
                except BaseException:
                    attempt['status'] = 'PROVIDER_OR_STORAGE_ERROR'
                    raise
                finally:
                    attempt['finished_at'] = time()
                    durable_dump(private/'ledger.json',attempts)

            coach.provider.request = dispatch
            if anchored:
                wrap_provider(coach.provider)
            started = perf_counter()
            draft = engine.prepare_snapshot(snap)
            elapsed_ms = round((perf_counter()-started)*1000) if anchored and paid else old['elapsed_ms']
            if anchored and replay_saved:
                elapsed_ms = saved[case_id,end]['candidate'].get('prepare_ms', saved[case_id,end]['candidate']['elapsed_ms'])
            decision = engine.commit(draft, old['cutoff_ms'] + elapsed_ms)
            end_to_commit_ms = round((perf_counter()-started)*1000)
            if len(captures)!=1 or 'output' not in captures[0]:
                raise RuntimeError(f'{key} did not complete: {draft.get("error")}')
            result = captures[0]['output']
            message = (result.get('guidance') or {}).get('message')
            if not anchored and (message != old['output_text'] or decision['decision'] != old['decision']):
                raise RuntimeError('Archived judgment failed to reproduce.')
            issued = [item['guidance']['message'] for item in engine.state.display_history]
            outcome = {
                'origin':'FRESH' if (paid or replay_saved) and anchored else 'ARCHIVED' if not anchored else 'OFFLINE_CONTRACT_ONLY',
                'draft':message, 'decision':decision['decision'], 'issued':issued,
                'reasons':decision.get('reason_codes',[]), 'evidence':(result.get('guidance') or {}).get('evidence_turn_ids',[]),
                'elapsed_ms':elapsed_ms if paid or replay_saved or not anchored else None,
                'open_question':((result.get('context_update') or {}).get('open_question') or {}).get('question'),
            }
            if variant == 'family-anchor':
                anchor = result.get(field) or {}
                quote = anchor.get('quote','')
                matched_quote = any(t['id']==anchor.get('turn_id') and quote and quote in t['text'] for t in matched)
                outcome.update(anchor_id=anchor.get('turn_id'), anchor_exact=matched_quote if anchor else None)
            elif anchored:
                timing = saved[case_id,end]['candidate'] if replay_saved else {}
                outcome.update(model_progress_plan=result.get(field), prepare_ms=outcome['elapsed_ms'],
                    elapsed_ms=timing.get('elapsed_ms', end_to_commit_ms if paid else None),
                    transport_ms=timing.get('transport_ms', captures[0].get('transport_ms')))
            pair['candidate' if anchored else 'baseline'] = outcome
        comparisons.append(pair)
        if replay_saved and pair != saved[case_id,end]:
            raise ValueError(f'Current engine no longer reproduces {key}.')
        if paid:
            durable_dump(report, dict(variant=variant, split='DEVELOPMENT', parent_ratings=None,
                observed_child_response=None, actual_display_ms=None,
                time_basis='Baseline archived checkpoint through commit. Candidate elapsed through commit, '
                           'including local audit writes; transport covers the provider request. No browser timing.'
                           if variant == 'answer-consequence' else
                           'Baseline archived checkpoint to issue; candidate prepare wall time. No browser timing.',
                requests_reserved=len(attempts), pairs=comparisons))
        label = 'fresh model' if paid else 'saved model replay' if replay_saved else 'offline contract only'
        print(key, label, pair['candidate']['decision'], flush=True)
    if paid:
        durable_dump(report.parent/'capture-manifest.json',dict(
            schema_sha256=contracts[key+'-candidate']['schema_sha256'],
            baseline_schema_sha256=contracts[key+'-baseline']['schema_sha256'],contracts=contracts,
            comparison_sha256=sha256(report.read_bytes()).hexdigest(), response_sha256=raw_hashes))
    return contracts


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--allow-paid-api', action='store_true')
    mode.add_argument('--replay-saved', action='store_true', help='Replay and verify both recorded model responses offline.')
    parser.add_argument('--variant', choices=('family-anchor','answer-consequence'), default='family-anchor')
    args=parser.parse_args()
    main(args.allow_paid_api, args.replay_saved, args.variant)
