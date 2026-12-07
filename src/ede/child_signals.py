"""Recognize explicit child speech that calls for a different kind of help."""
import re


HINT_POLICY = (
    "When a child asks for the answer or says they are stuck, offer one small hint "
    "that narrows the problem and leaves the decision to them. Never give the solution "
    "in the hint. Asking for help is not a request to stop the conversation."
)

_HELP = re.compile(
    r"\b(?:i (?:really )?(?:don't know|do not know|dunno|have no idea|give up|can't think of anything)|"
    r"i'm not sure|no clue|no idea(?=$|[.,!?])|i can't figure (?:it|this|that) out|"
    r"(?:this|it)(?:'s| is) too hard|idk|just tell me|what(?:'s| is) the answer|"
    r"(?:can|could) you help|(?:(?:can|could) you (?:please )?)?give me a (?:hint|clue)|"
    r"what should i try|i (?:need|want) (?:some )?help|"
    r"that's (?:really |too )?hard)\b|"
    r"(?:(?:나도|저도|잘|너무|진짜|좀)\s*)*(?:모르겠|모르겠다|몰라|생각이\s*안\s*나|알려\s*줘|"
    r"답(?:이|은)?\s*(?:뭐야|뭐예요|알려\s*줘)|도와\s*줘|힌트\s*(?:좀\s*)?(?:줘|줄래)|어려워|어렵다(?=$|[.,!?]))"
)
_STOP = re.compile(
    r"^(?:(?:i want to stop|can we stop|can i stop|i'm done|i don't want to (?:talk|keep going|do this))(?: now| talking| with this| for now)?"
    r"|(?:can|could|may) (?:i|we) (?:go play|have pizza|take a break)(?: now| please)?"
    r"|(?:이제\s*)?(?:그만\s*(?:할래|하자|해도\s*돼요?|하고\s*싶어)|얘기하기\s*싫어|놀러\s*가도\s*돼요?))$"
)
_REVISION = re.compile(
    r"\b(?:no,? wait|wait,? no|now i think|actually,? no)\b[\s,:.-]*|(?:아니,?\s*잠깐|아니다|생각이\s*바뀌었어)[\s,:.]*",
    re.I)
_CLAUSE = re.compile(r"(?<=[.!?。！？])\s+|[\n;]+")


def child_signal(text):
    clauses = _CLAUSE.split(text.casefold().replace('’', "'").strip())
    hesitation = re.fullmatch(r"(?:음+|어+|그러니까)\s*(?:…+|\.{2,})", clauses[-1]) is not None
    clauses = [re.sub(r"^(?:(?:then|well|um+|uh+|hmm+|음+|어+|아)[\s,…\.]+)+", '', clause)
               .strip(' .,!?。！？') for clause in clauses]
    if any(_STOP.fullmatch(clause) for clause in clauses):
        return 'CLOSE'
    if clauses and _HELP.match(clauses[-1]):
        if not re.search(r"\b(?:but|except|yet)\b|하지만|그런데", clauses[-1]):
            return 'HELP_REQUEST'
    return 'HELP_REQUEST' if hesitation else None


def revision_words(text):
    marker = _REVISION.search(text)
    if not marker:
        return None
    words = _CLAUSE.split(text[marker.end():], maxsplit=1)[0].strip(' .,!?。！？')
    return words if 2 <= len(words) <= 90 and words in text else None


_DEFINITIONS = {
    'fragment': 'A fragment is a broken piece.',
    'reconstruction': 'A reconstruction is a model of how something might have looked.',
    'exhibit': 'An exhibit is something a museum puts out for people to see.',
    'illustration': 'An illustration is a picture that helps explain something.',
    '파편': '파편은 무언가에서 떨어져 나온 작은 조각이야.',
    '표본': '표본은 자세히 살펴보려고 모아 둔 물건이야.',
}


def _asked_term(text):
    words = text.strip().casefold().replace('’', "'").rstrip('?？').strip()
    match = re.fullmatch(r"(?:what does ([a-z]+(?: [a-z]+){0,3}) mean|what(?:'s| is) (?:an? )?([a-z]+(?: [a-z]+){0,3}))", words)
    if match:
        return match[1] or match[2]
    match = re.fullmatch(r"([가-힣]+?(?: [가-힣]+?){0,2})(?:이|가|은|는)?\s*(?:뭐야|무슨 뜻이야)", words)
    return match[1] if match else None


