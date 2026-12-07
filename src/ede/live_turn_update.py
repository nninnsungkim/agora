"""A compact, source-linked change to the working note in the live card response."""
from .contracts import arr, obj, validate
from .context import pending_learning_followup
from .guided_reasoner import CHILD_INQUIRY_MOVES, STACK_UPDATE, _validated_inquiry_update
from .reported_evidence import source_observation


def enabled(reasoner):
    return (getattr(reasoner, 'joint_live_state', False) and
            getattr(reasoner.provider, 'supports_joint_live_state', False))


def optional(item):
    return {**item, 'type': [item['type'], 'null']}


MOVE = optional(obj(kind={'type': 'string', 'enum': [
    *CHILD_INQUIRY_MOVES, 'PARENT_QUESTION', 'COUNTEREXAMPLE_TRIED', 'TRIED', 'RESOLVED', 'BRIEF_DETOUR']},
    turn_id={'type': 'string'}))
FOLLOWUP = optional(obj(parent_use_turn_ids={**arr({'type': 'string'}), 'maxItems': 4},
                        child_response_turn_ids={**arr({'type': 'string'}), 'maxItems': 6}))
JOINT_PROMPT = """
In this same response, move tags one confirmed new contribution when it changes the inquiry;
null means no update. Use the speaker's words as evidence. An explicit resolution clears the
open question. An ordinary reply need not change it. If offered, retire only an addressed or
outdated point, or ADVANCE a supplied route on new evidence. Followup records heard responses
to a previously shown opportunity. A child's independent contribution needs no parent-use
citation. Leave uncertain connections null. Lookup is for a child's question needing a public fact.
"""


def include_work(packet, snapshot, card_schema):
    """Add only secondary decisions that are possible on this particular input."""
    fields = dict(card=card_schema['properties']['card'], move=MOVE)
    visible = {row['display_id']: row['guidance']['message'] for row in snapshot.get('guidance_stack', ())
               if row.get('guidance')}
    routes = {r['step_id']: r['current'] for r in snapshot.get('inquiry_routes', ()) if r.get('current')}
    if visible or routes:
        packet['visible_points'] = visible
        packet['plan']['available_routes'] = routes
        fields['retire'] = optional(obj(display_id={'type':'string'}, evidence_turn_ids=STACK_UPDATE['properties']['evidence_turn_ids'],
            action={'type':'string', 'enum':['ADDRESSED','PARENT_ASKED','CHILD_RESPONDED','OUTDATED',
                                              *(['ADVANCE'] if routes else [])]}))
    if snapshot.get('workspace_lookup_enabled') and not packet['verified_facts'] and any(
            t['speaker'] == 'CHILD' and t['text'].endswith(('?', '？')) for t in packet['session_evidence']):
        from .contracts import KNOWLEDGE_REQUEST
        fields['lookup'] = optional(KNOWLEDGE_REQUEST)
    followup = pending_learning_followup(snapshot)
    supplied = {t['turn_id'] for t in packet['session_evidence']}
    if followup and supplied.intersection(followup['later_child_turn_ids']):
        record = next(r for r in snapshot['learning_history'] if r['opportunity_id'] == followup['opportunity_id'])
        packet['followup'] = dict(offered=record['plan']['opportunity'],
            parent_turn_ids=[tid for tid in followup['later_parent_turn_ids'] if tid in supplied],
            child_turn_ids=[tid for tid in followup['later_child_turn_ids'] if tid in supplied])
        fields['followup'] = FOLLOWUP
    return obj(**fields), followup


def compact_repeated_text(packet):
    """Refer to words already present in this request, preserving all local evidence."""
    wire = packet.copy()
    turns = {t['turn_id']: t['text'] for t in packet.get('session_evidence', ())}
    turns.update({t['turn_id']: t['excerpt'] for t in packet.get('cited_earlier_turns', ())})

    def from_turn(item, field):
        ids = item.get('evidence_turn_ids', ())
        words = item.get(field)
        if len(ids) == 1 and isinstance(words, str) and len(words) > 30 and turns.get(ids[0]) == words:
            return {**item, field: {'turn_text': ids[0]}}
        return item

    note = packet.get('working_note')
    if note:
        note = wire['working_note'] = note.copy()
        if note.get('open_question'):
            note['open_question'] = from_turn(note['open_question'], 'question')
        if note.get('steps'):
            note['steps'] = [from_turn(step, 'summary') for step in note['steps']]

    recent = {row['message']: i for i, row in enumerate(packet.get('recent_delivered', ()))}
    def from_recent(words):
        if isinstance(words, str) and len(words) > 36 and words in recent:
            return {'recent_delivered_index': recent[words]}
        return words

    if isinstance(packet.get('visible_points'), dict):
        wire['visible_points'] = {key: from_recent(words) for key, words in packet['visible_points'].items()}
    if 'followup' in packet:
        work = packet['followup']
        wire['followup'] = {**work, 'offered': from_recent(work['offered'])}
    return wire


