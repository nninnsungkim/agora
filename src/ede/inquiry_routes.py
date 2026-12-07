"""Follow the two parent-reviewed routes using the existing coach's evidenced decisions."""
import re

from .child_signals import child_signal
from .contracts import reliable_turn
from .state import normalize, participation_active


def visible_routes(state):
    """Prepared material. Seeing a route is neither a live delivery nor evidence of use."""
    brief = state.session_brief or {}
    if (not state.stack_enabled or state.discussion_boundary or not participation_active(state.controls)
            or not state.controls.get('context_consent_active') or brief.get('language', 'en') != state.language):
        return []
    from .guidance_stack import opening_material_wording
    already_offered = opening_material_wording(state)
    result = []
    fast_live = getattr(state, 'fast_live', False)
    if fast_live:
        children = [turn for turn in state.turns.values() if turn['speaker'] == 'CHILD'
                    and reliable_turn(turn, soniox_trial=state.controls.get('soniox_native_confidence_trial', False))]
        if children and child_signal(children[-1]['text']) == 'CLOSE':
            return []
        has_idea = any(not child_signal(turn['text']) and re.search(
            r"\b(?:i (?:think|would|could|pick|choose|want)|i'd|we (?:can|could|should)|"
            r"(?:the|this|that) \w+ one|maybe|let's)\b|(?:같아|생각해|할래|보자|좋겠|고를래|이걸)",
            turn['text'], re.I) for turn in children)
    for route in brief.get('inquiry_routes', ()):
        if (fast_live and route['kind'] == 'ACTION' and
                (not has_idea or brief.get('origin') == 'PARENT_TOPIC' and not brief.get('session_guide'))):
            continue
        history = state.route_progress.get(route['id'], ())
        stage = history[-1]['stage'] if history else 'opening'
        if stage == 'retired':
            continue
        next_move = route['next']
        if (fast_live and brief.get('origin') == 'PARENT_TOPIC'
                and route['kind'] == 'QUESTION' and not brief.get('session_guide')):
            next_move = next((row['compare'] for row in brief.get('prepared_investigations', ())
                              if row.get('compare') and len(row['compare']) <= 220), None)
        if next_move and normalize(next_move) in already_offered:
            next_move = None
        result.append(dict(id=route['id'], kind=route['kind'], step_id=f"{route['id']}:{stage}",
            current=next_move if stage == 'next' else route['opening'] if stage == 'opening' else None,
            when=route['when'] if stage != 'next' else None,
            next=next_move if stage != 'next' else None, skip_when=route['skip_when'],
            previous_evidence_turn_ids=history[-1]['evidence_turn_ids'] if history else []))
    return result


def linked_route(brief, step_id):
    """Only server-issued IDs for an actual step of this reviewed plan can be bound."""
    if not isinstance(step_id, str):
        return None
    route_id, _, stage = step_id.rpartition(':')
    if stage not in ('opening', 'waiting', 'next'):
        return None
    return next((route for route in (brief or {}).get('inquiry_routes', ()) if route['id'] == route_id), None)


def card_route(brief, card):
    route = linked_route(brief, card.get('prepared_investigation_id'))
    if route:
        return dict(route_id=route['id'], route_kind=route['kind'])
    direction = (card.get('card_context') or {}).get('direction')
    return dict(route_kind='ACTION' if direction in ('CHANGE', 'CHECK', 'RETRY') else 'QUESTION')


def prepared_wording(routes):
    return {normalize(text) for route in routes for text in (route['current'], route['next']) if text}


def apply_updates(state, basis, updates, now_ms):
    """Consume only the exact step judged, using new, still-intact and attributable finals."""
    if not updates or not basis.get('inquiry_routes'):
        return []
    visible = {row['step_id']: row for row in visible_routes(state)}
    judged = {row['step_id'] for row in basis['inquiry_routes']}
    turns = {t['turn_id']: t for t in basis['session_evidence']}
    targets = [u.get('display_id') for u in updates if isinstance(u, dict)]
    if not any(isinstance(target, str) and target in visible and target in judged for target in targets):
        return []
    events = {e.get('turn_id'): e['state_version'] for e in state.events
              if e.get('event_type', 'TRANSCRIPT_FINAL') in
              ('TRANSCRIPT_FINAL', 'TRANSCRIPT_CORRECTED', 'SPEAKER_REASSIGNED')}
    accepted = []
    for edit in updates:
        if not isinstance(edit, dict):
            continue
        target, action, ids = edit.get('display_id'), edit.get('action'), edit.get('evidence_turn_ids')
        if not isinstance(target, str) or target not in judged or target not in visible or targets.count(target) != 1:
            continue
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 6 or
                any(not isinstance(tid, str) or tid not in turns or state.turns.get(tid) != turns[tid]
                    or not reliable_turn(turns[tid], soniox_trial=state.controls['soniox_native_confidence_trial'])
                    for tid in ids) or len(ids) != len(set(ids))):
            continue
        route = visible[target]
        history = state.route_progress.get(route['id'], [])
        since = history[-1]['through_version'] if history else -1
        fresh_roles = {turns[tid]['speaker'] for tid in ids if since < events.get(tid, -1) <= basis['state_version']}
        roles = {turns[tid]['speaker'] for tid in ids}
        if not fresh_roles:
            continue
        if action == 'ADVANCE' and route['next'] and 'CHILD' in fresh_roles:
            stage = 'next'
        elif action == 'PARENT_ASKED' and route['current'] and roles == {'PARENT'}:
            stage = 'waiting' if route['next'] else 'retired'
        elif action == 'OUTDATED' or action == 'ADDRESSED' and roles == {'CHILD'}:
            stage = 'retired'
        elif (action == 'CHILD_RESPONDED' and roles == {'CHILD', 'PARENT'} and 'CHILD' in fresh_roles and
              min(turns[tid]['start_ms'] for tid in ids if turns[tid]['speaker'] == 'PARENT') <
              min(turns[tid]['start_ms'] for tid in ids if turns[tid]['speaker'] == 'CHILD')):
            stage = 'retired'
        else:
            continue
        state.route_progress.setdefault(route['id'], []).append(dict(
            stage=stage, through_version=basis['state_version'], evidence_turn_ids=list(ids)))
        state.presentation_revision += 1
        state.presentation_events.append(dict(action='ROUTE_STEP', reason=action, step_id=target, stage=stage,
            revision=state.presentation_revision, at_ms=now_ms, evidence_turn_ids=list(ids)))
        accepted.append(dict(step_id=target, stage=stage, evidence_turn_ids=list(ids)))
    return accepted


def forget_evidence(state, turn_id):
    if state.discussion_boundary and state.discussion_boundary['turn_id'] == turn_id:
        state.discussion_boundary = None
        state.presentation_revision += 1
    for route_id, history in list(state.route_progress.items()):
        for index, change in enumerate(history):
            if turn_id in change['evidence_turn_ids']:
                del history[index:]
                if not history:
                    del state.route_progress[route_id]
                state.presentation_revision += 1
                break
    state.presentation_events = [entry for entry in state.presentation_events if
        entry.get('action') != 'ROUTE_STEP' or turn_id not in entry.get('evidence_turn_ids', ())]
