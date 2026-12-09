"""Render exact cards, browser transitions and dialogue from a paired replay audit."""
import argparse
import json
from pathlib import Path


def seconds(milliseconds):
    return '—' if milliseconds is None else f'{milliseconds / 1000:.3f} s'


def cell(text):
    return text.replace('|', '&#124;').replace('\n', '<br>')


def rows_for_run(row):
    case = row['protocol']
    origin = row['scheduled_opportunity_at_ms']
    slots = {slot.get('display_id'): slot for slot in row['delivery_slots']}
    displays = {item['display_id']: item for item in row['displays']}
    labels = {item['display_id']: f'Card {i}' for i, item in enumerate(row['delivery_metrics'], 1)}
    finals = {item['turn_id']: item['received_at_ms'] for item in row['events']
              if item.get('event_type') == 'TRANSCRIPT_FINAL'}
    yield f'## {case["topic"]} · {case["variant"]}'
    yield ''
    yield '| Source end | Turn | Speaker | Exact conversation |'
    yield '|---:|---|---|---|'
    for turn in case['source_turns']:
        mark = ' **paired difference**' if turn['turn_id'] == case['variant_turn_id'] else ''
        yield f'| {seconds(turn["end_ms"])} | {turn["turn_id"]}{mark} | {turn["role"]} | {cell(turn["text"])} |'
    yield ''
    yield '| Card | Slot due | Edge frame | Render ACK | Latest source final → frame | Provider time | Exact guidance |'
    yield '|---|---:|---:|---:|---:|---:|---|'
    for metric in row['delivery_metrics']:
        display_id = metric['display_id']
        message = metric['message']
        issued = displays[display_id]['issued_at_ms']
        frame = next((item['server_frame_ms'] for item in row['dom']
                      if item['text'] == message and item['server_dom_ms'] >= issued - 3
                      and item['server_frame_ms'] is not None), None)
        source_received = finals.get(metric['source_snapshot_latest_turn'])
        due = slots.get(display_id, {}).get('due_at_ms')
        yield (f'| {labels[display_id]} | {seconds(due - origin if due is not None else None)}'
               f' | {seconds(frame - origin if frame is not None else None)} | {metric["at_s"]:.3f} s'
               f' | {seconds(frame - source_received if frame is not None and source_received is not None else None)}'
               f' | {seconds(metric["generation_ms"])} | {cell(message)} |')
    if not row['delivery_metrics']:
        yield '| No acknowledged card | — | — | — | — | — | — |'
    yield ''
    yield '| Edge frame | Screen |'
    yield '|---:|---|'
    visibility = [item for item in row['guidance_visibility'] if item['server_frame_ms'] is not None]
    for item in visibility:
        visible = cell(item['text']) if item['visible'] else 'Empty'
        yield f'| {seconds(item["server_frame_ms"] - origin)} | {visible} |'
    yield ''
    paired_final = finals[case['variant_turn_id']]
    yield f'Paired turn reached the server at {seconds(paired_final - origin)}.'
    if case['pair_id'] == 'playground-queue':
        previous = next((item for item in reversed(visibility) if item['server_frame_ms'] < paired_final), None)
        change = next((item for item in visibility if item['server_frame_ms'] >= paired_final), None)
        if previous and previous['visible']:
            if change:
                delay = seconds(change['server_frame_ms'] - paired_final)
                outcome = 'a replacement painted' if change['visible'] else 'the screen cleared without a replacement'
                yield f'The previous card was visible at the paired turn. After {delay}, {outcome}.'
            else:
                yield f'The same card remained visible through {seconds(row["elapsed_ms"])}.'
        else:
            yield 'There was no visible card at the paired turn to test for retention or removal.'
    yield ''
    for item in row['presentation_events']:
        if item['action'] in ('RETAIN', 'CLEAR'):
            label = labels.get(item['display_id'], item['display_id'])
            yield f'- {seconds(item["at_ms"] - origin)} engine {item["action"].lower()} of {label} (`{item["reason"]}`).'
    for slot in row['delivery_slots']:
        if slot['due_at_ms'] > origin + row['elapsed_ms']:
            continue
        lateness = slot.get('display_lateness_ms')
        status = f'{seconds(lateness)} past deadline' if lateness is not None and lateness > 0 else slot['status']
        yield f'- Slot {slot["slot_id"]} due {seconds(slot["due_at_ms"] - origin)}, {status}.'
    yield ''


def build(audit_path, out):
    audit = json.loads(audit_path.read_text(encoding='utf-8'))
    lines = ['# Paired coaching replays', '',
             f'Run mode `{audit["mode"]}`. Recorded status `{audit["status"]}`. '
             f'Paid text attempts {audit["paid_calls"]}/{audit["max_requests"]}.', '',
             'Times start at the beginning of the dialogue. Each pair changes one finalized turn. '
             'Edge frame time uses browser–server clock calibration, and render ACK uses server time. '
             'Exact model inputs, outputs and failures are in the audit.', '']
    for row in audit['runs']:
        if row.get('status') == 'COMPLETED':
            lines.extend(rows_for_run(row))
    out.write_text('\n'.join(lines) + '\n', encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    build(args.audit, args.out)
