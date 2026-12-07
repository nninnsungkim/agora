"""Current parent-facing choices, backed by the existing delivery ledger.

Only the Engine's Governor-authorized issuance can add a row. A display ID
identifies one wording; a slot keeps its position when that wording changes.
Call mutation helpers under the engine lock.
"""
from copy import deepcopy

from .contracts import reliable_turn
from .presentation import DELIVERY_WINDOW_MS, automatic_set_count
from .state import normalize, participation_active


def _eligible(row):
    return (row.get('stack_active') and not row.get('invalidated') and row.get('guidance')
            and row.get('delivery_status') not in ('INVALIDATED', 'EXPIRED'))


def live_items(state):
    """Canonical current rows; callers copying them outside the lock must detach."""
    if not participation_active(state.controls):
        return []
    slots = {}
    for row in state.display_history:
        if _eligible(row):
            slots[row['stack_id']] = row
    return sorted(slots.values(), key=lambda row: row['stack_position'])


def opening_material_wording(state):
    """Keep the same plan wording in the stack only, even after it is retired."""
    return {normalize(row['guidance']['message']) for row in state.display_history
            if row.get('opening_material') and row.get('guidance')}


def sync_active(state):
    """Maintain the existing latest-card view for scheduling and older clients."""
    items = {row['display_id']: row for row in live_items(state)}
    if items:
        # An ACK and a new issuance can share a clock tick. Slot order describes
        # the parent's reading order, while ledger order describes issuance.
        latest = next(row for row in reversed(state.display_history) if row['display_id'] in items)
        state.active_card = deepcopy(items.get(latest.get('automatic_set_id'), latest))
    elif (state.active_card or {}).get('stack_id'):
        state.active_card = None


