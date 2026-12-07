"""Authored branches for selected sessions; the Reasoner handles other ideas."""
import re

from .contracts import reliable_turn


MOON_ROUTE = {
    'title': 'A route on the Moon',
    'educational_opportunity': 'Choose a piece of evidence that would help you decide between routes, or invent a different route.',
    'opening': 'A Moon explorer can take a short route through lots of craters or a longer, flatter route. Which would you choose?',
    'session_guide': {
        'minutes': 10, 'materials': [],
        'explore': 'Ask why each route might win. Let the child add a third option or decide what to measure. Offer a new condition if the choice starts to feel obvious.',
        'wrap_up': 'Ask which piece of evidence would make each of you switch routes.',
    },
    'prepared_investigations': [
        dict(id='moon-route-speed', distinction='A shorter distance may take longer at a lower speed.',
             move='Suppose the rover has to slow down at every crater. What would you measure to tell which route is faster?',
             skip_when='The child is already accounting for slowing down, obstacles, or time spent at craters.'),
        dict(id='moon-route-scout', distinction='A scout is useful when its observation can change the route decision.',
             move='The scout can send back one photo. What should it photograph to help you pick a route?',
             skip_when='The child has already said what the scout should look for.'),
        dict(id='moon-route-reserve', distinction='A safer surface can come with a smaller battery reserve.',
             move='Suppose the flatter route leaves just enough battery to get home. How much spare charge would make you comfortable choosing it?',
             skip_when='The child has already considered battery capacity or a reserve for delays.'),
    ],
}

SCHOOLYARD_SHADE = {
    'title': 'One shady spot at school',
    'educational_opportunity': 'Try a shelter idea with two groups of children and change it if somebody still misses out.',
    'opening': 'The school can put up one shade shelter. Where would you put it so it helps the most kids?',
    'session_guide': {
        'minutes': 10, 'materials': [],
        'explore': 'Let the child picture their own schoolyard. See where their idea works, then try it on a busy lunch break.',
        'wrap_up': 'Let the child say which part of their idea they would keep and what they would try next.',
    },
    'prepared_investigations': [
        dict(id='school-shade-wheels', distinction='A movable shelter can serve different places, but two groups may need it at the same time.',
             move='Picture lunch on a hot day. The kids by the swings and the kids eating outside both need shade at the same time. Where would your shelter go first? You could sketch it and see who is still in the sun.',
             skip_when='The family is already considering groups needing shade at the same time.'),
        dict(id='school-shade-shared', distinction='A shared location helps only if both groups can reach it during the time they have.',
             move='Try your middle spot with a kid who only has five minutes left at recess. Mark where they start. Does your spot still work for them, or would you change where the group meets?',
             skip_when='The family has already compared how far people need to walk or how much time they have.'),
    ],
}

# Bundled lessons use the same declarative meaning units as generated preparations.
# Older saved copies can recover these cues only for the identical authored move.
def _authored(plan, scope, specs):
    for route, (units, covered) in zip(plan['prepared_investigations'], specs, strict=True):
        route.update(scope_units=scope, possibilities=[dict(
            units=units, question=route['move'], already=covered)])


_authored(MOON_ROUTE, [['moon', 'lunar', 'rover', 'craters', 'crater'],
                       ['route', 'routes', 'path', 'paths', 'craters', 'crater']], [
    ([['short route', 'shorter route', 'short path', 'short way', 'shorter path'],
      ['faster', 'quicker', 'fastest']], ['slow down', 'time each', 'time both', 'speed through']),
    ([['send', 'use'], ['rover', 'smaller rover', 'small rover', 'little rover', 'scout', 'drone'], ['ahead', 'first', 'to scout']],
     ['photo', 'picture', 'image', 'photograph', 'scan the terrain']),
    ([['longer route', 'flatter route', 'long path', 'flatter path'], ['safer', 'safest']],
     ['battery', 'charge', 'reserve', 'power runs out']),
])
_authored(SCHOOLYARD_SHADE, [['school', 'schoolyard', 'recess', 'swings', 'playground', 'field', 'benches', 'lunch'],
                              ['shade', 'shady', 'shelter', 'canopy']], [
    ([['put', 'give', 'make'], ['wheels', 'movable', 'moveable']],
     ['at the same time', 'simultaneously', 'at once', 'both need shade']),
    ([['put it', 'meet', 'use the spot'], ['in the middle', 'halfway between them', 'halfway between both groups']],
     ['long to walk', 'how far', 'too far', 'minutes left', 'travel time', 'reach it']),
])
_AUTHORED = {route['id']: route for plan in (MOON_ROUTE, SCHOOLYARD_SHADE)
             for route in plan['prepared_investigations']}


