"""Read-only projections for the parent workspace. Call under the engine lock."""
from itertools import islice
import re

from .ede.contracts import reliable_turn
from .ede.prepared_cards import remaining_investigations
from .ede.state import participation_active
from .ede.web_search import public_citation


def knowledge_for_card(engine, card, now_ms):
    """Citations belong to one approved wording. Enrich only with a matching current source."""
    if (not participation_active(engine.state.controls) or not card or not card.get('guidance')
            or card.get('invalidated') or card.get('retired_at_ms') is not None
            or card.get('boundary_support') or card.get('delivery_status') in ('INVALIDATED', 'EXPIRED')):
        return []
    context = engine.state.knowledge_context
    result = []
    for source in card.get('knowledge_sources', ()):
        if not public_citation(source.get('url')) or not source.get('source_id'):
            continue
        text = ''
        if (card.get('delivery_status') != 'ISSUED' and context.get('status') == 'AVAILABLE'
                and context.get('review_status') in ('SOURCE_CHECKED_BY_AGENT', 'PROVIDER_CITED_SOURCE')
                and context.get('retrieved_at_ms', 0) <= card.get('issued_at_ms', 0)
                and now_ms < context.get('expires_at_ms', float('inf'))):
            note = next((note for note in context.get('notes', ()) if all(
                note.get(key) == source.get(key) for key in ('source_id', 'url', 'title', 'reviewed_on'))), None)
            # One source can appear in results for two different questions.
            # Never attach an excerpt from the later lookup to an older card.
            lookup_ids = context.get('requested_for_turn_ids', ())
            grounded = not lookup_ids or bool(set(lookup_ids).intersection(card['guidance']['evidence_turn_ids']))
            facts = note.get('facts', []) if note and grounded else []
            if len(facts) == 1 and isinstance(facts[0], str):
                text = facts[0]
        result.append(dict(id=source['source_id'], title=source['title'], publisher=source['publisher'],
                           url=source['url'], text=text))
    return result


def _current_turn(engine, turn, role=None):
    state = engine.state
    boundary = engine.discussion_boundary or {}
    floor = boundary.get('start_ms', 0)
    if not turn or turn['start_ms'] < floor or (role and role != turn['speaker']):
        return False
    # Simultaneous speakers can straddle a topic change.
    if boundary and turn['start_ms'] == floor and turn['turn_id'] != boundary['turn_id']:
        first = next((e for e in state.events if e.get('turn_id') == turn['turn_id']), None)
        if not first or first['state_version'] < boundary['state_version']:
            return False
    return reliable_turn(turn, soniox_trial=state.controls.get('soniox_native_confidence_trial', False))


def verified_background(engine, now_ms):
    """Return current, source-linked lookup excerpts, even without a displayed card."""
    state = engine.state
    context = state.knowledge_context
    dependencies = engine.available_lookup_evidence
    if (not state.workspace_lookup_enabled or not participation_active(state.controls)
            or not state.controls.get('context_consent_active') or not dependencies
            or (state.active_card or {}).get('boundary_support')
            or context.get('status') != 'AVAILABLE' or context.get('review_status') not in
            ('SOURCE_CHECKED_BY_AGENT', 'PROVIDER_CITED_SOURCE')
            or not context.get('retrieved_at_ms', 0) <= now_ms < context.get('expires_at_ms', 0)
            or set(context.get('requested_for_turn_ids', ())) != dependencies.keys()
            or not all(_current_turn(engine, state.turns.get(tid)) and state.turns[tid]['transcript_version'] == version
                       for tid, version in dependencies.items())):
        return []
    return [dict(id=source['source_id'], title=source['title'], publisher=source['publisher'],
                 url=source['url'], text=source['facts'][0])
            for source in context.get('notes', ()) if len(source['facts']) == 1
            and 1 <= len(source['facts'][0]) <= 420 and public_citation(source['url'])]


