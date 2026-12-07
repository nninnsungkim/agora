"""Evidence-backed display admission; the existing Governor remains authoritative.

Semantic judgments still belong to the Reasoner. Code can verify whose speech
supports a judgment and protect ongoing work, not certify educational insight.
"""
from hashlib import sha256
from .contracts import reliable_turn


def facilitation_exchanges(snapshot):
    """Recent CHILD -> PARENT -> CHILD exchanges; association is not causation.

    IDs reference the existing transcript once. No LLM, keyword classifier,
    manufactured pedagogical label, or claim of improvement is introduced.
    """
    turns=snapshot['session_evidence']
    boundary = (snapshot.get('discussion_boundary') or {}).get('turn_id')
    if boundary:
        start = next((i for i, t in enumerate(turns) if t['turn_id'] == boundary), len(turns))
        turns = turns[start:]
    trial=snapshot['controls'].get('soniox_native_confidence_trial',False)
    groups=[]
    for t in turns:
        role=t['speaker'] if reliable_turn(t,soniox_trial=trial) else 'UNRELIABLE'
        if groups and groups[-1][0]==role:
            groups[-1][1].append(t)
        else:
            groups.append((role,[t]))
    frames=[]
    for before,parent,after in zip(groups,groups[1:],groups[2:]):
        if (before[0],parent[0],after[0])!=('CHILD','PARENT','CHILD'):
            continue
        identities=[{t.get('speaker_id') for t in group[1]} for group in (before,parent,after)]
        if (any(len(ids)!=1 or not next(iter(ids)) for ids in identities) or
                identities[0]!=identities[2] or identities[0]==identities[1]):
            continue  # Never credit one child's response as another child's change.
        # Overlapping voices cannot establish a before/after interaction.
        b,p,a=before[1][-2:],parent[1][-2:],after[1][-2:]
        if b[-1]['end_ms']>p[0]['start_ms'] or p[-1]['end_ms']>a[0]['start_ms']:
            continue
        rows=b+p+a
        key='|'.join(f"{t['turn_id']}:{t['transcript_version']}" for t in rows)
        frames.append(dict(exchange_id='exchange_'+sha256(key.encode()).hexdigest()[:12],
            before_turn_ids=[t['turn_id'] for t in b],parent_turn_ids=[t['turn_id'] for t in p],
            response_turn_ids=[t['turn_id'] for t in a]))
    return frames[-4:]


def validate_attention(output,snapshot):
    info=output['attention']
    turns={t['turn_id']:t for t in snapshot['session_evidence']}
    ids=info['child_working_turn_ids']
    if len(set(ids))!=len(ids) or any(tid not in turns or turns[tid]['speaker']!='CHILD'
            or not reliable_turn(turns[tid],soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial',False))
            for tid in ids):
        raise ValueError('INVALID_ATTENTION_EVIDENCE')
    latest_child=next((t for t in reversed(snapshot['session_evidence']) if t['speaker']=='CHILD'),{})
    if ids and latest_child.get('turn_id') not in ids:
        raise ValueError('ATTENTION_MUST_DESCRIBE_CURRENT_CHILD_WORK')
    if set(ids).intersection(output['safeguards']['participation_boundary_turn_ids']):
        # The same evidence was interpreted as both continuing independent
        # work and withdrawal. Neither interpretation justifies an automatic
        # closure card; preserve silence and make the ambiguity observable.
        raise ValueError('AMBIGUOUS_PARTICIPATION_SCOPE')
    exchange_id=info['reflection_exchange_id']
    if exchange_id is not None and not any(f['exchange_id']==exchange_id for f in facilitation_exchanges(snapshot)):
        raise ValueError('INVALID_REFLECTION_EXCHANGE')


def answers_prepared_lookup(output, snapshot):
    """A sourced explanation can stand alone. Match it to the turn that needed it."""
    if 'guidance_stack' not in snapshot or (output.get('attention') or {}).get('reflection_exchange_id'):
        return False
    guards = output['safeguards']
    if not guards.get('requires_verified_knowledge') or not guards.get('knowledge_source_ids'):
        return False
    requested = (snapshot.get('knowledge_context') or {}).get('requested_for_turn_ids', ())
    guidance = output.get('guidance') or {}
    plan = (output.get('learning_update') or {}).get('plan') or {}
    return bool(set(requested).intersection(guidance.get('evidence_turn_ids', ()),
                                            plan.get('evidence_turn_ids', ())))


def admission_reason(output,snapshot,*,manual=False,reference=False):
    """A valid proposal may be held without discarding its learning observation."""
    if output.get('schema_version')!='guidance.v1.5' or output['guidance'] is None:
        return None
    if output['safeguards']['participation_boundary_turn_ids']:
        return None  # The Governor withholds the nudge for this decision.
    info=output['attention']
    if not manual and not reference and info['child_working_turn_ids']:
        return 'CHILD_PURSUING_NEXT_STEP'
    if not manual and not reference and snapshot.get('pending_parent_question'):
        return 'PARENT_QUESTION_PENDING'
    plan=output['learning_update']['plan']
    if plan['intended_child_action'] is None and answers_prepared_lookup(output, snapshot):
        return None
    if (info['reflection_exchange_id'] is not None or
            (plan['intended_child_action'] is None and snapshot.get('conversation_mode')!='PARENT_REFLECTION')):
        frame=next((f for f in facilitation_exchanges(snapshot)
                    if f['exchange_id']==info['reflection_exchange_id']),None)
        evidence=set(output['guidance']['evidence_turn_ids'])
        if not frame and info['reflection_exchange_id'] is None:
            # Meaningful child-led change can be recognized without claiming
            # parent credit. Preserve that product behavior, but a single-turn
            # recap is not a before/after observation.
            rows=[t for t in snapshot['session_evidence'] if t['turn_id'] in evidence]
            identities={t.get('speaker_id') for t in rows}
            if (len(rows)>=2 and len(identities)==1 and all(identities) and
                    all(t['speaker']=='CHILD' for t in rows)):
                return None
        if not frame or not all(evidence.intersection(frame[k])
                for k in ('before_turn_ids','parent_turn_ids','response_turn_ids')):
            return 'REFLECTION_NEEDS_INTERACTION_EVIDENCE'
    return None