_WITHDRAWAL = re.compile(
    r"\b(?:want to stop|(?:can|could|should) we stop|i'm done|i am done|i give up|"
    r"(?:don't|do not) want to (?:talk|do this|keep going|play)|leave me alone|stop asking)\b", re.I)
_REVISION = re.compile(r"\b(?:no|except|instead|actually|but|forget|wait)\b|(?:아니|잠깐|그만|말고)", re.I)


def active_investigations(brief, language='en'):
    active = []
    for option in (brief or {}).get('prepared_investigations', ()):
        known = _AUTHORED.get(option['id'])
        if (known and 'possibilities' not in option and option.get('move') == known['move']
                and option.get('distinction') == known['distinction']):
            option = {**option, 'scope_units': known['scope_units'], 'possibilities': known['possibilities']}
        if (option.get('resource') or option.get('possibilities') or _specific_phrases(option.get('cue_phrases', ()))) and (
                language != 'ko' or re.search('[가-힣]', option.get('move') or option.get('compare', ''))):
            active.append(option)
    return active


# Complete paraphrases for the two authored shelter actions. An extra reason
# can change a proposal; only these known, equivalent elaborations are folded.
_ACTION_PARAPHRASES = {
    'put wheels on it so we can move it': 'put wheels on it',
    'put it in the middle so both groups can use it': 'put it in the middle',
}
_SUGGESTION = re.compile(r"^((?:maybe )?(?:we could|i could|could we|could i|couldn't we|couldn't i)) "
                         r"(?:just )?((?:try|put|make|give|build|move|use|test|compare|send) .+)$")


def cue_words(text):
    words = ' '.join(re.sub(r'[,!.?]', ' ', text.lower().replace('’', "'")).split())
    suggestion = _SUGGESTION.fullmatch(words)
    if suggestion and not re.search(r'[?!.]\s+\S|["“”]', text):
        frame, action = suggestion.groups()
        # "Couldn't we try ...?" proposes an action. Preserve negation in the
        # action itself, reported speech, conditions and changes of mind.
        return frame.replace("couldn't ", 'could ') + ' ' + _ACTION_PARAPHRASES.get(action, action)
    return words


def _specific_phrases(phrases):
    words = {cue_words(phrase) for phrase in phrases}
    return {phrase for phrase in words if 3 <= len(phrase.split()) <= 8}


def _literal_phrase(words, phrase):
    return f' {phrase} ' in f' {words} '


def _assertion(text):
    return (not any(mark in text for mark in '?"“”？') and
            not _REVISION.search(text) and not _UNCERTAIN.search(text.replace('’', "'")))


def remaining_investigations(options, turns, display_history, *, soniox_trial=False):
    used = {row.get('prepared_investigation_id') for row in display_history if not row.get('invalidated')}
    remaining = [option for option in options if option['id'] not in used]
    covered = {option['id']: _specific_phrases(option.get('covered_phrases', ())) for option in remaining}
    if not any(covered.values()):
        return remaining
    speech = [cue_words(turn['text']) for turn in turns
              if reliable_turn(turn, soniox_trial=soniox_trial)
              and _assertion(turn['text'])]
    return [option for option in remaining if not any(
        _literal_phrase(words, phrase) for phrase in covered[option['id']] for words in speech)]


# Other content words, unexplained qualifications and changed polarity cause
# abstention. The caller can then use the normal Reasoner with the full context.
_FILLER = frozenset("""i i'd i'll we you it the a an our is are be will would must should
    could can think guess probably maybe just so then has to my some
    um uh well okay yeah let's that this on""".split()) | {'나는', '난', '그', '음', '아마', '그냥'}
