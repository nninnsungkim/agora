"""Audit published parent-child replay evidence; never grade educational quality.

Checks the saved source, request journal and browser observations without model
calls. Estimated arrivals remain estimates, even when browser delivery is real.
"""
import argparse
from collections import Counter
import json
from pathlib import Path


COMPLETE = {'TRANSCRIPT_FINAL': 'FINAL', 'TRANSCRIPT_CORRECTED': 'CORRECTED',
            'SPEAKER_REASSIGNED': 'CORRECTED'}
TURN_FIELDS = ('turn_id', 'speaker', 'text', 'transcript_version')


def _number(value):
    return type(value) in (int, float)


def _signature(case_id, folder, row):
    return (case_id, folder, row.get('task'), json.dumps(row.get('input'), sort_keys=True),
            json.dumps(row.get('output'), sort_keys=True))


def _received_snapshot(events, request):
    """Reconstruct the captured version, not later speech received in flight."""
    packet = request.get('input') or {}
    version = packet.get('state_version')
    started = request.get('started_at_ms')
    turns = {}
    for event in events:
        received = event.get('received_at_ms')
        if not _number(received) or received > started:
            continue
        event_version = event.get('state_version')
        if type(version) is int and type(event_version) is int and event_version > version:
            continue
        kind = event.get('event_type')
        if kind not in COMPLETE and kind not in ('TRANSCRIPT_PARTIAL', 'TRANSCRIPT_RETRACTED'):
            continue
        tid = event.get('turn_id')
        if not tid:
            continue
        row = dict(turns.get(tid, {}))
        row.update({key: event[key] for key in (*TURN_FIELDS, 'start_ms') if key in event})
        row['transcript_status'] = COMPLETE.get(kind,
            'PARTIAL' if kind == 'TRANSCRIPT_PARTIAL' else 'RETRACTED')
        turns[tid] = row
    return [row for row in sorted(turns.values(), key=lambda row: row.get('start_ms', 0))
            if row['transcript_status'] in ('FINAL', 'CORRECTED')]


