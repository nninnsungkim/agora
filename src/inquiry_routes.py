"""Two optional, conditional paths in the parent's reviewed plan."""
from hashlib import sha256
import json
import re

from .ede.contracts import arr, obj, validate
from .plan_background import plan_facts


LENSES = ('curiosity', 'creativity', 'critical_thinking', 'persistence')
KINDS = ('QUESTION', 'ACTION')
_TEXT_LIMITS = dict(opening=450, when=200, next=360, skip_when=280)
ROUTE_SCHEMA = {**arr(obj(kind={'type': 'string', 'enum': list(KINDS)},
    **{name: {'type': 'string', 'minLength': 1, 'maxLength': size}
       for name, size in _TEXT_LIMITS.items()})), 'minItems': 2, 'maxItems': 2}


def validate_weights(weights):
    if (not isinstance(weights, dict) or set(weights) != set(LENSES)
            or any(type(n) is not int or not 0 <= n <= 100 for n in weights.values())
            or sum(weights.values()) != 100):
        raise ValueError('Use four whole-number coaching weights adding up to 100.')
    return {name: weights[name] for name in LENSES}


def identify_routes(rows, language='en'):
    validate(rows, ROUTE_SCHEMA)
    by_kind = {row['kind']: row for row in rows}
    if set(by_kind) != set(KINDS):
        raise ValueError('Provide one conversation and one activity.')
    result = []
    for kind in KINDS:
        route = {key: value.strip() for key, value in by_kind[kind].items()}
        if any(not route[key] for key in _TEXT_LIMITS):
            raise ValueError('Empty inquiry route.')
        if language == 'ko' and any(not re.search('[가-힣]', route[key]) for key in _TEXT_LIMITS):
            raise ValueError('Korean route missing.')
        digest = sha256(json.dumps(route, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
        result.append(dict(id='route-' + digest, **route))
    if result[0]['opening'].casefold() == result[1]['opening'].casefold():
        raise ValueError('Offer different moves in the two routes.')
    return result


# Used for catalog/older plans and an immediate change of emphasis. The
# openings stay with the reviewed topic. Only the kind of follow-up changes.
# Each entry holds a condition and optional move for talking and for trying.
_FOLLOW = {
    'en': {
        'curiosity': (('When a detail catches their attention', 'What would you like to find out about that bit?'),
                      ('When they notice something unexpected', 'Pick the puzzling part. What could we look at together?')),
        'creativity': (('When they have one explanation or idea', 'Could you tell it from a different point of view and still make it work?'),
                       ('Once they have a first version', 'Change one thing but keep the part you care about. What happens?')),
        'critical_thinking': (('When they give a reason', 'What would you expect to see if that reason were right?'),
                              ('When two possibilities still fit', 'Try a case where those two ideas would give different results.')),
        'persistence': (('If they want to keep going but get stuck', 'Which bit is worth another go? What could we leave for later?'),
                        ('If the whole attempt feels too big', 'Pick one small part to try. Want me to do a bit with you, or leave it for next time?')),
    },
    'ko': {
        'curiosity': (('유난히 눈길이 가는 부분이 생기면', '그 부분에서 뭘 더 알고 싶어?'),
                      ('예상 밖의 결과를 발견하면', '제일 궁금한 데를 골라 봐. 뭘 같이 살펴볼까?')),
        'creativity': (('자기 생각을 하나 꺼내면', '다른 사람 눈으로 보면 어떻게 달라질까?'),
                       ('처음 생각한 방법을 한번 써 보면', '꼭 살리고 싶은 건 두고 하나만 바꿔 볼까?')),
        'critical_thinking': (('그렇게 생각한 까닭을 말하면', '네 말대로라면 어떤 걸 볼 수 있을까?'),
                              ('두 생각이 모두 그럴듯하면', '두 방법의 결과가 달라질 만한 경우를 하나 골라 보자.')),
        'persistence': (('더 하고 싶은데 어디서 막혔는지 모를 때', '어느 부분을 다시 해 볼까? 뭐부터 다음으로 미뤄 둘까?'),
                        ('한 번에 하기 벅차 보이면', '한 부분만 골라 보자. 같이 해 볼까, 다음에 다시 할까?')),
    },
}


def _route_lenses(weights):
    # Break equal ties by the conversational/active affordance. With a single
    # priority both paths practice it in different ways.
    if not weights:
        return 'curiosity', 'creativity'
    first = max(('curiosity', 'critical_thinking', 'creativity', 'persistence'), key=weights.get)
    remaining = [lens for lens in ('persistence', 'creativity', 'critical_thinking', 'curiosity')
                 if lens != first and weights[lens]]
    return first, max(remaining, key=weights.get) if remaining else first


def _short_action(brief):
    source = brief.get('investigation') or (brief.get('session_guide') or {}).get('explore') or ''
    sentences = re.split(r'(?<=[.!?])\s+', source.strip())
    for sentence in sentences:
        if sentence and len(sentence) <= 330 and not sentence.endswith('?') and not re.match(
                r'^(?:ask|let|if|when|offer|remember)\b', sentence, re.I):
            return sentence
    return ''


def _fits(value, field, korean):
    return isinstance(value, str) and 0 < len(value.strip()) <= _TEXT_LIMITS[field] and (
        not korean or re.search('[가-힣]', value))


def parent_opening_question(text):
    """Keep the last question the parent actually wrote, including punctuation."""
    questions = re.findall(r'([^.!?。！？\n]+[?？])', text or '')
    return questions[-1].strip() if questions else None


def plan_routes(brief, weights=None, keep_openings=()):
    language = 'ko' if brief.get('language') == 'ko' else 'en'
    korean = language == 'ko'
    topic = (brief.get('title') or brief.get('parent_request') or '').strip()[:160]
    question = brief.get('question') or brief.get('opening') or ''
    if not question or len(question) > 450 or (korean and not re.search('[가-힣]', question)):
        parent_question = parent_opening_question(brief.get('parent_request'))
        if parent_question and len(parent_question) <= 450 and (not korean or re.search('[가-힣]', parent_question)):
            question = parent_question
        else:
            question = (f'‘{topic}’에서 뭐가 제일 궁금해?' if korean else
                        f'What would you like to find out about “{topic}”?')
    action = _short_action(brief)
    if not action or korean and not re.search('[가-힣]', action):
        action = ('한 가지 예를 골라 보자. 말로 해도, 그려 봐도 좋아.' if korean else
                  'Pick one example. You can draw it, act it out, or talk me through it.')
    if action.casefold() == question.casefold():
        action = ('한 가지를 바꿔서 다시 해 볼까?' if korean else 'Change one detail and try your example again.')
    openings = {r['kind']: r['opening'] for r in keep_openings}
    prepared = brief.get('prepared_investigations') or []
    result = []
    for i, (kind, lens, opening) in enumerate(zip(KINDS, _route_lenses(weights), (question, action))):
        condition, move = _FOLLOW[language][lens][i]
        skip = (('아이가 이미 자기 질문을 골랐거나 다른 이야기에 빠져 있으면 건너뛰세요.' if i == 0 else
                 '아이가 다른 방법으로 해 보고 있거나 이 활동을 그만두면 건너뛰세요.') if korean else
                ('Leave this question if the child has answered it or is pursuing another idea.' if i == 0 else
                 'Leave this activity if the child has tried it, picked another way, or wants to stop.'))
        if not weights and i < len(prepared):
            option = prepared[i]
            candidate = option.get('extension' if i == 0 else 'small_hint') or option.get('compare') or option.get('move')
            if _fits(candidate, 'next', korean) and candidate != opening:
                move = candidate
                if _fits(option.get('when_to_use'), 'when', korean):
                    condition = option['when_to_use']
                if _fits(option.get('skip_when'), 'skip_when', korean):
                    skip = option['skip_when']
        result.append(dict(kind=kind, opening=openings.get(kind) or opening, when=condition,
                           next=move, skip_when=skip))
    return identify_routes(result, language)


def refocused_routes(brief, weights):
    previous = brief.get('inquiry_routes') or []
    updated = plan_routes(brief, weights, keep_openings=previous)
    old_focus = _route_lenses((brief.get('plan_preferences') or {}).get('coaching_weights'))
    new_focus = _route_lenses(weights)
    existing = {row['kind']: row for row in previous}
    return [existing.get(kind, row) if old_focus[i] == new_focus[i] else row
            for i, (kind, row) in enumerate(zip(KINDS, updated))]


def prepared_route_choice(brief, material):
    """A reviewable pair from the selected preparation; no extra model request."""
    if (brief.get('saved_plan') or brief.get('inquiry_route_source') != 'PROJECTED' or not material):
        return {}
    english = brief.get('language') != 'ko'
    rows = []
    for kind, approaches, field, condition in (
        ('QUESTION', ('FOLLOW', 'CHECK'), 'compare',
         'When they have an idea they want to explore' if english else '아이가 자기 생각을 더 알아보고 싶어 하면'),
        ('ACTION', ('CHANGE', 'RETRY'), 'small_hint',
         'Once they have tried it' if english else '직접 한 번 해 본 뒤에'),
    ):
        option = next((r for r in material if r.get('approach') in approaches and
                       _fits(r.get(field), 'opening', not english) and _fits(r.get('extension'), 'next', not english)
                       and _fits(r.get('skip_when'), 'skip_when', not english) and
                       r[field].strip().casefold() != r['extension'].strip().casefold()), None)
        if not option:
            return {}
        rows.append(dict(kind=kind, opening=option[field], when=condition, next=option['extension'],
                         skip_when=option['skip_when']))
    if rows[0]['opening'].strip().casefold() == rows[1]['opening'].strip().casefold():
        return {}
    routes = identify_routes(rows, brief.get('language', 'en'))
    version = sha256(json.dumps([brief['content_revision'], routes, [row['id'] for row in material]],
                                ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return dict(inquiry_routes=routes, route_version=version)


def with_inquiry_routes(brief):
    if not brief.get('inquiry_routes'):
        brief = dict(brief, inquiry_route_source='PROJECTED', inquiry_routes=plan_routes(
            brief, (brief.get('plan_preferences') or {}).get('coaching_weights')))
    if 'background_facts' not in brief:
        facts = plan_facts(brief, brief.get('language', 'en'))
        if facts:
            brief = dict(brief, background_facts=facts)
    return brief