_GENERIC_FOLLOW_UP = {
    'why', 'why not', 'how', 'how come', 'what', 'really', 'what do you think', 'can you show me',
    '왜', '왜요', '왜 그럴까', '어떻게', '정말', '어떻게 생각해', '보여 줄래',
}
_NEW_CLAUSE = re.compile(r'[,–—]\s*(?=(?:why|what|which|how|when|where|who|could|can|does|do|is|are)\b)'
                         r'|(?:말고|됐고|그만하고)\s+', re.I)


def session_plan(brief):
    """The parent's original plan stays available as a reference during the session."""
    from .session_preparation import opening_guide

    opening = opening_guide(brief)
    if not opening:
        return None
    guide = brief.get('session_guide') or {}
    clue = next((route['next'] for route in brief.get('inquiry_routes', ())
                 if route.get('kind') == 'QUESTION' and route.get('next')), None)
    reference = {'original_opening':opening['original_opening']} if opening.get('original_opening') else {}
    if (brief.get('origin') == 'PARENT_TOPIC' and not brief.get('session_guide')):
        options = brief.get('prepared_investigations', ())
        clue = next((row['compare'] for row in options if row.get('compare') and len(row['compare']) <= 220), None)
    return dict(opening=opening['opening'], clue=clue or opening['follow_up'], finish=guide.get('wrap_up'), **reference,
                minutes=guide.get('minutes'), choices=(brief.get('parent_briefing') or {}).get('choices', []))


_QUESTION_FRAMES = (
    ('count', r'^(?:how many|what number of)\b|몇\s*(?:개|명|번)'),
    ('time', r'^(?:when|what (?:time|year|date))\b|언제|몇\s*(?:년|월|시)'),
    ('duration', r'^how long\b|얼마나 오래'),
    ('amount', r'^how much\b|얼마만큼'),
    ('place', r'^(?:where|in what place)\b|어디(?:에서|서)?'),
    ('cause', r'^(?:why|how come|what (?:makes|causes)|what is the reason (?:that|for))\b|'
              r'어째서|왜|무슨 이유로|어떤 이유로|이유(?:가|는)\s*(?:뭐야|뭘까|뭔가요)$'),
    ('method', r'^how (?:does|do|can)\b|어떻게'),
)
_MISMATCH_RISK = re.compile(r"""\b(?:not|never|no|without|except|unless)\b|n['’]t\b|(?:아니|않|없|못\s|안\s)""")
_GRAMMAR = {'a', 'an', 'the', 'do', 'does', 'is', 'are'}
_VERB_INFLECTIONS = {'looks':'look', 'appears':'appear', 'seems':'seem', 'becomes':'become',
                     'changes':'change', 'moves':'move', 'happens':'happen'}


def _faq_signature(question):
    """Normalize interrogative framing while retaining ordered entities, modifiers and quantities."""
    question = question.casefold().replace('’', "'").rstrip(' ?？')
    if _MISMATCH_RISK.search(question):
        return None
    frames = [(kind, match) for kind, pattern in _QUESTION_FRAMES
              if (match := re.search(pattern, question))]
    if len(frames) != 1:
        return None
    kind, frame = frames[0]
    body = question[:frame.start()] + ' ' + question[frame.end():]
    body = re.sub(r'\s+(?:거야|걸까|건가요)\s*$', '', body)
    # Only inflectional variants, with a minimum anchor count. Keep subject
    # and object order, so exchanging two participants changes the signature.
    anchors = []
    for word in re.findall(r"[a-z]+(?:'[a-z]+)?|[가-힣]+|\d+(?:\.\d+)?", body):
        if word in _GRAMMAR:
            continue
        if anchors:
            word = _VERB_INFLECTIONS.get(word, word)
        anchors.append(word)
    if len(anchors) < 2 or not any(re.search('[a-z가-힣]', token) for token in anchors):
        return None
    return kind, tuple(anchors)


