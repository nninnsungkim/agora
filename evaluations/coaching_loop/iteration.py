"""Decide what to test next from an existing fixed-wording timing review, entirely offline."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re


ARMS = ('AVAILABLE', 'NEXT_FINAL')
VERDICTS = ('EARLY', 'ACCEPTABLE', 'LATE', 'UNNECESSARY', 'MISSED')


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def review_packet(path):
    html = path.read_text(encoding='utf-8')
    match = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    if not match:
        raise ValueError('Missing timing review data.')
    packet = json.loads(match.group(1))
    payload = {key: value for key, value in packet.items() if key != 'package_id'}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode('utf-8')
    if packet.get('package_id') != sha256(raw).hexdigest():
        raise ValueError('Timing review contents do not match the package hash.')
    return packet


def decide(packet, comparison, stability, review=None):
    sessions = {s['id']: s for s in packet['sessions']}
    items = {(i['case'], i['id']): i for i in packet['items']}
    keys = [(r['case'], r['id'], r['arm']) for r in comparison['rows']]
    expected = {(cid, iid, arm) for cid, iid in items for arm in ARMS}
    if (len(sessions) != len(packet['sessions']) or len(items) != len(packet['items']) or
            any(cid not in sessions for cid, _ in items) or len(keys) != len(expected) or
            set(keys) != expected or set(comparison['counts']) != sessions.keys()):
        raise ValueError('Incomplete or duplicate comparison or review items.')
    rows = dict(zip(keys, comparison['rows']))
    ratings, missing = {}, {}
    if review is not None:
        if (review.get('schema') != 'agora.parent-glance-review.v1' or
                review.get('package_id') != packet['package_id'] or
                not str(review.get('reviewer', '')).strip() or
                review.get('role') not in ('PARENT', 'EDUCATOR', 'OTHER')):
            raise ValueError('Use a named human timing export from this review package.')
        for entry in review['ratings']:
            key = (entry['case'], entry['id'])
            if key not in items or key in ratings:
                raise ValueError('Unknown or duplicate review ID.')
            labels = [arm['arm'] for arm in items[key]['arms']]
            if (entry['labels'] != labels or len(entry['timing']) != len(labels) or
                    any(v not in (*VERDICTS, None) for v in entry['timing'])):
                raise ValueError('Unknown timing rating or incorrect blind arm order.')
            ratings[key] = dict(zip(labels, entry['timing']))
        for cid, item in review['unprompted'].items():
            if cid not in sessions or item['turn'] not in (
                    'NONE', 'UNSURE', *(t['id'] for t in sessions[cid]['turns'])):
                raise ValueError('Missed help must reference a turn in its own conversation.')
            missing[cid] = item['turn']

    if stability.get('schema_version') != 'coaching.benchmark.report.v1':
        raise ValueError('Expected an offline benchmark report.')
    source_results = {}
    for cid, session in sessions.items():
        source_results[cid] = dict(
            authored_timing_control=session['authored'], candidates=0, offered_after_excerpt=0,
            unprompted_missing_turn=missing.get(cid),
            arm={arm: Counter() for arm in ARMS}, paired_rated=0, candidate_wins=0, candidate_losses=0)
    for (cid, iid), item in items.items():
        counts = source_results[cid]
        counts['candidates'] += 1
        in_dialogue = item['paint'] < sessions[cid]['end']
        counts['offered_after_excerpt'] += not in_dialogue
        pair = ratings.get((cid, iid), {})
        if {a['arm'] for a in item['arms']} != set(ARMS) or len(item['arms']) != len(ARMS):
            raise ValueError('Incomplete blind arm assignment.')
        for arm in item['arms']:
            name = arm['arm']
            row = rows[cid, iid, name]
            if ((row['offered_ms'], row['first_visible_ms'], row['status'], row['glance_ms']) !=
                    (item['paint'], arm['at'], arm['status'], arm['glance'])):
                raise ValueError('Display measurement differs from the bound review package.')
            if not in_dialogue:
                continue
            tally = counts['arm'][name]
            tally['offered_in_dialogue'] += 1
            tally['never_visible'] += arm['at'] is None
            tally['at_common_glance_' + arm['status'].lower()] += 1
            verdict = pair.get(name)
            if verdict == 'ACCEPTABLE' and arm['at'] is None:
                raise ValueError('Cannot rate a never-displayed point as well-timed.')
            if verdict:
                tally[verdict] += 1
        if in_dialogue and all(pair.get(name) for name in ARMS):
            baseline, candidate = (pair[name] == 'ACCEPTABLE' for name in ARMS)
            counts['paired_rated'] += 1
            counts['candidate_wins'] += candidate and not baseline
            counts['candidate_losses'] += baseline and not candidate
    real = [row for row in source_results.values() if not row['authored_timing_control']]
    total = sum(r['candidates'] - r['offered_after_excerpt'] for r in real)
    rated = sum(r['paired_rated'] for r in real)
    # The missing-help question is session-wide. A reported turn cannot be attributed
    # to one arm, and a blank screen alone does not establish a need for help.
    unassessed_silence = any(r['unprompted_missing_turn'] in (None, 'UNSURE') for r in real)
    wins = sum(r['candidate_wins'] for r in real)
    losses = sum(r['candidate_losses'] for r in real)
    zero_candidates = [cid for cid, r in source_results.items()
                       if not r['authored_timing_control'] and not r['candidates']]
    if stability['stability']['status'] != 'PASS':
        outcome = 'FIX_REGRESSION'
    elif not review or review['role'] != 'PARENT' or not total or rated != total or unassessed_silence:
        outcome = 'INSUFFICIENT_EVIDENCE'
    elif wins > losses:
        outcome = 'ELIGIBLE_FOR_INDEPENDENT_TIMING_TEST'
    else:
        outcome = 'KEEP_BASELINE_FOR_NEXT_ITERATION'
    return dict(
        decision=outcome, automatic_promotion=False, data_split='development',
        review_package_id=packet['package_id'], reviewer_role=review.get('role') if review else None,
        technical_regression=dict(status=stability['stability']['status'],
                                  tests=stability['stability']['existing_tests']['tests_run'],
                                  archived_responses=stability['stability']['archived_response_count']),
        independent_validation=stability['dataset']['validation_status'],
        timing=dict(in_dialogue_real_candidates=total, fully_rated_pairs=rated,
                    candidate_wins=wins if rated else None, candidate_losses=losses if rated else None),
        absent_help=dict(zero_candidate_sessions=zero_candidates,
                         sessions_with_missing_help_judgment=sum(
                             r['unprompted_missing_turn'] not in (None, 'UNSURE') for r in real),
                         zero_candidate_sessions_with_reported_missing_turn=[
                             cid for cid in zero_candidates if missing.get(cid) not in (None, 'NONE', 'UNSURE')]),
        sessions=source_results, educational_quality='NOT_MEASURED_BY_TIMING_COMPARISON',
        actual_parent_use=None, learning_effect=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--comparison-dir', required=True, type=Path)
    parser.add_argument('--stability', required=True, type=Path)
    parser.add_argument('--ratings', type=Path, help='Optional export from this exact parent-review.html')
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    comparison = args.comparison_dir / 'comparison.json'
    result = decide(review_packet(args.comparison_dir / 'parent-review.html'), read_json(comparison),
                    read_json(args.stability), read_json(args.ratings) if args.ratings else None)
    result['input_sha256'] = dict(comparison=sha256(comparison.read_bytes()).hexdigest(),
                                  stability=sha256(args.stability.read_bytes()).hexdigest())
    if args.ratings:
        result['input_sha256']['ratings'] = sha256(args.ratings.read_bytes()).hexdigest()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(result['decision'])


if __name__ == '__main__':
    main()