_UNCERTAIN = re.compile(r"\b(?:not|never|unless|without|except|no|instead|actually|but|wait|"
                        r"said|says|asked|pretend)\b|n['’]t\b|(?:아니|않|안\s|못\s|말고|근데|그런데|라고\s*했)")
_KO_ENDING = re.compile(r'(?:이라고|라고|에서|으로|처럼|에게|들이|들을|은|는|이|가|을|를|에|도|만)$')


def _tokens(text):
    # Aliases in the preparation carry meaning; do not infer semantic similarity
    # from shared letters. Remove a common Korean particle only on longer words.
    tokens = re.findall(r"[a-z0-9]+(?:'[a-z]+)?|[가-힣]+", text.casefold().replace('’', "'"))
    return [(_KO_ENDING.sub('', w) if len(w) >= 3 and re.fullmatch('[가-힣]+', w) else w)
            for w in tokens]


def _matches_units(spoken, groups):
    if not 2 <= len(groups) <= 3:
        return False
    # Keep token order and cover the entire assertion. Never match an embedded
    # clause or the opposite relation solely because its vocabulary overlaps.
    ends = {0}
    for alternatives in groups:
        next_ends = set()
        for alias in alternatives:
            tokens = _tokens(alias)
            if not tokens or all(t in _FILLER for t in tokens):
                continue
            for start in ends:
                for i in range(start, len(spoken)):
                    if spoken[i:i+len(tokens)] == tokens:
                        next_ends.add(i+len(tokens))
                    if spoken[i] not in _FILLER:
                        break
        ends = next_ends
        if not ends:
            return False
    return any(all(t in _FILLER for t in spoken[end:]) for end in ends)


def _contains_proposed_claim(units, spoken):
    # Elaboration between meaning units is allowed. Retain *all* units in
    # order, including the relation and its object. Sharing a noun is insufficient.
    if not 2 <= len(units) <= 3:
        return False
    cursor = 0
    for aliases in units:
        ends = []
        for alias in aliases:
            tokens = _tokens(alias)
            if not tokens:
                continue
            for pos in range(cursor, len(spoken) - len(tokens) + 1):
                if spoken[pos:pos+len(tokens)] == tokens:
                    ends.append(pos + len(tokens))
                    break
        if not ends:
            return False
        cursor = min(ends)
    return True


def _resource_terms(text):
    # Normalize short subject/variable names independently of word order or stance.
    return {word[:-1] if len(word) > 3 and word.endswith('s') and not word.endswith(('ss', 'is', 'us'))
            else word for word in _tokens(text) if word not in _FILLER}


def ready_resources(options, turns, history, *, soniox_trial=False):
    """Only self-contained plan resources may be offered without a child claim."""
    for option in remaining_investigations(options, turns, history, soniox_trial=soniox_trial):
        if not option.get('resource') or not option.get('compare', '').rstrip().endswith(('?', '？')):
            continue
        if any(resource_covered(option, turn, soniox_trial=soniox_trial) for turn in turns):
            continue
        if turns:
            latest = turns[-1]
            words = _resource_terms(latest['text'])
            resource = option['resource']
            anchors = [_resource_terms(term) for term in resource['anchor_terms']]
            focus = [_resource_terms(term) for term in resource['focus_terms']]
            stays_in_scope = any(anchor and anchor <= words and (
                len(anchor) > 1 or any(terms and terms - anchor and terms <= words for terms in focus))
                for anchor in anchors)
            if not reliable_turn(latest, soniox_trial=soniox_trial) or not stays_in_scope:
                continue  # Background preparation arrived after the opening. Check its topic first.
        yield option


def resource_covered(option, turn, *, soniox_trial=False):
    if not reliable_turn(turn, soniox_trial=soniox_trial):
        return False
    text = turn['text']
    if cue_words(text) == cue_words(option['compare']):
        return True
    if re.search(r"\b(?:if|suppose|maybe|could|might|would|should)\b|(?:만약|가령|아마|할 수도)", text, re.I):
        return False
    # Reviewed outcomes can be narrated with extra detail between the events.
    # Recognize the ordered events, not the presence of the material's nouns.
    units = option.get('answer_units')
    if units and turn['speaker'] == 'CHILD' and _assertion(text) and _contains_proposed_claim(units, _tokens(text)):
        return True
    cues = _specific_phrases(option['resource']['already'])
    return _prepared_move_covered(option['compare'], cues, [text])


