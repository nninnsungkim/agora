"""Revalidate unchanged saved outputs. No model calls or claimed browser delivery."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from src.ede.contracts import isolate_optional_metadata, validate_reasoning


def original_snapshot(run, request):
    """Expand compact references using only recorded evidence, not new inference."""
    value = deepcopy(request['input'])
    value['latest_turn'] = next(t for t in value['session_evidence']
                               if t['turn_id'] == value['latest_turn_id'])
    for turn in value['session_evidence']:
        turn.update(value['turn_metadata'][turn['metadata_index']])
    value['display_history'] = deepcopy(value['guidance_history'])
    active = value.get('active_display_id')
    value['active_guidance'] = ({**next(d for d in value['guidance_history'] if d['display_id'] == active),
                                **(value.get('active_guidance') or {})} if active else None)
    for record in value['learning_history']:
        record['_seen_turn_ids'] = list(dict.fromkeys(event['turn_id'] for event in run['events']
            if event.get('turn_id') and event['state_version'] <= record['created_at_version']))
    return value


def analyze(path):
    source = Path(path).read_bytes()
    audit = json.loads(source.decode('utf-8'))
    rows = []
    for run in audit['runs']:
        for number, request in enumerate(run['requests'], 1):
            if request['task'] != 'COACHING' or request['error'] or request['output'].get('speaker_assignments'):
                raise ValueError('This audit requires completed coaching with already established roles.')
            snapshot = original_snapshot(run, request)
            original = {k:deepcopy(v) for k,v in request['output'].items() if k != 'speaker_assignments'}
            before = None
            try:
                validate_reasoning(original, snapshot)
            except (ValueError, KeyError, TypeError) as error:
                before = str(error)
            effective, issues, after = None, [], None
            try:
                effective, issues = isolate_optional_metadata(original, snapshot)
            except (ValueError, KeyError, TypeError) as error:
                after = str(error)
            rows.append(dict(case_id=run['case_id'], request=number,
                original_validation_error=before, effective_validation_error=after,
                metadata_issues=issues,
                guidance_unchanged=effective is not None and effective['guidance'] == original['guidance'],
                original_output_unchanged=original == {k:v for k,v in request['output'].items() if k != 'speaker_assignments'},
                original_reasoning=original, effective_reasoning=effective))
    return dict(mode='OFFLINE_SAVED_OUTPUT_VALIDATION_NOT_NEW_GENERATION_OR_DELIVERY',
                source=str(path), source_sha256=sha256(source).hexdigest(), paid_calls=0, rows=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    result = analyze(args.audit)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(requests=len(result['rows']),
        original_failures=sum(bool(r['original_validation_error']) for r in result['rows']),
        remaining_failures=sum(bool(r['effective_validation_error']) for r in result['rows']),
        unchanged_messages=all(r['guidance_unchanged'] for r in result['rows']), paid_calls=0)))
