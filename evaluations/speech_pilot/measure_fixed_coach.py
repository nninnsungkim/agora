"""Offline measurements from the fixed-input trial; does not judge usefulness."""
from collections import Counter
from pathlib import Path
from statistics import median
import argparse
import json
import math


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def summarize(folder):
    folder = Path(folder)
    export = read(folder / 'export.json')
    audit = read(folder / 'audit.json')
    requests = audit['requests']
    anchor = export['replay_anchor_ms']
    offset = export['alignment']['offset_ms']
    rate = export['clock_rate']
    frames = list(export['frame_observations'])
    cards = []
    for display in export['coaching']['displays']:
        text = display['guidance']['message']
        frame = next((f for f in frames if f['text'] == text and f.get('frame_ms') is not None), None)
        if frame is None:
            raise ValueError('Issued guidance has no observed browser frame')
        frames.remove(frame)
        painted = frame['frame_ms'] * rate + offset
        candidates = [r for r in requests if r.get('output') and
                      r['output'].get('guidance') and r['output']['guidance']['message'] == text]
        if len(candidates) != 1:
            raise ValueError('Ambiguous display-to-generation match')
        request = candidates[0]
        timing = display['delivery_timing']
        start = request.get('transport_started_at_ms', request['at_ms'])
        source = next(t for t in export['turns'] if t['turn_id'] == timing['turn_id'])
        telemetry = request.get('telemetry') or {}
        scopes = [r for r in requests if r['task'] == 'DISCUSSION_SCOPE' and
                  r['at_ms'] >= request['end_ms'] and r['end_ms'] <= display['issued_at_ms']]
        cards.append(dict(
            display_id=display['display_id'], message=text,
            displayed_at_source_seconds=round((painted-anchor)/1000, 4),
            within_145_seconds=painted-anchor <= 145000,
            source_final_text=source['text'], source_turn_id=source['turn_id'],
            evidence_turn_ids=display['guidance']['evidence_turn_ids'],
            final_to_generation_start_ms=start-timing['final_received_at_ms'],
            generation_ms=telemetry.get('request_elapsed_ms', request['end_ms']-start),
            generation_end_to_issue_ms=display['issued_at_ms']-request['end_ms'],
            scope_requests_before_issue=len(scopes),
            scope_ms=sum((r.get('telemetry') or {}).get('request_elapsed_ms', r['end_ms']-r['at_ms']) for r in scopes),
            issue_to_frame_ms=round(painted-display['issued_at_ms'], 3),
            final_to_frame_ms=round(painted-timing['final_received_at_ms'], 3),
            speech_end_to_frame_ms=round(painted-timing['audio_end_ms'], 3),
            retired_at_source_seconds=None if display.get('retired_at_ms') is None else (display['retired_at_ms']-anchor)/1000,
            reference_encoding=telemetry.get('reference_encoding'),
            input_bytes=telemetry.get('input_bytes'),
            output_tokens=(telemetry.get('usage') or {}).get('output_tokens'),
        ))
    lag = sorted(row['received_at_ms']-row['planned_ms'] for row in audit['feed'])
    tasks = Counter(r['task'] for r in requests)
    generation_times = [(r.get('telemetry') or {}).get('request_elapsed_ms') for r in requests if r['task'] == 'COACHING']
    generation_times = [t for t in generation_times if t is not None]
    return dict(
        mode=audit['mode'], actual_asr=export['actual_asr'], actual_model=export['actual_model'],
        status=audit['status'], variant=audit['variant'],
        exact_inputs=audit.get('input_verification'), protected_unchanged=audit['protected_unchanged'],
        actual_requests=len(requests), tasks=dict(tasks),
        model_settings=sorted({(r.get('telemetry') or {}).get('requested_model','UNKNOWN')+' / '+(r.get('telemetry') or {}).get('reasoning_effort','UNKNOWN') for r in requests}),
        final_turns=len(export['turns']),
        eligible_turns=export['coaching']['health']['eligible_turns'],
        ingested_events=len(audit['feed']),
        input_lag_ms=dict(median=median(lag), p95=lag[math.ceil(len(lag)*.95)-1], maximum=max(lag)),
        cards=cards, total_displayed_cards=len(cards),
        displayed_during_source=sum(c['within_145_seconds'] for c in cards),
        all_generation_median_ms=median(generation_times) if generation_times else None,
        errors=audit['errors'], request_errors=[r.get('error') for r in requests if r.get('error')],
        health=export['coaching']['health'], pending_at_export=export['coaching']['pending'],
        decision_reasons=dict(Counter(reason for row in export['coaching']['decisions'] for reason in row['reason_codes'])),
        role_change_attempts=audit.get('role_change_attempts',[]),
        usefulness='Unscored: source-linked review must precede any performance verdict.',
    )


def main(root):
    root = Path(root)
    result = {arm: summarize(root/arm) for arm in ('before','after')}
    before, after = result['before'], result['after']
    result['same_input'] = before['exact_inputs'] == after['exact_inputs']
    result['same_model_settings'] = before['model_settings'] == after['model_settings']
    result['limitations'] = ['One real-model run per condition; fresh outputs and evolving coaching histories can differ.',
        'Only recorded ASR and role results are replayed. No new audio capture or Soniox recognition was measured.',
        'Speech-end timing uses the saved ASR word timestamps, not a new acoustic annotation.',
        'Frame time is a double-requestAnimationFrame browser observation, not a physical display sensor.']
    (root/'measurements.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: {f:v[f] for f in ('actual_requests','total_displayed_cards','input_lag_ms')} for k,v in result.items() if k in ('before','after')}, ensure_ascii=False))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    main(parser.parse_args().root)
