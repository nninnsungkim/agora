"""Delivery accounting, independent of educational interpretation."""

DELIVERY_WINDOW_MS = 5000  # A delivery lease, not the 3-second product target.


def guidance_glance(state, card):
    """Describe a displayed point's provenance; never certify its usefulness.

    A replacement is linked to its own admitted decision, not the latest draft.
    Only the prior ID is returned: corrected/deleted history is resolved afresh
    by the existing view, rather than copied into a new permanent record.
    """
    result = dict(display_id=None, context_through_ms=None,
                  newer_completed_speech=False, previous_display_id=None)
    if (not state.controls.get('consent_active') or not card or
            card.get('invalidated') or not card.get('guidance')):
        return result
    result['display_id'] = card['display_id']
    through = card.get('reviewed_through_ms')
    if through is None:
        through = (card.get('reference_delivery') or {}).get('reviewed_through_ms')
    if type(through) in (int, float) and through >= 0:
        result['context_through_ms'] = through
        result['newer_completed_speech'] = any(
            turn.get('transcript_status') in ('FINAL', 'CORRECTED') and
            turn.get('end_ms', -1) > through for turn in state.turns.values())
    decision = next((d for d in reversed(state.decisions)
                     if d.get('display_id') == card['display_id'] and d.get('issued')), None)
    if not decision or not (decision.get('replacement_decision') or {}).get('replace'):
        return result
    change = decision.get('guidance_change') or {}
    prior_id = (decision.get('reasoning') or {}).get('retire_display_id')
    if change.get('relation') not in ('EXTENDS', 'ADDRESSED', 'OUTDATED') or not prior_id:
        return result
    prior = next((r for r in reversed(state.display_history)
                  if r.get('display_id') == prior_id), None)
    if (prior and prior_id != card['display_id'] and prior.get('guidance') and
            not prior.get('invalidated') and prior.get('rendered_at_ms') is not None and
            prior.get('retirement_reason') != 'DISCUSSION_CHANGED' and
            card.get('issued_at_ms') is not None and
            prior['rendered_at_ms'] <= card['issued_at_ms']):
        result['previous_display_id'] = prior_id
    return result


def guidance_change_decision(change, reasoning, snapshot):
    """Validate the existing generator's comparison, not score prose quality.

    An alternative direction cannot evict an unresolved insight. The semantic
    relation is still a model judgment; evidence validity is deterministic.
    """
    from .contracts import reliable_turn
    active = snapshot.get('active_guidance')
    result = dict(replace=False, retire=False, reason='ACTIVE_GUIDANCE_RETAINED')
    if not active or reasoning.get('retire_display_id') != active['display_id']:
        return result
    if not change:
        return {**result, 'reason':'GUIDANCE_CHANGE_NOT_ESTABLISHED'}
    turns = {t['turn_id']:t for t in snapshot['session_evidence']}
    ids = change['evidence_turn_ids']
    if (not ids or len(set(ids)) != len(ids) or any(tid not in turns or not reliable_turn(
            turns[tid], soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial',False)) for tid in ids)):
        return {**result, 'reason':'GUIDANCE_CHANGE_INVALID_EVIDENCE'}
    through = active.get('reviewed_through_ms')
    if through is None:
        through = (active.get('reference_delivery') or {}).get('reviewed_through_ms')
    relation = change['relation']
    paced=(snapshot.get('delivery_policy') or {}).get('fresh_contribution_required') is True
    if (not paced or relation in ('OUTDATED','ADDRESSED')) and (through is None or not any(turns[tid]['end_ms'] > through for tid in ids)):
        return {**result, 'reason':'GUIDANCE_CHANGE_NEEDS_NEW_EVIDENCE'}
    if paced and relation == 'EXTENDS' and reasoning.get('guidance'):
        if not change['contribution'].strip() or not (change.get('advantage') or '').strip():
            return {**result,'reason':'NO_FRESH_CONTRIBUTION_ESTABLISHED'}
        return dict(replace=True,retire=False,reason='SCHEDULED_FRESH_CONTRIBUTION')
    if relation == 'ALTERNATIVE' or not change['contribution'].strip():
        return {**result, 'reason':'UNRESOLVED_INSIGHT_RETAINED'}
    if relation=='EXTENDS' and not (change.get('advantage') or '').strip():
        # Related new speech is evidence, not a comparative benefit. Keep the
        # incumbent when the generator cannot state what replaces its value.
        # Historical metadata without this field does not authorize eviction.
        return {**result, 'reason':'NO_REPLACEMENT_ADVANTAGE'}
    has_card = reasoning.get('guidance') is not None
    # Obsolete guidance must disappear even if its successor is blocked. An
    # extension, however, replaces atomically only after Governor admission.
    return dict(replace=has_card and relation in ('EXTENDS','ADDRESSED','OUTDATED'),
        retire=relation=='OUTDATED' or (relation=='ADDRESSED' and not has_card),
        reason='GUIDANCE_'+relation)


def automatic_set_count(history, now_ms):
    count = 0
    counted_sets = set()
    for record in history:
        if not record.get('automatic'):
            continue
        issued = record.get('issued_at_ms', record.get('displayed_at_ms'))
        if issued is None or now_ms < issued:
            continue
        rendered = record.get('rendered_at_ms')
        if 'delivery_deadline_ms' in record:
            # A lost ACK is not proof that the card was never shown. Reserve
            # through the last possible exposure + 60 seconds, even if withdrawn.
            last_possible = rendered if rendered is not None else record['delivery_deadline_ms']
        else:
            last_possible = record['displayed_at_ms']  # Archived simulation contract.
        if now_ms - last_possible < 60000:
            set_id = record.get('automatic_set_id')
            if set_id is not None:
                if set_id in counted_sets:
                    continue
                counted_sets.add(set_id)
            count += 1
    return count