def definition_for(text, options=(), language='en'):
    term = _asked_term(text)
    if not term:
        return None
    definitions = {entry[language] for option in options for entry in option.get('vocabulary', ())
                   if term in {entry['term_en'].casefold(), entry['term_ko'].casefold()}}
    if definitions:
        return next(iter(definitions)) if len(definitions) == 1 else None
    return _DEFINITIONS.get(term)


def immediate_move(snapshot, latest, turns):
    """A grounded, short response that doesn't need model turnaround."""
    from .fast_card import read_question

    korean = snapshot.get('language') == 'ko'
    signal = child_signal(latest['text'])
    if signal == 'CLOSE':
        earlier = [t for t in turns[-8:] if t['turn_id'] != latest['turn_id']
                   and t['speaker'] == 'CHILD' and t['speaker_id'] == latest['speaker_id']
                   and not child_signal(t['text']) and not t['text'].rstrip().endswith(('?', '？'))
                   and 0 <= latest['start_ms'] - t['end_ms'] <= 45_000]
        source = next((t for t in reversed(earlier) if revision_words(t['text'])), None)
        wording = '여기까지 하자. 나중에 또 이야기해도 좋아.' if korean else 'We can stop here. We can come back to it later.'
        if source is None:
            source = next((t for t in reversed(earlier) if 10 <= len(t['text']) <= 85), None)
        if source:
            piece = revision_words(source['text']) or source['text'].strip(' .,!?。！？')
            if piece and not any(mark in piece for mark in ('?', '？')):
                if revision_words(source['text']):
                    wording = (f'“{piece}”라고 생각을 바꿨네. 오늘은 여기까지 하자.' if korean else
                               f'You changed your mind to “{piece}.” We can stop here.')
                else:
                    wording = (f'“{piece}”라는 생각을 냈구나. 오늘은 여기까지 하자.' if korean else
                               f'You came up with “{piece}.” We can stop here.')
        return 'CLOSE', wording, [source['turn_id'], latest['turn_id']] if source else [latest['turn_id']]
    if signal == 'HELP_REQUEST':
        return None
    line = revision_words(latest['text'])
    if line:
        wording = f'“{line}”라고 생각을 고쳤네.' if korean else f'You revised your idea: “{line}.”'
        return 'NOTICE', wording, [latest['turn_id']]
    options = (snapshot.get('session_brief') or {}).get('prepared_investigations', ())
    definition = definition_for(latest['text'], () if snapshot.get('discussion_boundary') else options,
                                'ko' if korean else 'en')
    if not definition:
        sentence = _CLAUSE.split(latest['text'], maxsplit=1)[0]
        if (len(turns) >= 2 and turns[-2]['speaker'] == 'PARENT'
                and turns[-2]['text'].rstrip().endswith(('?', '？'))
                and re.fullmatch(r'(?:the|that|this)\s+\w+\s+one[.!]?', sentence, re.I)
                and not re.search(r'\bbecause\b|\bso that\b', latest['text'], re.I)):
            return 'ELICIT', 'What made you pick that one?', [latest['turn_id']]
        return None
    earlier = turns[:-1][-12:]
    parent = read_question(snapshot, earlier)
    if not parent:
        term = _asked_term(latest['text'])
        parent = next((t for t in reversed(earlier) if term and t['speaker'] == 'PARENT'
                       and t['text'].rstrip().endswith(('?', '？'))
                       and term in t['text'].casefold()), None)
    ids = [latest['turn_id']]
    if parent:
        sentences = _CLAUSE.split(parent['text'].strip())
        question = sentences[-1]
        # The final question can depend on a condition in the preceding sentence.
        if not korean and len(sentences) > 1 and (condition := re.fullmatch(
                r'(?:hmm,\s*|well,\s*)?what if (.+?)[.?!]', sentences[-2], re.I)):
            premise = re.sub(r'\bbut then\b', 'but', condition[1], count=1, flags=re.I)
            question = f'If {premise}, {question[:1].lower()}{question[1:]}'
        if len(definition) + 1 + len(question) <= 160:
            definition += ' ' + question
            ids.insert(0, parent['turn_id'])
    return 'DEFINE', definition, ids