def reusable_material(options, turns, history, *, soniox_trial=False, for_reasoner=False):
    """Shortlist relevant resources without treating them as conversational evidence."""
    options = [row for row in options if row.get('resource')]
    if not options or not turns or turns[-1]['speaker'] != 'CHILD':
        return []
    child = turns[-1]
    earlier = [row for row in turns[-4:-1]
               if row['speaker'] == 'PARENT' or row.get('speaker_id') == child.get('speaker_id')]
    latest = child['text']
    if (_WITHDRAWAL.search(latest.replace('’', "'")) or any(mark in latest for mark in '"“”')
            or latest.rstrip().endswith(('-', '–', '—'))):
        return []
    from .child_signals import child_signal
    help_requested = child_signal(latest) == 'HELP_REQUEST'
    words = _resource_terms(latest)
    if len(words) < 2 and not (help_requested or for_reasoner):
        return []
    prior_question = earlier[-1] if earlier and earlier[-1]['text'].endswith(('?', '？')) else None
    previous_question_words = _resource_terms(prior_question['text']) if prior_question else set()
    refers_back = re.search(r"\b(?:it|them|that|those|these)\b|(?:그거|저거|이거|그것|그게)", latest, re.I)
    context = _resource_terms(' '.join(row['text'] for row in earlier[-2:]))
    heard = [row['text'] for row in turns]
    shown = [row['guidance']['message'] for row in history if row.get('guidance') and not row.get('invalidated')]
    offers = []
    for option in remaining_investigations(options, turns, history, soniox_trial=soniox_trial):
        resource = option['resource']
        if _prepared_move_covered(option['compare'], resource['already'], heard + shown):
            continue
        anchors = [_resource_terms(term) for term in resource['anchor_terms']]
        focuses = [_resource_terms(term) for term in resource['focus_terms']]
        has_anchor = any(term and term <= words for term in anchors)
        has_focus = any(term and term <= words for term in focuses)
        linked = any(term and term <= context for term in anchors)
        help_matches = help_requested and any(term and term <= previous_question_words for term in focuses)
        matched = has_anchor or linked and (has_focus or help_matches)
        if not matched and not for_reasoner:
            continue
        # A known subject plus a live variable can release directly. Subject-only
        # matches can be offered to the existing Reasoner as optional material.
        anchored_question = any(term and term <= previous_question_words for term in anchors)
        strong = (has_anchor and has_focus or
                  anchored_question and (help_matches or refers_back and has_focus))
        ids = [child['turn_id']]
        if not has_anchor or help_matches and not has_focus:
            sources = [row for row in earlier[-2:] if row is prior_question and help_matches
                       or any(term and term <= _resource_terms(row['text']) for term in anchors)]
            ids = [*(row['turn_id'] for row in sources), *ids]
        offers.append((strong, matched, {**option, 'evidence_turn_ids': ids}))
    offers.sort(key=lambda row: (not row[0], not row[1]))
    return [(strong, option) for strong, _, option in offers]


def _direct_resource(options, turns, history, *, soniox_trial=False):
    choices = [option for strong, option in reusable_material(options, turns, history, soniox_trial=soniox_trial)
               if strong]
    if len(choices) != 1:
        return None
    option = choices[0]
    return {**option, 'move':option['compare'],
            'kind':'COUNTEREXAMPLE' if option['resource']['kind'] == 'COMPARE' else 'ELICIT'}