def _faq_readings(brief, question):
    from .ede.prepared_cards import cue_words

    faqs = [faq for option in brief.get('prepared_investigations', ()) for faq in option.get('fact_questions', ())]
    bound = {faq['reading_id'] for faq in faqs}
    exact = {faq['reading_id'] for faq in faqs if cue_words(faq['question'].replace('？', '?')) == cue_words(question)}
    if exact or not faqs:
        return exact, bound
    signature = _faq_signature(question)
    matched = {faq['reading_id'] for faq in faqs if signature and _faq_signature(faq['question']) == signature}
    return matched if len(matched) == 1 else set(), bound


def _reading_for_discussion(engine, routes):
    """Choose the article from a sourced question, even before the next coach response."""
    from .plan_background import plan_facts, preparation_readings
    state = engine.state
    brief = state.session_brief
    retired_at = 0 if routes else max((state.turns[tid]['start_ms']
        for history in state.route_progress.values() if history and history[-1]['stage'] == 'retired'
        for tid in history[-1]['evidence_turn_ids'] if tid in state.turns), default=0)
    # Read the latest actual question in conversation time. An appended correction
    # or a partial result is never allowed to outrank more recent confirmed words.
    questions = (t for t in state.turns.values() if t['start_ms'] >= retired_at and any(q in t['text'] for q in '?？') and
        not any(mark in t['text'] for mark in ('"', '“', '”', '‘')))
    for turn in sorted(questions, key=lambda t: t['start_ms'], reverse=True):
        if not _current_turn(engine, turn):
            continue
        # Use the final question, excluding any old question or discarded premise.
        before_mark = turn['text'].replace('？', '?').rsplit('?', 1)[0]
        question = _NEW_CLAUSE.split(re.split(r'[.?!;\n]', before_mark)[-1])[-1].strip()
        if not question or question.casefold() in _GENERIC_FOLLOW_UP:
            continue
        facts = plan_facts(dict(opening=question), state.language)
        if not engine.discussion_boundary:
            reading_ids, bound = _faq_readings(brief, question)
            facts = [fact for fact in facts if fact['id'] not in bound]
            if reading_ids:
                # Resolve only against the current plan's independently sourced
                # text. The prep model supplied neither the answer nor the URL.
                matched = [fact for fact in preparation_readings(brief, state.language) if fact['id'] in reading_ids]
                facts = matched + [fact for fact in facts if fact['id'] not in reading_ids]
        # A specific, uncovered new question clears the old text even while
        # no new Governor card is available. A new source must stand on its own.
        return [dict(fact, evidence_turn_ids=[turn['turn_id']]) for fact in facts]
    if not routes or engine.discussion_boundary:
        return []
    readings = brief.get('background_facts')
    if readings is None:
        readings = plan_facts(brief, state.language)
    return [dict(fact) for fact in readings if fact.get('text') and fact.get('publisher')
            and public_citation(fact.get('url'))]


