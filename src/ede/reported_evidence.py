"""Source insertion for guidance and literal follow-up observations."""
import re


SOURCE_MARKER = '[[said]]'
_TOKEN = re.compile(r"\w+(?:['’]\w+)*")
# These explicit testimonial frames assert that a real episode establishes a
# conclusion. Teaching questions, hypotheses, comparisons and explanations do
# not in general require matching vocabulary in a transcript.
_TESTIMONY = re.compile(
    r"^(?:(?P<person>[\w'’-]+|(?:your|the) child)[’']s (?:example|experience|account|story) "
    r"(?:shows?|showed|proves?|proved|demonstrates?|demonstrated) (?:that )?|"
    r"(?:that time|in that incident),\s*)(?P<claim>.+)", re.I)
_REPORT = re.compile(r"^(?P<person>\w+|(?:your|the) (?:child|parent)) "
                     r"(?:report(?:s|ed) that|described (?:one|a) (?:case|time) (?:in which|when)) "
                     r"(?P<claim>.+)$", re.I)


def _words(text):
    return [w.casefold().replace('’', "'") for w in _TOKEN.findall(text)]


def corroborated_testimony(message, cited):
    """A claim in an explicit episode frame must occur in one cited source.

    This narrow guard does not classify every possible English assertion.
    """
    for sentence in re.split(r'(?<=[.!?])(?:[”"])?\s+|\n+', message):
        sentence = sentence.strip(' “”—"')
        match = _TESTIMONY.match(sentence) or _REPORT.match(sentence)
        if not match or sentence.endswith('?'):
            continue
        turns = cited
        person = (match['person'] or '').casefold()
        if person:
            role = {'your child':'CHILD','the child':'CHILD','the parent':'PARENT'}.get(person)
            matched = [t for t in cited if (role and t['speaker']==role)
                       or str(t.get('speaker_id','')).casefold()==person]
            if role or matched:
                turns = matched
            elif match.re is _REPORT:
                # Attributed public knowledge has separate source requirements.
                continue
        claim = _words(match['claim'])
        if not claim:
            continue
        if not any(claim == _words(source_sentence) for t in turns
                   for source_sentence in re.split(r'(?<=[.!?])\s+', t['text'])):
            return False
    return True


def resolve_source_words(guidance, snapshot):
    """Only exact contiguous cited text can supply the optional reported premise."""
    evidence = guidance.pop('reported_words', None)
    message = guidance['message']
    if evidence is None:
        if SOURCE_MARKER in message:
            raise ValueError('MISSING_REPORTED_WORDS')
        return
    excerpt = evidence['quote']
    if SOURCE_MARKER not in message:
        # A spare, unused reference cannot change a standalone contribution.
        # An inline copy of its words must still pass the same source check.
        inline = next((quoted for quoted in ('“'+excerpt+'”', '"'+excerpt+'"') if quoted in message), None)
        if inline is None:
            return
        message = message.replace(inline, SOURCE_MARKER, 1)
    turn = next((t for t in snapshot['session_evidence'] if t['turn_id']==evidence['turn_id']), None)
    if (not turn or turn['turn_id'] not in guidance['evidence_turn_ids']
            or turn['speaker'] not in ('PARENT','CHILD') or not excerpt.strip()
            or excerpt not in turn['text'] or message.count(SOURCE_MARKER)!=1):
        raise ValueError('UNSUPPORTED_REPORTED_WORDS')
    lead = message.split(SOURCE_MARKER, 1)[0].rstrip(' ,:')
    speaker = re.search(r'\b(you|your child|the child|the parent) (?:said|asked|suggested)$', lead, re.I)
    if speaker:
        expected = 'PARENT' if speaker[1].casefold() in ('you', 'the parent') else 'CHILD'
        if turn['speaker'] != expected:
            raise ValueError('REPORTED_WORDS_SPEAKER_MISMATCH')
    # Korean puts the reporting verb after the quote. Limit the check to
    # explicit speech reports so that a question addressed to the child is safe.
    ko_speaker = re.search(r'(아이(?:가|는)|자녀(?:가|는)|부모님(?:이|께서|은))\s*$', lead)
    tail = message.split(SOURCE_MARKER, 1)[1]
    if ko_speaker and re.match(r'^(?:이?라고|하고)\s*(?:말|물|했|하)', tail):
        expected = 'PARENT' if ko_speaker[1].startswith('부모님') else 'CHILD'
        if turn['speaker'] != expected:
            raise ValueError('REPORTED_WORDS_SPEAKER_MISMATCH')
    # Retain a negation, a question or an "if" that a substring by itself
    # could conceal. Use the shortest complete source sentence containing it.
    sentences = re.split(r'(?<=[.!?])\s+', turn['text'].strip())
    matches = list(dict.fromkeys(s for s in sentences if excerpt in s))
    if len(matches) > 1:
        raise ValueError('AMBIGUOUS_REPORTED_WORDS')
    reported = matches[0] if matches else turn['text'].strip()
    guidance['message'] = message.replace(SOURCE_MARKER, '“'+reported+'”')


def source_observation(review, snapshot):
    """Record heard words instead of promoting a model interpretation to an observed event."""
    ids = set(review['parent_use_turn_ids'] + review['child_response_turn_ids'])
    turns = [t for t in snapshot['session_evidence'] if t['turn_id'] in ids]
    if not turns:
        return 'No follow-up speech attributed.'
    # Keep the database's existing bounded summary. All original cited turns
    # remain available by their IDs, without losing who said what in a splice.
    lines = []
    for turn in turns:
        text = turn['text'].strip()
        if not text:
            continue
        prefix = turn['speaker'].title() + ' said: '
        if snapshot.get('language') == 'ko':
            prefix = {'PARENT': '부모', 'CHILD': '아이'}.get(turn['speaker'], '화자') + ' 발언: '
        room = 360 - len(' '.join(lines)) - bool(lines) - len(prefix) - 2
        if room < 15:
            break
        excerpt = text if len(text)<=room else text[:room-1].rsplit(' ', 1)[0]+'…'
        lines.append(prefix+'“'+excerpt+'”')
    return ' '.join(lines) or 'No words available in the cited follow-up.'
