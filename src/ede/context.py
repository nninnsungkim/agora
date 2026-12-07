"""One evidence-preserving input for the live coach, independent of note apps.

Runtime state remains authoritative. This projection performs no retrieval or
persistence, and deliberately retains every final turn. Ongoing context access
uses onboarding consent, not an approval flag on each record.
"""
from collections import Counter
from copy import deepcopy
import re
from .transcript_evidence import transcript_evidence
from .state import participation_active


TURN_FIELDS = (
    'turn_id', 'transcript_version', 'transcript_status', 'speaker', 'speaker_id',
    'role_source', 'text', 'start_ms', 'end_ms', 'source', 'input_kind',
    'asr_confidence', 'speaker_confidence', 'timing_source', 'overlap_ms',
    'overlap_with_turn_id',
)

# Source ranking only: keep actual Korean words and their speaker attribution intact.
_CONTENT_TERM = re.compile(r'[a-z]{3,}|[가-힣]{2,}|\d+')
_KOREAN_CASE_ENDINGS = ('에서는', '으로는', '에서', '으로', '에는', '처럼', '에게', '은', '는', '이', '가', '을', '를', '에', '와', '과')


def _evidence_terms(text):
    terms = set()
    for word in _CONTENT_TERM.findall(text.casefold()):
        terms.add(word)
        if '가' <= word[0] <= '힣':
            for suffix in _KOREAN_CASE_ENDINGS:
                if len(word) >= len(suffix) + 2 and word.endswith(suffix):
                    terms.add(word[:-len(suffix)])
                    break
    return terms


def historical_terms(text):
    words = set(re.findall(r'\b[^\W\d_]{4,}\b', text.casefold())) - {
        'what','that','this','think','with','from','have','were','when','they','want','could','would','about','your','there'}
    return {word[:-1] if len(word)>4 and word.endswith('s') and not word.endswith(('ss','us','is')) else word
            for word in words}


