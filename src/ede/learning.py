"""Evidence and lifecycle for coaching follow-up, never a child ability score."""
from copy import deepcopy


def public_learning_history(records):
    """Keep runtime dependency fences out of the model input and review export."""
    return [{key:deepcopy(value) for key,value in record.items() if not key.startswith('_')}
            for record in records]


def inquiry_cutoff(record, snapshot):
    """The first words of a confirmed new inquiry cannot evidence uptake of its predecessor."""
    boundary = snapshot.get('discussion_boundary') or {}
    if boundary.get('start_ms') is None:
        return None
    if record.get('created_at_version') is not None and boundary.get('state_version') is not None:
        earlier = record['created_at_version'] < boundary['state_version']
    else:
        earlier = record['created_at_ms'] < boundary['start_ms']
    return boundary['start_ms'] if earlier else None


def validate_learning_update(result, snapshot):
    from .contracts import reliable_turn
    update = result['learning_update']
    if result['guidance'] is not None and (not update or not update['plan']):
        raise ValueError('GUIDANCE_REQUIRES_LEARNING_PLAN')
    if update is None:
        return
    if not update['plan'] and not update['review']:
        raise ValueError('EMPTY_LEARNING_UPDATE')
    if result['safeguards']['participation_boundary_turn_ids']:
        raise ValueError('LEARNING_UPDATE_AT_PARTICIPATION_BOUNDARY')
    turns = {t['turn_id']:t for t in snapshot['session_evidence']}

    def evidence(ids, role=None):
        if len(ids) != len(set(ids)) or any(tid not in turns or
                not reliable_turn(turns[tid], soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial',False))
                or (role and turns[tid]['speaker'] != role) for tid in ids):
            raise ValueError('INVALID_LEARNING_EVIDENCE')

    plan = update['plan']
    if plan:
        evidence(plan['evidence_turn_ids'])
        if any(value is not None and isinstance(value,str) and not value.strip() for value in plan.values()):
            raise ValueError('EMPTY_LEARNING_PLAN_TEXT')
    review = update['review']
    if review:
        record = next((r for r in snapshot.get('learning_history',[])
                       if r['opportunity_id'] == review['opportunity_id'] and not r.get('invalidated')),None)
        if not record:
            raise ValueError('UNKNOWN_LEARNING_OPPORTUNITY')
        evidence(review['parent_use_turn_ids'],'PARENT')
        evidence(review['child_response_turn_ids'],'CHILD')
        ids = review['parent_use_turn_ids'] + review['child_response_turn_ids']
        cutoff = inquiry_cutoff(record, snapshot)
        if cutoff is not None and any(turns[tid]['start_ms'] >= cutoff for tid in ids):
            raise ValueError('LEARNING_RESPONSE_BELONGS_TO_NEW_INQUIRY')
        if any(tid in record['_seen_turn_ids'] for tid in ids):
            raise ValueError('LEARNING_RESPONSE_PRECEDES_PLAN')
        if any(turns[tid]['start_ms'] < record['created_at_ms'] for tid in review['child_response_turn_ids']):
            raise ValueError('LEARNING_RESPONSE_PRECEDES_PLAN')
        if review['parent_use_turn_ids'] and review['child_response_turn_ids']:
            # Overlap is allowed: a child may respond before the parent finishes.
            # Speech that started before every cited parent move cannot be its
            # follow-up; record independent child work without a parent-use link.
            first_parent = min(turns[tid]['start_ms'] for tid in review['parent_use_turn_ids'])
            if any(turns[tid]['start_ms'] < first_parent for tid in review['child_response_turn_ids']):
                raise ValueError('LEARNING_RESPONSE_PRECEDES_PARENT_USE')
        if not review['observation'].strip():
            raise ValueError('EMPTY_LEARNING_OBSERVATION')
        if review['parent_use_turn_ids']:
            display = next((r for r in snapshot['display_history']
                            if r['display_id'] == record.get('display_id')),None)
            if not display or display.get('invalidated') or display.get('rendered_at_ms') is None:
                raise ValueError('LEARNING_USE_WITHOUT_RENDER')
            if any(turns[tid]['start_ms'] < display['rendered_at_ms'] for tid in review['parent_use_turn_ids']):
                raise ValueError('LEARNING_USE_PRECEDES_RENDER')


def commit_learning_update(state, update, prediction, now_ms, *, context_dependent=False):
    """Called for source-validated, permitted decisions under the engine lock.

    A passive reference can precede newly appended speech. Plan creation still
    records all currently seen turns, so none is miscounted as later uptake.
    """
    if not update:
        return
    changed = False
    review = update['review']
    if review:
        record = next(r for r in state.learning_history if r['opportunity_id']==review['opportunity_id'])
        if context_dependent and not record.get('_context_dependent',False):
            record['_context_dependent'] = True
            changed = True
        observation = dict(**deepcopy(review),
            parent_uptake='EVIDENCE_OF_USE' if review['parent_use_turn_ids'] else 'UNKNOWN',
            child_response='OBSERVED' if review['child_response_turn_ids'] else 'UNKNOWN',
            causal_effect='NOT_ESTABLISHED')
        # Rewording the same cited exchange is not new evidence or an outcome.
        # New child evidence can extend a parent-only observation. Source
        # corrections invalidate the record via the existing lifecycle.
        def evidence_key(value):
            return tuple(tuple(sorted(value[field])) for field in
                         ('parent_use_turn_ids', 'child_response_turn_ids'))
        if not any(evidence_key(old) == evidence_key(observation) for old in record['reviews']):
            record['reviews'].append(dict(**observation,at_ms=now_ms,state_version=state.version))
            changed = True
    plan = update['plan']
    if plan:
        # Retain the intended contribution even for WAIT; it is not delivered help.
        state.learning_history.append(dict(
            opportunity_id=f'{state.session_id}_learning_{len(state.learning_history)+1}',
            plan=deepcopy(plan),created_at_ms=now_ms,created_at_version=state.version,
            display_id=prediction.get('display_id'),reviews=[],invalidated=False,
            _seen_turn_ids=list(state.turns),_context_dependent=context_dependent))
        changed = True
    if changed:
        state.learning_revision += 1