def validate_parent_child_replay(audit, protocols, *, require_actual=True):
    """Return bounded failure evidence and counts; no source wording is repaired.

    ``protocols`` maps case IDs to complete source protocols. Full transcript
    comparison deliberately rejects a partial offline fixture against a full
    case. Missing model cards may be a valid capture, never proof of usefulness.
    """
    issues = []
    def fail(code, **where):
        issues.append(dict(code=code, **where))

    if require_actual and audit.get('mode') != 'REAL_MODEL_PUBLISHED_PARENT_CHILD_TEXT':
        fail('NOT_ACTUAL_PARENT_CHILD_MODEL_REPLAY')
    if audit.get('status') != 'COMPLETED':
        fail('AUDIT_NOT_COMPLETED', status=audit.get('status'))
    if audit.get('protected_unchanged') is not True:
        fail('PROTECTED_RUNTIME_CHANGED_OR_UNVERIFIED')
    if audit.get('source_duration_ms') is not None or audit.get('timing_basis') != 'REPLAY_ESTIMATE_EXPLICIT':
        fail('ESTIMATED_SOURCE_TIME_MISREPRESENTED')

    journal = audit.get('request_log', [])
    cap = audit.get('max_requests')
    if type(cap) is not int or cap < 1 or len(journal) > cap:
        fail('REQUEST_CAP_EXCEEDED_OR_UNDECLARED', requests=len(journal), cap=cap)
    if [row.get('attempt_number') for row in journal] != list(range(1, len(journal)+1)):
        fail('JOURNAL_ATTEMPT_SEQUENCE_INVALID')
    if require_actual and audit.get('paid_calls') != len(journal):
        fail('PAID_ATTEMPTS_UNDERCOUNTED', journal_requests=len(journal), paid_calls=audit.get('paid_calls'))
    if require_actual and not journal:
        fail('NO_ACTUAL_MODEL_REQUESTS')
    for row in journal:
        if row.get('status') != 'COMPLETED' or row.get('error'):
            fail('JOURNAL_REQUEST_NOT_COMPLETED', attempt=row.get('attempt_number'), status=row.get('status'))
    signatures = Counter(_signature(row.get('case_id'), row.get('artifact_folder', '.'), row)
                         for row in journal)
    counts = dict(source_turns_expected=0, source_turns_received=0, coaching_requests=0,
        evidence_turns_checked=0, future_or_changed_evidence=0, model_cards=0,
        browser_cards_verified=0, journal_requests=len(journal), request_cap=cap,
        feed_errors=0, browser_errors=0, server_errors=0, request_errors=0,
        fresh_finals_during_requests=0, retained=0, replaced=0, removed=0)
    run_results = []
    for run in audit.get('runs', []):
        case_id = run.get('case_id')
        protocol = protocols.get(case_id)
        before = len(issues)
        if protocol is None:
            fail('SOURCE_PROTOCOL_MISSING', case_id=case_id)
            continue
        if run.get('status') != 'COMPLETED':
            fail('RUN_NOT_COMPLETED', case_id=case_id, status=run.get('status'))
        if run.get('preloaded_turn_count') != 0:
            fail('PRELOADED_TRANSCRIPT', case_id=case_id)
        if (run.get('source_duration_ms') is not None or run.get('timing_basis') != 'REPLAY_ESTIMATE_EXPLICIT'
                or (protocol.get('timing_estimate') or {}).get('kind') != 'REPLAY_ESTIMATE_EXPLICIT'
                or (protocol.get('source') or {}).get('source_duration_ms') is not None):
            fail('ESTIMATED_SOURCE_TIME_MISREPRESENTED', case_id=case_id)
        source = protocol.get('source_turns', [])
        expected = [dict(turn_id=f't{index}', speaker=protocol['role_mapping'][row['role']], text=row['text'])
                    for index, row in enumerate(source, 1)]
        final = run.get('final_transcript', [])
        actual = [{key: row.get(key) for key in ('turn_id', 'speaker', 'text')} for row in final]
        counts['source_turns_expected'] += len(expected)
        counts['source_turns_received'] += len(actual)
        if expected != actual:
            fail('SOURCE_TRANSCRIPT_MISMATCH', case_id=case_id,
                 expected_count=len(expected), received_count=len(actual))
        for field in ('feed_errors', 'browser_errors', 'server_errors'):
            errors = run.get(field)
            if errors is None or errors:
                fail(field.upper(), case_id=case_id, count=len(errors) if isinstance(errors, list) else None)
            counts[field] += len(errors) if isinstance(errors, list) else 0

        events = run.get('events', [])
        by_id={row['turn_id']:row for row in expected}
        for event in events:
            if event.get('event_type') == 'TRANSCRIPT_FINAL':
                original=by_id.get(event.get('turn_id'))
                if original is None or any(event.get(key)!=original[key] for key in ('speaker','text')):
                    fail('SOURCE_FINAL_EVENT_CHANGED',case_id=case_id,turn_id=event.get('turn_id'))
        requests = run.get('requests', [])
        for index, request in enumerate(requests, 1):
            if request.get('error'):
                counts['request_errors'] += 1
                fail('REQUEST_ERROR', case_id=case_id, request=index, error=request['error'])
            signature = _signature(case_id, run.get('artifact_folder', '.'), request)
            if signatures[signature] < 1:
                fail('REQUEST_NOT_IN_JOURNAL', case_id=case_id, request=index)
            else:
                signatures[signature] -= 1
            if request.get('task') != 'COACHING':
                continue
            counts['coaching_requests'] += 1
            if not _number(request.get('started_at_ms')):
                fail('REQUEST_START_TIME_MISSING', case_id=case_id, request=index)
                continue
            expected_evidence = _received_snapshot(events, request)
            packet = request.get('input') or {}
            evidence = packet.get('session_evidence', [])
            project = lambda rows: [tuple(row.get(key) for key in TURN_FIELDS) for row in rows]
            counts['evidence_turns_checked'] += len(evidence)
            if project(expected_evidence) != project(evidence):
                counts['future_or_changed_evidence'] += 1
                fail('FUTURE_OR_CHANGED_REQUEST_EVIDENCE', case_id=case_id, request=index,
                     expected_ids=[row.get('turn_id') for row in expected_evidence],
                     received_ids=[row.get('turn_id') for row in evidence])
            ended = request.get('completed_at_ms')
            if _number(ended):
                counts['fresh_finals_during_requests'] += sum(
                    event.get('event_type') in COMPLETE and _number(event.get('received_at_ms'))
                    and request['started_at_ms'] < event['received_at_ms'] <= ended for event in events)

        verified_cards = 0
        for card in run.get('displays', []):
            counts['model_cards'] += 1
            display_id = card.get('display_id')
            message = (card.get('guidance') or {}).get('message')
            issued, ack = card.get('issued_at_ms'), card.get('rendered_at_ms')
            basis = (card.get('reference_delivery') or {}).get('based_on_state_version', card.get('state_version'))
            matching = [request for request in requests if request.get('task') == 'COACHING'
                and (request.get('input') or {}).get('state_version') == basis
                and ((request.get('output') or {}).get('guidance') or {}).get('message') == message
                and _number(request.get('completed_at_ms')) and _number(issued)
                and request['completed_at_ms'] <= issued+5]
            if not matching or not isinstance(message, str) or not message:
                fail('CARD_NOT_EXACT_MODEL_OUTPUT', case_id=case_id, display_id=display_id)
            confirmations = [event for event in run.get('presentation_events', [])
                if event.get('action')=='RENDER_CONFIRMED' and event.get('display_id')==display_id
                and event.get('at_ms')==ack]
            valid_ack = (_number(issued) and _number(ack) and issued <= ack
                and card.get('delivery_status')=='RENDER_CONFIRMED' and confirmations
                and (card.get('delivery_deadline_ms') is None or ack <= card['delivery_deadline_ms']))
            if not valid_ack:
                fail('CARD_RENDER_ACK_UNVERIFIED', case_id=case_id, display_id=display_id)
            paints = [row for row in run.get('dom', []) if row.get('text')==message
                and _number(row.get('server_dom_ms')) and _number(row.get('server_frame_ms'))
                and _number(issued) and _number(ack) and row['server_dom_ms'] >= issued-5
                and row['server_dom_ms'] <= row['server_frame_ms'] <= ack+50]
            if not paints:
                fail('CARD_DOM_PAINT_UNVERIFIED', case_id=case_id, display_id=display_id)
            if matching and valid_ack and paints:
                verified_cards += 1
        counts['browser_cards_verified'] += verified_cards
        for event in run.get('presentation_events', []):
            action = event.get('action')
            if action == 'RETAIN':counts['retained'] += 1
            elif action == 'REPLACE':counts['replaced'] += 1
            elif action in ('CLEAR', 'REMOVE', 'RETIRE'):counts['removed'] += 1
        run_results.append(dict(case_id=case_id, source_exact=expected==actual,
            expected_turns=len(expected), received_turns=len(actual), verified_cards=verified_cards,
            valid=len(issues)==before))
    if not run_results:
        fail('NO_SOURCE_RUNS')
    if any(signatures.values()):
        fail('JOURNAL_REQUESTS_NOT_IN_CAPTURE', count=sum(signatures.values()))
    return dict(valid=not issues, status='PASS' if not issues else 'FAIL',
        mode='OFFLINE_EVIDENCE_VALIDATION_NOT_EDUCATIONAL_QUALITY', actual_model_required=require_actual,
        timing_interpretation='Estimated source arrivals; browser ACK/paint observations are separate.',
        counts=counts, runs=run_results, issues=issues,
        delivery_observed=counts['browser_cards_verified']>0,
        learning_effect_measured=False, parent_reading_measured=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit',type=Path,required=True)
    parser.add_argument('--protocol',type=Path,action='append',required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--allow-fixture',action='store_true')
    args=parser.parse_args()
    read=lambda path:json.loads(path.read_text(encoding='utf-8'))
    protocols={value['id']:value for value in map(read,args.protocol)}
    result=validate_parent_child_replay(read(args.audit),protocols,require_actual=not args.allow_fixture)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],counts=result['counts'],issues=result['issues']),ensure_ascii=False))
    return 0 if result['valid'] else 1


if __name__=='__main__':
    raise SystemExit(main())
