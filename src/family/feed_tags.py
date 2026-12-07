"""Bilingual matching against editorial topic and activity keys, independent of UI locale."""
from functools import lru_cache
import re
import unicodedata

from ..session_catalog import ACTIVITIES, TOPICS


TOPIC_WORDS = {
    'space': '우주 우주선 로켓 천문 달나라 행성 달 moon lunar spaceship rocket rockets astronaut astronomy rover telescope planet planets mars',
    'games': '게임 보드게임 체스 승부 game games boardgame boardgames chess winning minecraft roblox',
    'nature': '자연 정원 나무 식물 씨앗 garden gardens seed seeds tree trees',
    'animals': '동물 공룡 화석 강아지 고양이 벌레 반려동물 fossil fossils animal animals dinosaur dinosaurs wildlife pets',
    'stories': '이야기 동화 그림책 소설 만화 독서 book books story stories storytelling reading novel novels comics',
    'inventions': '발명 레고 로봇 기계 blocks bricks robot robots robotics lego engineering machines',
    'community': '지역 지역사회 동네 공정 공평 규칙 규칙들 fairness neighborhood neighbourhood rules teams clubs politics',
    'everyday': '일상 생활 집 household daily',
    'art': '미술 음악 그림 art arts music painting',
    'history': '역사 옛날 역사적 historic historical past',
    'math': '수학 분수 숫자 숫자들 fractions numbers maths mathematics',
    'technology': '기술 인공지능 코딩 컴퓨터 인터넷 AI computing',
    'food': '급식 음식 요리 간식 meal meals lunch cooking lunches',
    'light': '빛 그림자 거울 그림자놀이 shadow shadows reflection reflections',
    'sound': '소리 음향 울림 echoes echo sounds',
    'water': '물 강물 물방울 강물 puddle lake river rivers',
    'weather': '날씨 구름 폭풍 안개 바람 fog clouds storm snow rain',
    'transport': '교통 기차 지도 자전거 노선 도로 train trains map maps bike bikes route routes',
    'language': '언어 말 단어 낱말 words translation vocabulary',
    'school': '학교 교실 학생 학교생활 school classroom classmates',
    'sports': '스포츠 운동 경기 야구 축구 basketball baseball athletics football soccer',
    'environment': '환경 재활용 쓰레기 오염 ecology pollution recycling',
}
ACTIVITY_WORDS = {
    'compare': '비교 견줘 견주 비교하기 comparing compare comparing weighing',
    'experiment': '실험 시험 테스트 측정 검증 실험하기 testing test measure measuring experiment experiments experimenting',
    'observe': '관찰 관찰하기 눈으로 살펴 sight observe observing observations notice noticing',
    'design': '설계 만들 만들기 제작 조립 발명 build building design designing making make invent inventing',
    'prioritize': '우선순위 우선 배분 순위 prioritize prioritise ranking allocating',
    'perspective': '입장 역할 관점 입장바꿔 empathize roles role perspectives debating debate',
    'interpret': '해석 독해 풀이 interpret interpreting interpretive interpreting',
    'infer': '추리 단서 추론 detective detectives clues infer inferring investigate investigating',
    'predict': '예측 예상 짐작 추측 predict predicting prediction predictions guess guessing',
    'revise': '수정 개선 고치 바꾸 고쳐 revise revising improve improving redesign',
    'explain': '설명 설명하기 explain explaining explanation explanations',
}


@lru_cache(maxsize=None)
def _patterns(axis):
    labels, synonyms = (TOPICS, TOPIC_WORDS) if axis == 'topic' else (ACTIVITIES, ACTIVITY_WORDS)
    items = {}
    for key, (en, ko) in labels.items():
        aliases = {key, en.casefold(), ko, *synonyms.get(key, '').casefold().split()}
        expressions = []
        for alias in sorted(aliases, key=len, reverse=True):
            escaped = re.escape(alias)
            if re.search('[가-힣]', alias):
                # One-syllable words need a boundary before a Korean particle;
                # e.g. "달" in "달라요" is not the Moon.
                end = r'(?=$|[^가-힣]|[은는이가을를에도만와과](?![가-힣]))' if len(alias)==1 else ''
                expressions.append(r'(?<![가-힣])' + escaped + end)
            else:
                expressions.append(r'(?<!\w)' + escaped + r'(?!\w)')
        items[key] = re.compile('|'.join(expressions))
    return items


def tags(text, axis):
    normalized = unicodedata.normalize('NFKC', text).casefold()
    return {key for key, pattern in _patterns(axis).items() if pattern.search(normalized)}


NEGATIVE = re.compile(r"\b(?:no|not|without|except|excluding|skip|instead of|rather than|avoid|don't want)\b")


def today_conditions(request):
    """Read explicit inclusions/exclusions. Unrecognized requests can open the planner verbatim."""
    if not isinstance(request, str) or len(request) > 1200:
        raise ValueError('Use one line to change today’s picks.')
    text = ' '.join(request.split())
    want, omit = set(), set()
    # Conjunctions such as "or" stay inside a condition. Match "games 말고
    # 관찰" by consuming each Korean negative through its postfix.
    for clause in re.split(r'[,;.!?]|\bbut\b', text.casefold()):
        pieces = re.split(r'(?:말고|빼고|제외하고|대신에?)', clause)
        for negative in pieces[:-1]:
            omit.update(tags(negative,'topic') | tags(negative,'activity'))
        tail = NEGATIVE.split(pieces[-1], maxsplit=1)
        want.update(tags(tail[0], 'topic') | tags(tail[0], 'activity'))
        if len(tail) == 2:
            omit.update(tags(tail[1], 'topic') | tags(tail[1], 'activity'))
    return text, want, omit