def workspace_context(engine, cards, now_ms):
    state = engine.state
    result = dict(flow=[], card_sources={}, session_source=None)
    brief = state.session_brief or {}
    if (state.controls['consent_active'] and not state.controls.get('safety_event')
            and not state.controls.get('child_wants_stop') and not engine.closed
            and (plan := session_plan(brief))):
        from .ede.guidance_stack import opening_material_wording
        from .ede.state import normalize
        if plan['clue'] and normalize(plan['clue']) in opening_material_wording(state):
            plan['clue'] = None
        result['session_plan'] = plan
        if getattr(engine.reasoner, 'fast_live', False):
            plan['has_child_turn'] = any(turn['speaker'] == 'CHILD' and reliable_turn(turn,
                soniox_trial=state.controls.get('soniox_native_confidence_trial', False))
                for turn in state.turns.values())
    has_route_workspace = bool(brief.get('inquiry_routes') and
        (state.stack_enabled or getattr(engine.reasoner, 'attribution_only', False)))
    if has_route_workspace:
        result['inquiry_routes'] = []
    if not participation_active(state.controls) or any(card.get('boundary_support') for card in cards):
        return result
    note = state.interaction_context or {}
    boundary = engine.discussion_boundary or {}
    if (state.stack_enabled and has_route_workspace and not engine.closed and
            state.controls.get('context_consent_active') and brief.get('language', 'en') == state.language):
        from .ede.inquiry_routes import visible_routes
        routes = visible_routes(state)
        result['inquiry_routes'] = routes
        facts = _reading_for_discussion(engine, routes)
        if facts:
            result['plan_facts'] = facts
    # Prefer the claims the coach identified. Until it has a working note,
    # show an attributed quotation, without interpreting a transcript fragment.
    recent = list(islice(reversed(state.turns.values()), 16))
    if state.stack_enabled and not boundary:
        options = remaining_investigations(brief.get('prepared_investigations', ()),
            state.turns.values(), state.display_history, soniox_trial=state.controls.get('soniox_native_confidence_trial', False))
        result['plan_routes'] = [dict(id=option['id'], title=option.get('title'), approach=option.get('approach'),
            question=option.get('compare') or option.get('move'), explanation=option.get('distinction'),
            when=option.get('when_to_use'), skip=option.get('skip_when'),
            hint=option.get('small_hint'), extension=option.get('extension'))
            for option in options if option.get('compare') or option.get('move')]
    for role, pointers in [('CHILD', 'child_idea_turn_ids'), ('PARENT', 'parent_contribution_turn_ids')]:
        cited = [state.turns.get(tid) for tid in note.get(pointers, ())]
        turn = max((t for t in cited if _current_turn(engine, t, role)), key=lambda t: t['start_ms'], default=None)
        if turn is None:
            turn = max((t for t in recent if _current_turn(engine, t, role)), key=lambda t: t['start_ms'], default=None)
        if turn:
            label = {'CHILD': '아이', 'PARENT': '부모'}[role] if state.language == 'ko' else role.title()
            result['flow'].append(dict(id=turn['turn_id'], label=label,
                                       text=turn['text'], at_ms=turn['start_ms'], evidence_turn_ids=[turn['turn_id']]))
    result['flow'].sort(key=lambda item: item['at_ms'])
    question = note.get('open_question') or {}
    text = question.get('question') or note.get('summary')
    ids = question.get('evidence_turn_ids') or note.get('evidence_turn_ids')
    if text and ids and all(_current_turn(engine, state.turns.get(tid)) for tid in ids):
        anchor = state.turns.get(note.get('reviewed_through_turn_id'))
        through = max(state.turns[tid]['end_ms'] for tid in ids)
        if anchor:
            through = max(anchor['end_ms'], through)
        kind = 'Open question' if question else 'Coach’s observation'
        if state.language == 'ko':
            kind = '함께 생각할 질문' if question else '코치의 관찰'
        stamp = f'{through // 60_000}:{through // 1000 % 60:02d}'
        result['flow'].append(dict(id='inquiry', label=f'{kind} · {stamp}', text=text, at_ms=through,
                                   kind='OPEN_QUESTION' if question else 'OBSERVATION',
                                   evidence_turn_ids=list(ids)))
    sources = verified_background(engine, now_ms)
    if sources:
        result['lookup_sources'] = sources
    for card in cards:
        for wording in (card, card.get('previous_wording')):
            if wording and wording.get('display_id'):
                sources = knowledge_for_card(engine, wording, now_ms)
                if sources:
                    result['card_sources'][wording['display_id']] = sources
    source = brief.get('source') or {}
    if (not boundary and brief.get('origin') in ('SOURCE_INSPIRED_GUIDE', 'SOURCE_ADAPTED_GUIDE', 'TIMELY_PUBLIC_TOPIC')
            and public_citation(source.get('url')) and source.get('title') and source.get('publisher')):
        # An original activity is a related source, never proof of a factual
        # claim. Only public news starters carry a publisher-reported fact.
        fact = brief.get('source_fact', '') if brief['origin'] == 'TIMELY_PUBLIC_TOPIC' else ''
        result['session_source'] = dict(id=source['url'], title=source['title'], text=fact,
                                        url=source['url'], publisher=source['publisher'])
    return result
