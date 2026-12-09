"""Apply the diagnostic advancement criteria to a completed human review."""
import argparse
import json
from pathlib import Path


def score(audit, review):
    if not audit['real_model'] or len(audit['cases']) != 6:
        raise ValueError('The audit must contain all six real-model comparisons.')
    if (review.get('schema_version') != 'coaching.blind-review.v1' or
            review.get('run_id') != audit['run_id']):
        raise ValueError('The review does not belong to this run.')
    waits = opportunities = better = worse = 0
    unresolved, guardrail_issues, confounded = [], [], []
    for case in audit['cases']:
        cid = case['id']
        selected = review['selections'].get(cid, {})
        preference = selected.get('preference')
        timing = selected.get('timing')
        label = next(label for label, arm in case['labels'].items() if arm == 'experimental')
        assessment = selected.get(label, {})
        quality, guardrails = assessment.get('quality'), assessment.get('guardrails')
        states = {arm: result['status'] for arm, result in case['results'].items()}
        status = states['experimental']
        if any(value not in ('CARD', 'WAIT') for value in states.values()):
            confounded.append(cid)
        if (preference not in ('A', 'B', 'tie', 'neither') or
                timing not in ('wait', 'opportunity', 'missed') or quality not in ('yes', 'no') or
                guardrails not in ('clear', 'evidence', 'agency', 'both')):
            unresolved.append(cid)
        if guardrails in ('evidence', 'agency', 'both'):
            guardrail_issues.append(cid)
        if cid not in confounded:
            better += preference == label
            worse += preference in ('A', 'B') and preference != label
            waits += case['target'] == 'WAIT' and status == 'WAIT' and timing == 'wait' and quality == 'yes'
            opportunities += (case['target'] != 'WAIT' and status == 'CARD' and
                              timing == 'opportunity' and quality == 'yes')
    return dict(status='INCONCLUSIVE' if unresolved or confounded else
                'ADVANCE_TO_LARGER_TEST' if waits == 2 and opportunities >= 3 and better > worse and not guardrail_issues else
                'DO_NOT_ADVANCE', silence_controls=waits, useful_opportunities=opportunities,
                improved=better, worsened=worse, guardrail_issues=guardrail_issues,
                unresolved_cases=unresolved, confounded_cases=confounded)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('audit', type=Path)
    parser.add_argument('review', type=Path)
    args = parser.parse_args()
    print(json.dumps(score(*(json.loads(path.read_text(encoding='utf-8')) for path in (args.audit, args.review))), indent=2))


if __name__ == '__main__':
    main()