def related_prepared_test(plan, language, turns, display_history, *, soniox_trial=False):
    """One optional comparison for generation when a learner elaborates beyond an exact match.

    Retrieval cannot authorize a card or turn a prepared hypothesis into evidence.
    Only match current dialogue and plan material, never another family's plan.
    """
    options = [option for option in active_investigations(plan, language) if not option.get('resource')]
    if not options or not turns or turns[-1]['speaker'] != 'CHILD':
        return None
    from .prepared_semantics import eligible_speech
    if not eligible_speech(turns[-1]['text']):
        return None
    child_words = _tokens(turns[-1]['text'])
    nearby = ' '.join(' '.join(_tokens(t['text'])) for t in turns[-3:])
    assertions = [cue_words(t['text']) for t in turns if _assertion(t['text'])]
    shown = {r['guidance']['message'].strip().casefold() for r in display_history
             if r.get('guidance') and r.get('rendered_at_ms') is not None and not r.get('invalidated')}
    options = remaining_investigations(options, turns, display_history, soniox_trial=soniox_trial)
    matches = {}
    for option in options:
        groups = [option['scope_terms']] if option.get('scope_terms') else option.get('scope_units')
        if not groups or not all(any(_literal_phrase(nearby, ' '.join(_tokens(a))) for a in group)
                                 for group in groups):
            continue
        for branch in option.get('possibilities', ()):
            question = branch['question'].strip()
            if question.casefold() in shown or any(_literal_phrase(words, cue_words(phrase))
                    for phrase in branch['already'] for words in assertions):
                continue
            if _contains_proposed_claim(branch['units'],child_words):
                matches[question] = option['skip_when']
    if len(matches) == 1:
        question, skip = next(iter(matches.items()))
        return dict(optional_question=question, skip_when=skip)
    return None


def _match(words, options, *, earlier_assertions=()):
    if not words or _REVISION.search(words) or _UNCERTAIN.search(words):
        return None
    tokens = _tokens(words)
    choices = []
    for item in options:
        branches = item.get('possibilities', ())
        for branch in branches:
            if 'contrast' in branch and not branch['contrast']:
                continue
            if _matches_units(tokens, branch['units']):
                if any(_literal_phrase(assertion, cue_words(phrase))
                       for phrase in branch['already'] for assertion in earlier_assertions):
                    return None
                choices.append((item, branch['question'], branch.get('kind')))
        if not branches and words in _specific_phrases(item.get('cue_phrases', ())):
            choices.append((item, item['compare'], None))
    if len(choices) == 1:
        item, move, kind = choices[0]
        return {**item, 'move': move, **({'kind': kind} if kind else {})}
    return None


def match_prefix(words, options):
    """A hypothesis only. Recompute on the complete, trusted child turn."""
    return _match(words, options)