def validate_updates(state, snapshot, updates):
    """Only visible IDs and new, reliable, unchanged source turns can change a slot.

    The reasoning model determines semantic fit. This checks its evidence and
    the exact version of each targeted choice, including delayed deliveries.
    Ambiguous or contradictory edits leave the affected item untouched.
    """
    if not isinstance(updates, list) or not updates:
        return []
    live = {row['display_id']: row for row in live_items(state)}
    seen = {row['display_id'] for row in snapshot.get('guidance_stack', [])}
    turns = {turn['turn_id']: turn for turn in snapshot['session_evidence']}
    finalized_at = {event['turn_id']: event['state_version'] for event in state.events
                    if event.get('event_type', 'TRANSCRIPT_FINAL') in
                    ('TRANSCRIPT_FINAL', 'TRANSCRIPT_CORRECTED', 'SPEAKER_REASSIGNED')
                    and 'turn_id' in event}
    valid = []
    target_ids = [op.get('display_id') for op in updates if isinstance(op, dict)]
    refinements = sum(isinstance(op, dict) and op.get('action') == 'REFINE' for op in updates)
    for op in updates:
        if not isinstance(op, dict):
            continue
        target, action, ids = op.get('display_id'), op.get('action'), op.get('evidence_turn_ids')
        if not isinstance(target, str) or target not in seen or target not in live or target_ids.count(target) != 1:
            continue
        if action not in ('PARENT_ASKED', 'CHILD_RESPONDED', 'ADDRESSED', 'OUTDATED', 'REFINE') or (
                action == 'REFINE' and refinements != 1):
            continue
        if (not isinstance(ids, list) or not ids or not all(isinstance(tid, str) for tid in ids)
                or len(ids) != len(set(ids))):
            continue
        if any(tid not in turns or state.turns.get(tid) != turns[tid] or not reliable_turn(
                turns[tid], soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial', False))
                for tid in ids):
            continue
        basis = live[target]['stack_basis_version']
        fresh = [tid for tid in ids if basis < finalized_at.get(tid, -1) <= snapshot['state_version']]
        if not fresh:
            continue
        roles = {turns[tid]['speaker'] for tid in ids}
        if action == 'PARENT_ASKED' and roles != {'PARENT'}:
            continue
        if action == 'ADDRESSED' and roles != {'CHILD'}:
            continue
        if action == 'CHILD_RESPONDED':
            if roles != {'PARENT', 'CHILD'}:
                continue
            parent_start = min(turns[tid]['start_ms'] for tid in ids if turns[tid]['speaker'] == 'PARENT')
            if any(tid not in fresh or turns[tid]['start_ms'] <= parent_start
                   for tid in ids if turns[tid]['speaker'] == 'CHILD'):
                continue
        valid.append(dict(display_id=target, action=action, evidence_turn_ids=list(ids)))
    return valid


def _retire(row, reason, now_ms):
    row.update(stack_active=False, retirement_reason=reason, retired_at_ms=now_ms)
    if row.get('delivery_status') in ('ISSUED', 'BUFFERED'):
        row['delivery_status'] = 'INVALIDATED'


def _clear_answered_question(state, row, evidence):
    note = state.interaction_context or {}
    question = note.get('open_question') or {}
    question_ids = set(question.get('evidence_turn_ids', ()))
    card_ids = set((row.get('guidance') or {}).get('evidence_turn_ids', ()))
    if not card_ids or not card_ids <= question_ids or not question_ids <= state.turns.keys():
        return
    # The working question subsumed this card's original evidence. Once that
    # point is answered, stop calling the old wording open until the coach
    # identifies what remains and grounds it in the newer conversation.
    newest_question_turn = max(state.turns[tid]['start_ms'] for tid in question_ids)
    if any(state.turns[tid]['start_ms'] > newest_question_turn for tid in evidence):
        note['open_question'] = None


def _remove(state, rows, reason, now_ms, evidence=()):
    for row in rows:
        if reason in ('ADDRESSED', 'CHILD_RESPONDED', 'ANSWERED'):
            _clear_answered_question(state, row, evidence)
        _retire(row, reason, now_ms)
        state.presentation_revision += 1
        state.presentation_events.append(dict(action='CLEAR', reason=reason, display_id=row['display_id'],
            revision=state.presentation_revision, at_ms=now_ms, evidence_turn_ids=list(evidence)))


def clear_items(state, reason, now_ms=None):
    # Include pending fallbacks, including if consent has already turned off.
    _remove(state, (r for r in state.display_history if r.get('stack_active')), reason, now_ms)
    sync_active(state)


def remove_items(state, display_ids, reason, now_ms, *, evidence=()):
    """Withdraw specific points without publishing any new wording."""
    ids = set(display_ids)
    if reason in ('ANSWERED', 'PREMISE_CHANGED'):
        slots = {r['stack_id'] for r in live_items(state) if r['display_id'] in ids}
        ids.update(r['display_id'] for r in state.display_history if r.get('stack_id') in slots)
    _remove(state, (r for r in state.display_history if r.get('stack_active') and r['display_id'] in ids),
            reason, now_ms, evidence)
    sync_active(state)


def forget_wording(state):
    """Withdrawal also covers implicitly used material and prior refinements.

    A missing citation is not proof that family context was unused. Accounting
    (issue/ACK/deadline/automatic) remains in place so withdrawal cannot reset
    the rolling cap. Neither recent diagnostics nor old hidden wording survives.
    """
    state.decisions.clear()
    state.observations.clear()
    state.interaction_context = None
    for row in state.display_history:
        row['invalidated'] = True
        for key in ('guidance', 'proposals', 'card_context', 'context_sources', 'knowledge_sources'):
            row.pop(key, None)


def clear_before(state, version, now_ms):
    old = [r for r in state.display_history if r.get('stack_active') and r['stack_basis_version'] < version]
    _remove(state, old, 'DISCUSSION_CHANGED', now_ms)
    sync_active(state)


def apply_updates(state, updates, now_ms, *, successor=None):
    """Apply approved edits. A successor is an already-appended admitted ledger row."""
    current = {row['display_id']: row for row in live_items(state)}
    refine = None
    changed = False
    for op in updates:
        target = current.get(op['display_id'])
        if target is None:
            continue
        if op['action'] == 'REFINE':
            refine = target
        else:
            # Remove the entire addressed wording lineage, including an older
            # fallback, so an expired delivery cannot resurrect it.
            same_slot = (row for row in state.display_history
                         if row.get('stack_active') and row['stack_id'] == target['stack_id'])
            _remove(state, same_slot, op['action'], now_ms, op['evidence_turn_ids'])
            changed = True
    if successor is not None:
        successor.update(stack_active=True, stack_id=refine['stack_id'] if refine else successor['display_id'],
            stack_position=refine['stack_position'] if refine else len(state.display_history),
            stack_basis_version=(successor.get('reference_delivery') or {}).get(
                'based_on_state_version', successor['state_version']))
        if refine:
            successor['stack_refines'] = refine['display_id']
            if successor.get('delivery_status') not in ('ISSUED', 'BUFFERED'):
                confirm_render(state, successor, now_ms)
        changed = True
    if changed:
        sync_active(state)


def confirm_render(state, row, now_ms):
    """Retire earlier wording after the replacement actually reached a screen."""
    if not _eligible(row):
        return
    if row.get('stack_refines'):
        for prior in state.display_history:
            if prior is row:
                break
            if prior.get('stack_active') and prior['stack_id'] == row['stack_id']:
                _retire(prior, 'REFINED', now_ms)
    if row.get('fast_primary'):
        earlier = state.display_history[:state.display_history.index(row)]
        superseded = [prior for prior in earlier if prior.get('fast_primary') and prior.get('stack_active')
                      and not (row.get('buffered_while_hidden') and prior.get('buffered_while_hidden'))]
        _remove(state, superseded, 'SUPERSEDED', now_ms)
    sync_active(state)


def expire_unrendered(state, now_ms, *, returning_browser=False):
    elapsed = [row for row in state.display_history if row.get('stack_active')
               and row.get('delivery_status') == 'ISSUED' and now_ms > row['delivery_deadline_ms']]
    # A lease can lapse below the fold or during another tab switch. The next
    # foreground paint must acquire a fresh lease for the still-current row.
    expired = []
    for row in elapsed:
        if row.get('buffered_while_hidden') or returning_browser:
            # A covered window can stop painting before a visibility notification
            # reaches the server. Only browsers using the catch-up protocol can reclaim it.
            row.update(delivery_status='BUFFERED', buffered_while_hidden=True)
            row.setdefault('buffer_reason', 'NO_PAINT_ACK')
            state.presentation_revision += 1
        else:
            expired.append(row)
    for row in expired:
        row['delivery_status'] = 'EXPIRED'
    _remove(state, expired, 'DELIVERY_EXPIRED', now_ms)
    if elapsed:
        sync_active(state)


def buffer_pending(state, now_ms):
    """Suspend paint leases without claiming they reached a human."""
    expire_unrendered(state, now_ms, returning_browser=True)
    for row in state.display_history:
        if _eligible(row) and row.get('delivery_status') == 'ISSUED':
            row.update(delivery_status='BUFFERED', buffered_while_hidden=True, buffer_reason='TAB_HIDDEN')
            state.presentation_revision += 1
    sync_active(state)


def claim_buffered(state, requested, now_ms):
    """Lease only surviving wordings, preserving the rolling exposure cap even on late return."""
    rows = {row['display_id']: row for row in live_items(state) if row.get('buffered_while_hidden')}
    granted = []
    for did in dict.fromkeys(requested):
        row = rows.get(did)
        if not row or row.get('delivery_status') not in ('BUFFERED', 'ISSUED'):
            continue
        if row['delivery_status'] == 'BUFFERED':
            group = row.get('automatic_set_id') or did
            other_sets = [r for r in state.display_history
                          if (r.get('automatic_set_id') or r['display_id']) != group]
            if row.get('automatic') and automatic_set_count(other_sets, now_ms) >= 10:
                continue
            row.update(delivery_status='ISSUED', delivery_deadline_ms=now_ms + DELIVERY_WINDOW_MS)
            state.presentation_revision += 1
        granted.append(did)
    if granted:
        sync_active(state)
    return granted


def alternative_fits_new_turns(snapshot, baseline, message):
    """An unchecked alternative can cross only a clear continuation."""
    from .discussion_scope import needs_scope_judgment, scope_packet

    boundary = snapshot.get('discussion_boundary') or {}
    packet = scope_packet(snapshot, baseline, boundary_turn_id=boundary.get('turn_id'),
                          candidate_message=message)
    if not packet:
        return False  # No reliable basis for treating the extra final as harmless.
    return not needs_scope_judgment({**packet, 'focus_scope_checks': True})


def retire_unpainted_alternatives(state, now_ms, boundary):
    """The lead's scope result cannot certify an unshown sibling against a change."""
    pending = [row for row in live_items(state)
               if row.get('alternative_basis_turn_id')
               and row.get('delivery_status') == 'ISSUED' and not row.get('buffered_while_hidden')]
    if not pending:
        return
    latest_final_version = next((event['state_version'] for event in reversed(state.events)
        if event.get('event_type') in ('TRANSCRIPT_FINAL', 'TRANSCRIPT_CORRECTED', 'SPEAKER_REASSIGNED')), -1)
    newer = [row for row in pending if row['stack_basis_version'] < latest_final_version]
    if newer:
        snapshot = {**state.snapshot(now_ms), 'discussion_boundary': boundary}
        _remove(state, [row for row in newer if not alternative_fits_new_turns(snapshot,
                row['alternative_basis_turn_id'], row['guidance']['message'])],
                'UNCONFIRMED_ALTERNATIVE_BEFORE_FIRST_PAINT', now_ms)
        sync_active(state)