def _visible_history(context, snapshot):
    """Narrow the already-pinned records on a project turn or confirmed change, without fetching more."""
    from .contracts import reliable_turn
    latest = snapshot.get('latest_turn')
    boundary = snapshot.get('discussion_boundary')
    if not (latest and (boundary or snapshot.get('project_context'))
            and reliable_turn(latest, soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial', False))):
        return
    query = historical_terms(latest['text'])
    records = context['family_context']
    project_terms = set().union(*(historical_terms(r['text']) for r in records if r.get('project_step')))
    keep_steps = len(query & project_terms) >= 2
    kept = [r for r in records if r['record_kind']=='PARENT_PHILOSOPHY' or
            (keep_steps if r.get('project_step') else len(query & historical_terms(r['text']))>=2)]
    ids = {r['record_id'] for r in kept}
    if boundary:
        context['topic_links'] = {key:[r for r in rows if len(query & historical_terms(r['text']))>=2]
                                 for key,rows in context.get('topic_links',{}).items()}
    ids.update(r['source_id'] for part in ('child_brief','topic_links')
               for rows in context.get(part,{}).values() if isinstance(rows,list) for r in rows)
    context['family_context'] = kept
    context['context_source_manifest'] = [entry for entry in context['context_source_manifest']
                                          if entry['context_source_id'] in ids]
    refs = {r['source_id'] for entry in context['context_source_manifest'] for r in entry['source_refs']}
    context['historical_evidence'] = [row for row in context['historical_evidence'] if row['id'] in refs]
CONTEXT_FIELDS = (
    'session_id', 'state_version', 'active_topic', 'now_ms', 'context_note', 'conversation_mode',
    'controls', 'interaction_context', 'parent_voice', 'knowledge_context',
    'research_status', 'active_guidance', 'guidance_history', 'speaker_hypotheses',
    'learning_revision', 'delivery_policy',
)


def pending_learning_followup(snapshot):
    """Select one evidenced, unrecorded follow-up for the existing coach.

    Eligibility is temporal/source eligibility, not proof of adoption or learning.
    Keep the first response visible even after more conversation accumulates.
    This is request context, never an automatic observation or a new model job.
    """
    from .contracts import reliable_turn
    from .learning import inquiry_cutoff
    controls = snapshot.get('controls', {})
    if not participation_active(controls):
        return None
    displays = {row['display_id']:row for row in snapshot.get('display_history', [])}
    records = sorted(snapshot.get('learning_history', []), key=lambda r:r['created_at_ms'])
    for record in records:
        if record.get('invalidated') or any(review.get('child_response_turn_ids')
                                           for review in record.get('reviews', [])):
            continue
        display = displays.get(record.get('display_id'))
        if not display or display.get('invalidated') or display.get('rendered_at_ms') is None:
            continue
        seen = set(record.get('_seen_turn_ids', []))
        cutoff = inquiry_cutoff(record, snapshot)
        later = sorted((turn for turn in snapshot.get('session_evidence', [])
            if turn['turn_id'] not in seen and turn['start_ms'] >= record['created_at_ms'] and
            (cutoff is None or turn['start_ms'] < cutoff) and
            reliable_turn(turn, soniox_trial=controls.get('soniox_native_confidence_trial', False))),
            key=lambda t:(t['start_ms'],t['end_ms']))
        children = [turn for turn in later if turn['speaker']=='CHILD']
        if not children:
            continue
        parents = [turn for turn in later if turn['speaker']=='PARENT' and
                   turn['start_ms'] >= display['rendered_at_ms']]
        def bounded_ids(turns):
            return list(dict.fromkeys(turn['turn_id'] for turn in turns[:2]+turns[-2:]))
        return dict(opportunity_id=record['opportunity_id'], display_id=record['display_id'],
            rendered_at_ms=display['rendered_at_ms'],
            later_parent_turn_ids=bounded_ids(parents), later_child_turn_ids=bounded_ids(children),
            candidate_evidence_only=True)
    return None


def coaching_context(snapshot, *, compact=False):
    """Remove duplicate representations and transport detail, never raw evidence.

Turn timing/overlap, attribution uncertainty, previous advice and delivery status
remain available. Output is validated against the original full state snapshot.
"""
    def turn(value):
        row = {key: deepcopy(value[key]) for key in TURN_FIELDS if key in value}
        row['transcription_evidence'] = transcript_evidence(value,
            soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial', False))
        return row

    context = {key: deepcopy(snapshot[key]) for key in CONTEXT_FIELDS if key in snapshot}
    if context.get('active_guidance'):
        context['active_guidance'].pop('delivery_timing', None)
    # Starting material is not transcript evidence or a remembered child fact.
    if snapshot.get('session_brief'):
        context['session_brief'] = deepcopy(snapshot['session_brief'])
        if context['session_brief'].get('origin') in (
                'SOURCE_ADAPTED_GUIDE', 'SOURCE_INSPIRED_GUIDE', 'TIMELY_PUBLIC_TOPIC'):
            # Display attribution is useful to the parent. A link by itself
            # supplies neither verified knowledge nor conversation evidence.
            context['session_brief'].pop('source', None)
    context['context_version'] = 'coaching.context.v3'
    from .learning import public_learning_history
    context['learning_history'] = public_learning_history(snapshot.get('learning_history',[]))
    # Delivery history is evidence of what was offered, not a backlog of work
    # the family owes the coach. Retired messages remain available for avoiding
    # repetition and checking uptake, with their actual lifecycle intact.
    active_id=(snapshot.get('active_guidance') or {}).get('display_id')
    stack_ids = set()
    if 'guidance_stack' in snapshot:
        context['guidance_stack'] = [{
            key: deepcopy(point[key]) for key in
            ('display_id', 'guidance', 'reviewed_through_ms', 'card_context') if key in point
        } for point in snapshot['guidance_stack']]
        stack_ids = {point['display_id'] for point in context['guidance_stack']}
    displays={r['display_id']:r for r in snapshot.get('display_history',[])}
    def display_state(display_id):
        record=displays.get(display_id)
        if not record: return 'ACTIVE' if display_id and display_id==active_id else 'UNKNOWN' if display_id else 'NOT_ISSUED'
        if record.get('invalidated'): return 'INVALIDATED'
        if display_id in stack_ids: return 'ACTIVE'
        if record.get('retired_at_ms') is not None: return 'RETIRED'
        return 'ACTIVE' if display_id==active_id else 'NOT_ACTIVE'
    for record in context.get('guidance_history',[]):
        record['display_state']=display_state(record['display_id'])
        source=displays.get(record['display_id'],{})
        for key in ('retired_at_ms','retirement_reason'):
            if key in source: record[key]=deepcopy(source[key])
    for record in context['learning_history']:
        record['reviews'] = record['reviews'][-4:]
        record['display_state']=display_state(record.get('display_id'))
    context['session_evidence'] = [turn(value) for value in snapshot['session_evidence']]
    context['latest_turn'] = turn(snapshot['latest_turn']) if snapshot.get('latest_turn') else None
    if 'prepared_opportunities' in snapshot:
        context['prepared_opportunities'] = deepcopy(snapshot['prepared_opportunities'])
    permitted=snapshot.get('controls', {}).get('context_consent_active') is True
    for key,default in (('family_context',[]),('family_context_version',None),('context_source_manifest',[]),('historical_evidence',[])):
        context[key]=deepcopy(snapshot.get(key,default)) if permitted else default
    if permitted and snapshot.get('child_brief'):
        context['child_brief']=deepcopy(snapshot['child_brief'])
        context['topic_links']=deepcopy(snapshot.get('topic_links',{}))
    if permitted and snapshot.get('project_context') and not snapshot.get('discussion_boundary'):
        # Project notes orient the coach. They are not evidence of what was said in this session.
        context['project_context'] = deepcopy(snapshot['project_context'])
    if permitted:
        _visible_history(context, snapshot)
    return _compact_context(context) if compact else context


def coaching_request_context(snapshot, *, compact=False, lookup_enabled=False):
    """Model-facing projection; full evidence/state remains authoritative.

    Keep attribution evidence and per-turn uncertainty, without asking the
    educational model to interpret capture diagnostics. No text is summarized.
    Lookup connectivity is server-owned, separate from temporary broker limits.
    """
    context = coaching_context(snapshot, compact=compact)
    from .discussion_scope import inquiry_context, session_topic_hint
    boundary_id = (snapshot.get('discussion_boundary') or {}).get('turn_id')
    brief = context.get('session_brief') or {}
    # The live model sees only the current prepared steps. The ordinary snapshot
    # above still preserves the exact parent-reviewed starting plan.
    brief.pop('inquiry_routes', None)
    # Parent-facing readings do not authorize an uncited live fact claim.
    # The existing knowledge context and Governor handle sources used in guidance.
    brief.pop('background_facts', None)
    brief.pop('parent_briefing', None)
    topic = session_topic_hint(brief, context.get('active_topic'), after_pivot=boundary_id is not None)
    open_question = (context.get('interaction_context') or {}).get('open_question')
    if brief and isinstance(open_question, dict) and open_question.get('evidence_turn_ids'):
        # The existing working note anchors this question to actual speech.
        # Keep the optional opener available for references such as "that one".
        context.pop('active_topic', None)
        for key in ('session_guide', 'parent_brief', 'investigation'):
            brief.pop(key, None)
    elif topic:
        context['active_topic'] = topic
    elif boundary_id is not None:
        context.pop('active_topic', None)
    if boundary_id is not None and brief:
        # Preserve what the parent asked for at launch, but retire the example,
        # guide and candidate investigations built for the abandoned question.
        intent = {key: brief[key] for key in ('parent_request', 'original_parent_request') if brief.get(key)}
        preferences = brief.get('plan_preferences') or {}
        if preferences.get('coaching_weights'):
            intent['plan_preferences'] = {'coaching_weights': preferences['coaching_weights']}
        if intent:
            context['session_brief'] = {**intent, 'evidence_status': 'PARENT_INTENT_AT_SESSION_START'}
        else:
            context.pop('session_brief')
    if 'guidance_stack' in context:
        if not boundary_id and snapshot.get('inquiry_routes'):
            context['inquiry_routes'] = deepcopy(snapshot['inquiry_routes'])
        # The legacy single-card projection identifies the newest delivery only.
        # The whole live stack supplies the current pedagogical alternatives.
        context.pop('active_guidance', None)
        context.pop('active_display_id', None)
        # The same premise can support distinct follow-ups. Compare a new
        # utterance with the thinking this particular point invited.
        opportunities = {row['display_id']: row for row in context['learning_history']
                         if row.get('display_id') and row.get('plan') and not row.get('invalidated')}
        for point in context['guidance_stack']:
            opportunity = opportunities.get(point['display_id'])
            if opportunity:
                if action := opportunity['plan'].get('intended_child_action'):
                    point['intended_child_action'] = action
                if opportunity.get('opportunity_id'):
                    point['opportunity_id'] = opportunity['opportunity_id']
    followup = pending_learning_followup(snapshot)
    if followup is not None:
        context['learning_followup_work'] = followup
    policy = snapshot.get('delivery_policy') or {}
    if policy.get('fresh_contribution_required') or policy.get('cadence_is_target'):
        turns = _inquiry_turns(context['session_evidence'], boundary_id)
        eligible = [turn for turn in turns if _eligible_inquiry_turn(turn)]
        stack_active = 'guidance_stack' in context and participation_active(snapshot['controls'])
        note = context.get('interaction_context') if stack_active else None
        focus = _current_inquiry_evidence(turns, eligible, boundary_id, note)
        context['current_inquiry_evidence'] = focus
        if stack_active:
            earlier_child, earlier_parent = _earlier_evidence(turns, eligible, focus)
            if earlier_child:
                context['earlier_child_evidence'] = earlier_child
            if earlier_parent:
                focus['earlier_related_parent_turn_ids'] = earlier_parent
            ineligible = [turn['turn_id'] for turn in turns[-6:] if not _eligible_inquiry_turn(turn)]
            if ineligible:
                focus['recent_uncitable_turn_ids'] = ineligible
        context['inquiry_context'] = inquiry_context(snapshot, boundary_turn_id=boundary_id,
            through_turn_id=(snapshot.get('latest_turn') or {}).get('turn_id'))
    active=snapshot.get('active_guidance')
    if active and 'guidance_stack' not in context:
        intent=next((r.get('plan') for r in reversed(snapshot.get('learning_history',[]))
            if r.get('display_id')==active['display_id'] and not r.get('invalidated')),None)
        if intent:
            # Make the incumbent's purpose available at the comparison point,
            # not only as one of several historical plans. This is stored intent,
            # never an assertion that the parent read it or the child learned it.
            context.setdefault('active_guidance',{})['learning_intent']=deepcopy(intent)
    knowledge = context.get('knowledge_context') or {}
    knowledge['lookup_enabled'] = bool(lookup_enabled and snapshot.get('workspace_lookup_enabled') is not False)
    if knowledge['lookup_enabled'] and snapshot.get('workspace_lookup_enabled'):
        knowledge['independent_parent_reference'] = True
        if snapshot.get('language') == 'ko':
            knowledge['query_language'] = 'Write the public lookup question in English. The source-backed answer is returned in Korean.'
    context['knowledge_context'] = knowledge
    if compact:
        speakers = context.get('speaker_hypotheses')
        if isinstance(speakers, dict):
            for key in ('mode', 'calibration', 'retention', 'segmentation', 'overlap_detection'):
                speakers.pop(key, None)
            for profile in speakers.get('profiles', []):
                profile.pop('voiced_frames', None)
        voice = context.get('parent_voice')
        if isinstance(voice, dict):
            for key in ('wording_stats', 'retention', 'usage_boundary'):
                voice.pop(key, None)
    return context


def _inquiry_turns(turns, boundary_id):
    start = 0 if boundary_id is None else next(
        (index for index, turn in enumerate(turns) if turn['turn_id'] == boundary_id), len(turns))
    return turns[start:]


FULL_EVIDENCE_TURNS = 48
RECENT_EVIDENCE_TURNS = 24


def generation_evidence_window(context):
    """Select verbatim turns for a paced stack generation; retain every named source.

    The latest exchange and earlier cited material can belong to different parts
    of the session. Report gaps so juxtaposition cannot imply a conversation
    sequence. Dependencies take precedence over the recent-window size.
    """
    from .references import referenced_turn_ids
    turns = context['session_evidence']
    boundary = (context.get('latest_discussion_change') or {}).get('turn_id')
    if ('guidance_stack' not in context or 'current_inquiry_evidence' not in context
            or not participation_active(context.get('controls', {}))
            or (len(turns) <= FULL_EVIDENCE_TURNS and not boundary)
            or any(t.get('speaker') is None or (t.get('role_source') in ('UNASSIGNED', 'PROVIDER')
                    and t['speaker'] in ('OTHER', 'UNKNOWN')) for t in turns)):
        return context
    current = _inquiry_turns(turns, boundary)
    recent = current[-RECENT_EVIDENCE_TURNS:] if len(current) > FULL_EVIDENCE_TURNS else current
    keep = {t['turn_id'] for t in recent}
    for field, item in context.items():
        if field != 'session_evidence':
            keep.update(referenced_turn_ids(item, field))
    # An overlap may itself refer to another overlapping utterance.
    by_id = {t['turn_id']: t for t in turns}
    pending = list(keep.intersection(by_id))
    while pending:
        overlap = by_id[pending.pop()].get('overlap_with_turn_id')
        if overlap in by_id and overlap not in keep:
            keep.add(overlap)
            pending.append(overlap)

    retained, spans = [], []
    for index, turn in enumerate(turns):
        if turn['turn_id'] not in keep:
            continue
        retained.append(turn)
        if not index or turns[index - 1]['turn_id'] not in keep:
            spans.append(dict(first_turn_id=turn['turn_id'], last_turn_id=turn['turn_id']))
        else:
            spans[-1]['last_turn_id'] = turn['turn_id']
    if len(retained) == len(turns):
        return context
    return {**context, 'session_evidence':retained, 'evidence_window':dict(
        confirmed_turns=len(turns), supplied_turns=len(retained), continuous_spans=spans,
        current_scope_start_turn_id=boundary)}


def supplied_evidence_snapshot(snapshot, supplied_ids):
    """Validate against originals the model could see, preserving gaps between exchanges."""
    if supplied_ids is None:
        return snapshot
    rows = []
    for turn in snapshot['session_evidence']:
        if turn['turn_id'] in supplied_ids:
            rows.append(turn)
        elif not rows or rows[-1]['turn_id'] is not None:
            # A barrier prevents an omitted speaker or turn from manufacturing
            # a continuous parent/child exchange in the validation projection.
            rows.append(dict(turn_id=None, speaker=None, transcript_status='NOT_SUPPLIED', text='',
                             start_ms=turn['start_ms'], end_ms=turn['end_ms']))
    return {**snapshot, 'session_evidence':rows}


def _eligible_inquiry_turn(turn):
    return (turn['transcript_status'] in ('FINAL', 'CORRECTED')
            and turn['speaker'] in ('PARENT', 'CHILD')
            and turn['transcription_evidence']['eligible'])


def _current_inquiry_evidence(turns, eligible, boundary_id, note=None):
    """Point to what the family said and what arrived after the working note."""
    focus = dict(
        confirmed_scope_start_turn_id=boundary_id,
        recent_child_turn_ids=[turn['turn_id'] for turn in eligible if turn['speaker'] == 'CHILD'][-4:],
        recent_parent_turn_ids=[turn['turn_id'] for turn in eligible if turn['speaker'] == 'PARENT'][-3:],
    )
    if not note:
        return focus
    anchor = note.get('reviewed_through_turn_id')
    # A reliable earlier question can remain open even when an unassigned
    # voice supplies the last turn in the reviewed prefix. Use that turn as
    # a cursor only; it does not become citable evidence.
    positions = {turn['turn_id']: i for i, turn in enumerate(turns)}
    through = positions.get(anchor)
    if through is None:
        return focus
    covered = {turn['turn_id']: turn['speaker'] for turn in eligible if positions[turn['turn_id']] <= through}
    question_ids = (note.get('open_question') or {}).get('evidence_turn_ids', [])
    if question_ids and all(tid in covered for tid in question_ids):
        focus['open_question_evidence_turn_ids'] = question_ids
    for field, speaker, output in (
            ('child_idea_turn_ids', 'CHILD', 'child_ideas_noted_turn_ids'),
            ('parent_contribution_turn_ids', 'PARENT', 'parent_contributions_noted_turn_ids')):
        matches = [tid for tid in note.get(field, []) if covered.get(tid) == speaker]
        if matches:
            focus[output] = matches
    focus['working_note_reviewed_through_turn_id'] = anchor
    focus['working_note_status'] = 'MODEL_INTERPRETATION_OF_CITED_TURNS'
    focus['confirmed_since_working_note_turn_ids'] = [
        turn['turn_id'] for turn in eligible if positions[turn['turn_id']] > through][-6:]
    return focus


def _earlier_evidence(turns, family, focus):
    """Point to earlier evidence without assigning a belief or interpreting an exchange."""
    recent = family[-6:]
    older = [turn for turn in family[:-6] if turn['speaker'] == 'CHILD']
    if len(family) <= 6:
        return [], []

    words_by_id = {turn['turn_id']: _evidence_terms(turn['text']) for turn in family}
    seeds = [turn['turn_id'] for turn in recent] + focus.get('open_question_evidence_turn_ids', [])
    query = set().union(*(words_by_id[tid] for tid in seeds))
    counts = Counter(term for words in words_by_id.values() for term in words)

    def rank(turn):
        words = words_by_id[turn['turn_id']]
        shared = sum(1 / counts[word] for word in sorted(words & query))
        return shared, min(len(words), 16)

    highlighted = set(focus['recent_parent_turn_ids'] + focus.get('parent_contributions_noted_turn_ids', []))
    related_parents = [turn for turn in family[:-6] if turn['speaker'] == 'PARENT'
                       and turn['turn_id'] not in highlighted and words_by_id[turn['turn_id']] & query]
    parent_ids = [turn['turn_id'] for turn in sorted(reversed(related_parents), key=rank, reverse=True)[:2]]
    previous_turns = {turn['turn_id']: previous for previous, turn in zip(turns, turns[1:])}
    # Cover different parts of the conversation. Within each third, earlier
    # words sharing a distinctive term get priority; vocabulary is not a gate.
    selected = []
    for band in range(3):
        group = older[band * len(older) // 3:(band + 1) * len(older) // 3]
        if not group:
            continue

        turn = max(group, key=rank)
        text = turn['text']
        excerpt = text if len(text) <= 260 else text[:260].rsplit(' ', 1)[0] + '…'
        point = dict(turn_id=turn['turn_id'], speaker_id=turn.get('speaker_id'), excerpt=excerpt)
        previous = previous_turns.get(turn['turn_id'])
        if (previous and previous['speaker'] == 'PARENT' and _eligible_inquiry_turn(previous)
                and previous['end_ms'] <= turn['start_ms']):
            point['preceding_parent_turn_id'] = previous['turn_id']
        selected.append(point)
    return selected, parent_ids


def _compact_context(context):
    """Reference repeated data without changing the authoritative snapshot.

    Metadata indexes refer to ``turn_metadata``; latest_turn_id and
    active_display_id refer to the transcript and guidance history respectively.
    Unmatched/partial latest turns and unique active-card fields stay explicit.
    The transcript is first and append-only between corrections, so clock or
    delivery changes do not discard its stable serialized prefix.
    """
    turns = context['session_evidence']
    by_id = {turn['turn_id']: turn for turn in turns}
    latest = context.pop('latest_turn')
    context['latest_turn_id'] = latest['turn_id'] if latest else None
    if latest is not None and latest != by_id.get(latest['turn_id']):
        context['latest_turn'] = latest

    voice = context.get('parent_voice')
    if voice:
        for example in voice.get('examples', []):
            source = by_id.get(example.get('turn_id'))
            if source is None or not isinstance(example.get('text'), str):
                continue
            normalized = ' '.join(source['text'].split())
            text = example['text']
            if text == normalized:
                del example['text']
            elif text.endswith('…') and normalized.startswith(text[:-1]):
                # The bounded style excerpt is this many normalized characters
                # followed by an ellipsis. Full wording stays in the transcript.
                example['text_span_chars'] = len(text) - 1
                del example['text']

    history = {row['display_id']: row for row in context.get('guidance_history', [])}
    active = context.pop('active_guidance', None)
    context['active_display_id'] = active.get('display_id') if active else None
    if active:
        previous = history.get(active.get('display_id'), {})
        unique = {key: value for key, value in active.items()
                  if key != 'display_id' and (key not in previous or previous[key] != value)}
        if unique:
            context['active_guidance'] = unique

    # Keep the existing six-opportunity/four-review bound. A display reference
    # replaces support only when it is the exact same text, never a distinct
    # explanation of the intended educational contribution.
    context['learning_history'] = context['learning_history'][-6:]
    for record in context['learning_history']:
        display = history.get(record.get('display_id'))
        plan = record.get('plan')
        if display and plan and plan.get('support') == (display.get('guidance') or {}).get('message'):
            del plan['support']
            plan['support_display_id'] = display['display_id']

    metadata = []
    def compact_turn(turn):
        # Role, role_source, confidence (including null), timing/overlap and
        # eligibility reasons remain local to each turn. Only transport facts
        # are shared, with missing properties distinct from explicit null.
        facts = {key: turn.pop(key) for key in ('source', 'input_kind', 'timing_source') if key in turn}
        if facts not in metadata:
            metadata.append(facts)
        turn['metadata_index'] = metadata.index(facts)
    for turn in turns:
        compact_turn(turn)
    if context.get('latest_turn') is not None:
        compact_turn(context['latest_turn'])
    context['turn_metadata'] = metadata

    leading = ('context_version', 'session_id', 'active_topic', 'context_note',
               'conversation_mode', 'session_evidence', 'turn_metadata')
    trailing = ('latest_turn_id', 'latest_turn', 'state_version', 'learning_revision', 'now_ms', 'controls')
    ordered = {key: context[key] for key in leading if key in context}
    ordered.update((key, value) for key, value in context.items() if key not in leading + trailing)
    ordered.update((key, context[key]) for key in trailing if key in context)
    return ordered