def apply_work(reasoner, snapshot, packet, schema, reply, output, followup):
    """Decode optional work independently. A bad delta cannot invalidate a good card."""
    turns = {row['turn_id']: row for row in packet['session_evidence']}
    for key, spec in schema['properties'].items():
        if key == 'card' or reply.get(key) is None:
            continue
        item = reply[key]
        try:
            validate(item, spec)
        except ValueError:
            reasoner.inquiry_update_issue = 'INVALID_JOINT_METADATA'
            continue
        if key == 'move':
            _merge_move(reasoner, snapshot, packet['working_note'], turns, item)
        elif key == 'retire':
            if set(item['evidence_turn_ids']) <= turns.keys() and item['display_id'] in (
                    packet['visible_points'] | packet['plan']['available_routes']):
                reasoner.stack_updates = [item]  # existing Engine validates target, versions and role
        elif key == 'lookup':
            if item['evidence_turn_ids'] and all(tid in turns and turns[tid]['speaker'] == 'CHILD'
                    for tid in item['evidence_turn_ids']):
                output['knowledge_request'] = item
        elif key == 'followup':
            work = packet['followup']
            if (set(item['parent_use_turn_ids']) <= set(work['parent_turn_ids']) and
                    set(item['child_response_turn_ids']) <= set(work['child_turn_ids']) and any(item.values())):
                review = dict(**item, opportunity_id=followup['opportunity_id'])
                review['observation'] = source_observation(review, snapshot)
                output['learning_update'] = dict(plan=None, review=review)


def _merge_move(reasoner, snapshot, note, turns, move):
    turn = turns.get(move['turn_id'])
    kind = move['kind']
    if (not turn or kind in CHILD_INQUIRY_MOVES and turn['speaker'] != 'CHILD' or
            kind == 'PARENT_QUESTION' and turn['speaker'] != 'PARENT'):
        reasoner.inquiry_update_issue = 'INVALID_INQUIRY_EVIDENCE'
        return
    tid, words = turn['turn_id'], turn['text'].strip()
    # Do not advance the cursor or overwrite newer open work using a move
    # already included in the last note. Corrections invalidate it upstream.
    cursor = note.get('reviewed_through_turn_id')
    if cursor:
        order = {t['turn_id']: i for i,t in enumerate(snapshot['session_evidence'])}
        if order[tid] <= order[cursor]:
            return
    if kind == 'NEW_INQUIRY':
        note = {}
    merged = dict(open_question=note.get('open_question'),
                  steps=list(note.get('steps', ())),
                  child_idea_turn_ids=list(note.get('child_idea_turn_ids', ())),
                  parent_contribution_turn_ids=list(note.get('parent_contribution_turn_ids', ())))
    field = 'child_idea_turn_ids' if turn['speaker'] == 'CHILD' else 'parent_contribution_turn_ids'
    merged[field] = list(dict.fromkeys([*merged[field], tid]))[-3:]
    if kind in ('CHILD_QUESTION', 'PARENT_QUESTION', 'NEW_INQUIRY'):
        merged['open_question'] = dict(question=words[:200], evidence_turn_ids=[tid])
    elif kind == 'RESOLVED':
        merged['open_question'] = None
    if kind not in ('PARENT_QUESTION', 'RESOLVED'):
        step = dict(kind=kind, summary=words[:140], evidence_turn_ids=[tid], tentative=False)
        merged['steps'] = [s for s in merged['steps'] if s['evidence_turn_ids'] != [tid]][-3:] + [step]
    reasoner.inquiry_update, reasoner.inquiry_update_issue = _validated_inquiry_update(
        merged, {**snapshot, 'live_ledger': True})
