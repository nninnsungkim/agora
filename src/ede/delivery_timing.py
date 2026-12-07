"""Delivery telemetry only: never a model input or an admission decision."""
from copy import deepcopy
from uuid import uuid4


def work(snapshot, started_at_ms):
    """One attempt ID follows the job, its candidate and any eventual display.

    Two attempts can use the same transcript version and start on the same tick.
    Keep the input anchor separate from the eventual delivery anchor (a draft
    prepared during speech can later be attached to a compatible final).
    """
    latest = snapshot.get('latest_turn') or {}
    return dict(work_id=uuid4().hex, slot_id=(snapshot.get('delivery_policy') or {}).get('slot_id'),
                basis_turn_id=latest.get('turn_id'),
                basis_transcript_version=latest.get('transcript_version'),
                queued_at_ms=snapshot['now_ms'], work_started_at_ms=started_at_ms)


def dispatch_slot(slot):
    """Content-free cadence diagnostics, including slots without a candidate or a card."""
    result = {key: deepcopy(slot[key]) for key in (
        'slot_id', 'due_at_ms', 'dispatched_at_ms', 'finished_at_ms', 'status', 'display_id',
        'reason', 'blocked_reason', 'wait_reason', 'dispatch_waits', 'last_undispatched_candidate',
        'child_draft_outcome', 'superseded_gap_draft', 'fast_draft_outcomes') if key in slot}
    discarded = slot.get('superseded_draft')
    if discarded:
        result['superseded_draft'] = {k: discarded[k] for k in (
            'kind', 'turn_id', 'draft_state_version', 'discarded_at_ms') if k in discarded}
    return result


def origin(events, snapshot):
    latest = snapshot.get('latest_turn')
    if not latest:
        return None
    # Automatic role attribution can take a model call. Keep that time in the
    # total instead of starting the clock again when the role is resolved.
    event = next((e for e in reversed(events) if e.get('turn_id') == latest['turn_id']
                  and e.get('event_type') != 'SPEAKER_REASSIGNED'
                  and e.get('state_version', 0) <= snapshot['state_version']), None)
    if not event or type(event.get('received_at_ms')) is not int:
        return None  # Historical fixtures/checkpoints need not have this clock.
    return dict(turn_id=latest['turn_id'], transcript_version=latest['transcript_version'],
                final_received_at_ms=event['received_at_ms'],
                audio_end_ms=latest.get('end_ms') if latest.get('timing_source') == 'STREAM_SAMPLE_CLOCK' else None,
                speaker_id=latest.get('speaker_id'), clock='SERVER_SESSION',
                basis='FINAL_TRANSCRIPT_RECEIPT_TO_RENDER_ACK')


def issued(candidate, now_ms):
    value = deepcopy(candidate.get('delivery_origin'))
    if value is None:
        return None
    value.update(issued_at_ms=now_ms, last_model_call_ms=candidate['reasoner_elapsed_ms'],
                 final_to_display_ms=None)
    work = candidate.get('work_timing') or {}
    scope = candidate.get('delivery_scope') or {}
    value.update(work)
    deadline = candidate.get('display_not_before_ms')
    completed = work.get('generation_completed_at_ms')
    if deadline is not None and completed is not None:
        value['display_not_before_ms'] = deadline
        # May overlap a relevance check. This interval is never subtracted from total latency.
        value['generation_finished_before_gap_ms'] = max(0, deadline - completed)
    if scope:
        value['scope'] = deepcopy(scope)
    attempts = candidate.get('scope_attempts') or []
    if attempts:
        value['scope_attempts'] = deepcopy(attempts)
        value['scope_work_total_ms'] = sum(t['check_completed_at_ms'] - t['check_started_at_ms'] for t in attempts)
        if completed is not None and completed <= attempts[0]['check_started_at_ms']:
            value['generation_to_first_scope_ms'] = attempts[0]['check_started_at_ms'] - completed
    for name, start, end in (
            ('worker_queue_ms', work.get('queued_at_ms'), work.get('work_started_at_ms')),
            ('work_start_to_generation_ms', work.get('work_started_at_ms'), work.get('generation_started_at_ms')),
            ('generation_ms', work.get('generation_started_at_ms'), work.get('generation_completed_at_ms')),
            ('generation_to_scope_ms', work.get('generation_completed_at_ms'), scope.get('check_started_at_ms')),
            ('scope_ms', scope.get('check_started_at_ms'), scope.get('check_completed_at_ms')),
            ('scope_apply_wait_ms', scope.get('check_completed_at_ms'), scope.get('applied_at_ms')),
            ('scope_to_issue_ms', scope.get('check_completed_at_ms'), now_ms)):
        if start is not None and end is not None and end >= start:
            value[name] = end - start
    if 'work_started_at_ms' in work:
        # Preparation may start while the child is still speaking.
        value['final_to_work_start_ms'] = work['work_started_at_ms'] - value['final_received_at_ms']
    generated = work.get('generation_completed_at_ms')
    if 'check_completed_at_ms' not in scope and generated is not None and now_ms >= generated:
        value['generation_to_issue_ms'] = now_ms - generated
    return value


def child_audio_anchor(record, turns):
    timing = record.get('delivery_timing')
    refs = set(record['guidance'].get('evidence_turn_ids', ()))
    if timing and refs:
        child = max((t for t in turns if t['turn_id'] in refs and t['speaker'] == 'CHILD'
                     and t.get('timing_source') == 'STREAM_SAMPLE_CLOCK'), key=lambda t:t['end_ms'], default=None)
        if child:
            timing['cited_child_audio'] = dict(turn_id=child['turn_id'], speaker_id=child['speaker_id'],
                                              audio_end_ms=child['end_ms'])


def rendered(record, now_ms, browser_paint=None):
    value = record.get('delivery_timing')
    if value and now_ms >= value['final_received_at_ms']:
        value['final_to_display_ms'] = now_ms - value['final_received_at_ms']
        value['render_confirmed_at_ms'] = now_ms
        value['issue_to_render_ack_ms'] = now_ms - value['issued_at_ms']
        # Only the microphone's browser can align the Soniox word end to its own
        # first painted frame. A missing sample must stay missing.
        if (record.get('rendered_by') == 'BROWSER' and isinstance(browser_paint, dict)
                and value.get('cited_child_audio') and
                browser_paint.get('turn_id') == value['cited_child_audio']['turn_id']):
            elapsed = browser_paint.get('estimated_child_audio_end_to_paint_ms')
            if type(elapsed) is int and 0 <= elapsed <= 86400000:
                value['estimated_child_audio_end_to_paint_ms'] = elapsed