def choose_investigation(snapshot, options, *, prepared=None, semantic_index=None):
    """Match a clear, complete claim or proposal from the exploring speaker."""
    turn = snapshot['latest_turn']
    controls = snapshot['controls']
    trial = controls.get('soniox_native_confidence_trial', False)
    if (not turn or turn['speaker'] != 'CHILD' or not reliable_turn(turn, soniox_trial=trial) or
            not 0 <= snapshot['now_ms'] - turn['end_ms'] <= 8000):
        return None
    scoped = []
    for row in snapshot['session_evidence'][-3:]:
        if not reliable_turn(row, soniox_trial=trial) or not 0 <= turn['end_ms'] - row['end_ms'] <= 20000:
            continue
        if _WITHDRAWAL.search(row['text'].replace('’', "'")):
            if row['speaker'] == 'CHILD':
                # Do not reuse the invitation the child has just left. A later
                # child proposal can match using the new exchange on its own.
                scoped.clear()
            continue
        scoped.append(row)
    exchange = ' '.join(row['text'] for row in scoped[-2:])
    words = cue_words(turn['text'])
    if len(scoped) >= 2 and scoped[-1]['turn_id'] == turn['turn_id']:
        reusable = _direct_resource(options, scoped, snapshot['display_history'], soniox_trial=trial)
        if reusable:
            return reusable
    if (len(scoped) < 2 or scoped[-1]['turn_id'] != turn['turn_id'] or any(c in turn['text'] for c in '"“”')
            or ('?' in turn['text'] and not re.match(r"^(can|could|should) (we|i) ", words))):
        return None
    available = remaining_investigations([o for o in options if not o.get('resource')],
                                         snapshot['session_evidence'], snapshot['display_history'],
                                         soniox_trial=trial)
    exchange_words = ' '.join(_tokens(exchange))
    def in_scope(item, heard=exchange_words):
        groups = [item['scope_terms']] if item.get('scope_terms') else item.get('scope_units', ())
        return all(any(_literal_phrase(heard, ' '.join(_tokens(anchor))) for anchor in group)
                   for group in groups)
    earlier = [cue_words(row['text']) for row in scoped if _assertion(row['text'])]
    scoped_options = [item for item in available if in_scope(item)]
    contrast_options = [item for item in scoped_options if any(
        branch.get('contrast') for branch in item.get('possibilities', ()))]
    if contrast_options:
        from .prepared_semantics import eligible_speech
        considered = [row['text'] for row in snapshot['session_evidence'][-6:]
                      if reliable_turn(row, soniox_trial=trial)
                      and 0 <= turn['end_ms'] - row['end_ms'] <= 45_000]
        if eligible_speech(turn['text']):
            first_clause = re.split(r'(?<=[.!。;])\s+|\band then\b|그러고 나서', turn['text'], maxsplit=1)[0]
            claim = _tokens(first_clause)
            matches = [(item, branch) for item in contrast_options for branch in item['possibilities']
                       if branch.get('contrast') and _contains_proposed_claim(branch['units'], claim)
                       and not _prepared_move_covered(branch['question'], branch['already'], considered)]
            if len(matches) == 1:
                item, branch = matches[0]
                evidence = [turn['turn_id']]
                if not in_scope(item, ' '.join(_tokens(turn['text']))):
                    evidence.insert(0, scoped[-2]['turn_id'])
                return {**item, 'move': branch['question'], 'kind': 'COUNTEREXAMPLE',
                        'evidence_turn_ids': evidence}
            if matches:
                return None
    legacy = [item for item in available if not any(
        'contrast' in branch for branch in item.get('possibilities', ()))]
    exact = _match(words, [item for item in legacy if in_scope(item)], earlier_assertions=earlier)
    if exact or semantic_index is None:
        return exact
    # Generated topic anchors can be descriptions rather than literal speech.
    # The semantic path still needs a distinctive term from this recent exchange.
    heard = set(_tokens(exchange))
    generic = _FILLER | {'child', 'parent', 'plan', 'compare', 'choice', 'idea', '하는', '있는', '가족'}
    targeted = [item for item in legacy if item.get('scope_terms') and
                any((set(_tokens(label)) - generic) & heard for label in item['scope_terms'])]
    return semantic_index.match(turn['text'], targeted, earlier)


_STUCK_MOVES = {
    'en': ('What’s one part you could decide first?',
           'What are two things we could try? Which would you start with?',
           'What’s one clue we could look for that might help you decide?'),
    'ko': ('지금 정할 수 있는 것부터 하나 골라 볼까?',
           '두 가지 방법을 생각해 볼까? 뭐부터 해 보고 싶어?',
           '결정하는 데 도움이 될 만한 단서가 있을까?'),
}


_FACT_TARGETS = tuple(re.compile(pattern, re.I) for pattern in (
    r'\bwhere\b|어디|어느 곳', r'\b(?:who|whose)\b|누구|누가',
    r'\bwhen\b|\bwhat time\b|언제|몇 시', r'\bhow (?:many|much|long|far)\b|얼마|몇 개'))


def _prepared_move_covered(question, cues, speech):
    words = cue_words(question.replace('？', '?'))
    return any(cue_words(text.replace('？', '?')) == words or (_assertion(text) and any(
        cue_words(cue) and _literal_phrase(cue_words(text), cue_words(cue)) for cue in cues))
        for text in speech)


_QUESTION_INTENTS = tuple((intent, re.compile(pattern, re.I)) for intent, pattern in (
    ('OTHER', r'^(?:who|when|how (?:many|much|long|far))\b|누구|누가|언제|몇\s*(?:개|명|번|시)|얼마'),
    ('LOCATION', r'^(?:where|in what place)\b|어디'),
    ('CAUSE', r'^(?:why|how come|what (?:makes|causes))\b|왜|어째서|무슨 이유'),
    ('COMPARISON', r'^(?:how .* differ|(?:what|is there) .*difference|which .* better)\b|차이|비교|뭐가 더'),
    ('PREDICTION', r'^what (?:will|would|might|could) happen\b|어떻게 될까|무슨 일이'),
    ('METHOD', r'^how\b|어떻게|무슨 방법'),
    ('CHOICE', r'^(?:which|what .* choose)\b|어느|어떤 걸|뭘 골라'),
    ('DEFINITION', r'^(?:what does .* mean|what (?:is|are) (?:a |an |the )?[^?.!]+)\b|무슨 뜻|뭐야'),
))
_UNCERTAINTY_PREFIX = re.compile(
    r"^(?:i (?:really )?(?:don't know|do not know|dunno|can't figure out)|"
    r"i'm not sure|잘\s*모르겠어|모르겠어|몰라)[\s,.:-]+", re.I)


def _question_intent(words):
    return next((intent for intent, pattern in _QUESTION_INTENTS if pattern.search(words)), 'OTHER')


def _matches_help_trigger(text, trigger):
    # Strip the help frame, leaving the question itself. Do not match a quoted
    # question, a revised premise, or a bundle of several competing questions.
    words = _UNCERTAINTY_PREFIX.sub('', text.strip().replace('’', "'"))
    question = trigger['question']
    cues = [set(_tokens(cue)) - _FILLER for cue in trigger['cues']]
    if len(cues) != 2 or not cues[0] - cues[1] or not cues[1] - cues[0]:
        return False
    if any(mark in words for mark in '"“”') or _REVISION.search(words) or _UNCERTAIN.search(words):
        return False
    if words.count('?') + words.count('？') > 1:
        return False
    if re.findall(r'\d+', words) != re.findall(r'\d+', question):
        return False
    if cue_words(words.replace('？', '?')) == cue_words(question.replace('？', '?')):
        return True
    intent = trigger['intent']
    if intent == 'OTHER' or intent != _question_intent(words) or intent != _question_intent(question):
        return False
    cue_tokens = cues[0] | cues[1]
    # The general tokenizer keeps short Korean words whole. Here an explicit
    # one-syllable cue can also match that same word carrying a case particle.
    spoken = []
    for word in _tokens(words):
        stem = _KO_ENDING.sub('', word) if re.fullmatch('[가-힣]{2}', word) else word
        spoken.append(stem if stem in cue_tokens else word)
    return _contains_proposed_claim([[cue] for cue in trigger['cues']], spoken)


def _grounded_hint(generated, turn, state):
    """An immediate hint needs the actual current problem, beyond a shared session topic."""
    from itertools import islice
    from .context import _evidence_terms
    from .state import normalize

    trial = state.controls.get('soniox_native_confidence_trial', False)
    # First inspect the request itself. If it just asks for help, look at the preceding
    # turn only. An intervening response may have answered a previous question.
    recent = [t for t in islice(state.dialogue_turns(reverse=True), 12) if t['turn_id'] != turn['turn_id']
              and t['start_ms'] < turn['start_ms'] and 0 <= turn['start_ms'] - t['end_ms'] <= 25_000]
    before = max(recent, key=lambda t:t['start_ms'], default=None)
    direct_help = _UNCERTAINTY_PREFIX.match(turn['text'].strip().replace('’', "'"))
    opened = (state.interaction_context or {}).get('open_question') or {}
    heard = [t['text'] for t in recent if reliable_turn(t, soniox_trial=trial)]
    generic = _FILLER | {'a','of','for','in','about','which','who','why','what','when','where','how',
                         'first','one','idea','thing','things','would','could','you','your','some',
                         'help','please','don','know','dunno','sure','어떤','어떻게','어디','뭐가','무엇','어느',
                         '어느쪽','하나','처음','생각','모르겠어','몰라','도와줘'}
    for anchor in (turn, before):
        if not anchor or not reliable_turn(anchor, soniox_trial=trial) or not (
                anchor is turn and direct_help or anchor['text'].strip().endswith(('?', '？'))
                or anchor['turn_id'] in opened.get('evidence_turn_ids', ())):
            continue
        words = _evidence_terms(anchor['text']) - generic
        targets = [pattern for pattern in _FACT_TARGETS if pattern.search(anchor['text'])]
        matches = []
        for key, row in generated.items():
            if 'help_trigger' in row:
                trigger = row['help_trigger']
                if (trigger and normalize(anchor['text']) != key
                        and (anchor['speaker'] == 'PARENT' or anchor['speaker_id'] == turn['speaker_id'])
                        and _matches_help_trigger(anchor['text'], trigger)
                        and not _prepared_move_covered(row['small_hint'],
                            [phrase for branch in row.get('possibilities', ()) for phrase in branch['already']], heard)):
                    matches.append(row)
                continue
            cues = {w for phrase in row.get('scope_terms', ()) for w in _tokens(phrase)} - generic
            hint = row['small_hint']
            if (len(cues & words & _evidence_terms(hint)) >= 2 and normalize(anchor['text']) != key
                    and all(pattern.search(hint) for pattern in targets)):
                matches.append(row)
        if len(matches) == 1:
            ids = list(dict.fromkeys([anchor['turn_id'], turn['turn_id']]))
            return matches[0], ids
        if anchor is turn and len(words) >= 2:
            return None  # A new, specific help question supersedes an earlier one.
    return None


def choose_stuck_help(turn, state):
    """Keep silence and fillers alone as thinking time. A final can request help."""
    from .child_signals import child_signal

    signal = child_signal(turn['text'])
    explicit_help = signal == 'HELP_REQUEST'
    if not explicit_help and (signal or not turn['text'].rstrip().endswith(('?', '？'))):
        return None
    from .state import normalize

    used = {normalize(row['guidance']['message']) for row in state.display_history
            if row.get('guidance') and not row.get('invalidated')}
    brief = {} if state.discussion_boundary else (state.session_brief or {})
    prepared = prepare_stuck_help(brief, state.language)
    authored = brief.get('stuck_help', ())
    if explicit_help and not state.discussion_boundary:
        trial = state.controls.get('soniox_native_confidence_trial', False)
        turns = [row for row in state.dialogue_turns() if reliable_turn(row, soniox_trial=trial)
                 and 0 <= turn['end_ms'] - row['end_ms'] <= 20_000][-3:]
        specific = _direct_resource(active_investigations(brief, state.language), turns,
                                     state.display_history, soniox_trial=trial)
        if specific:
            return specific
    generated = {normalize(row['small_hint']):row for row in brief.get('prepared_investigations', ())
                 if not row.get('resource') and re.fullmatch(r'prepared-[a-f0-9]{16}', row.get('id', ''))
                 and isinstance(row.get('small_hint'), str) and len(row['small_hint']) <= 160
                 and row['small_hint'].strip().endswith(('?', '？'))}
    targeted = generated if explicit_help else {key: row for key, row in generated.items() if row.get('help_trigger')}
    match = _grounded_hint(targeted, turn, state) if targeted else None
    if not explicit_help and (not match or match[1] != [turn['turn_id']]):
        return None
    # The reviewed plan may also mirror generated hints in stuck_help.
    ordinary = [m for m in (*prepared, *authored) if normalize(m) not in generated]
    fallback = [*ordinary, *_STUCK_MOVES[state.language]] if explicit_help else []
    matched_hint = match[0]['small_hint'] if match else None
    for message in dict.fromkeys([*([matched_hint] if match else []), *fallback]):
        if normalize(message) not in used:
            identifier = 'stuck_help_' + (match[0]['id'] if message == matched_hint else normalize(message)[:150])
            return dict(id=identifier, move=message, distinction=message, kind='ELICIT',
                        **({'evidence_turn_ids':match[1]} if match and message == matched_hint else {}))
    return None


def prepare_stuck_help(brief, language):
    """Use the plan's small questions before the language-specific fallbacks."""
    options = (brief or {}).get('prepared_investigations', ())
    questions = [item.get('small_hint') for item in options if not item.get('resource')]
    hints = [line for line in questions if isinstance(line, str) and len(line) <= 160
             and line.rstrip().endswith(('?', '？'))]
    return list(dict.fromkeys(hints))[:2]
