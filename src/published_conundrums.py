"""Published scenarios adapted into the existing bilingual starter format."""
from functools import lru_cache
import json
from pathlib import Path


CATALOG = Path(__file__).resolve().parents[1] / 'content' / 'everyday_starters' / 'published_conundrums.json'

COPY = {
    'en': dict(
        when='After they’ve taken a first position or asked for another clue.',
        skip='Leave this for later if they’ve already raised the same possibility or moved on.',
        action_when='If they’d like to try their idea instead of just talking it through.',
        action_next='After trying it, would you change your first answer? What made the difference?',
        action_skip='Skip if they’ve already tested the idea, found their own way to explore, or want to stop.',
        finish='Ask what they’d decide for now and what might make them change their mind. It’s fine to leave a question open.',
        opportunity='Make a first choice, then see whether a new fact or a different point of view changes it.',
        adaptation='Agora retells the setup for family discussion and supplies optional questions and activities.',
        book_adaptation='Adapted from the discussion guide. Use your own copy if you want to read the book together.',
    ),
    'ko': dict(
        when='아이가 첫 결정을 내리거나 단서가 더 궁금하다고 하면.',
        skip='아이가 이미 비슷한 이야기를 했거나 다른 생각을 따라가고 있으면 건너뛰세요.',
        action_when='말로 얘기한 방법을 아이가 직접 해 보고 싶어 하면.',
        action_next='해 보니까 처음 생각에서 바꾸고 싶은 게 있어? 뭐 때문에 달라졌어?',
        action_skip='이미 해 봤거나 다른 방식으로 알아보고 있거나 그만하고 싶어 하면 건너뛰세요.',
        finish='지금이라면 어떻게 할지, 뭐가 달라지면 마음이 바뀔지 물어보세요. 답을 내지 않고 끝내도 괜찮아요.',
        opportunity='먼저 골라 보고, 새 단서나 다른 사람의 이야기를 들으면 마음이 달라지는지 살펴봐요.',
        adaptation='출판된 상황을 가족이 이야기하기 쉽게 풀어 쓰고, 후속 질문과 활동을 덧붙였습니다.',
        book_adaptation='공개 토론 가이드를 바탕으로 만들었습니다. 책이 있다면 함께 읽어도 좋아요.',
    ),
}


@lru_cache(maxsize=1)
def _catalog():
    return json.loads(CATALOG.read_text(encoding='utf-8'))


def published_plans(language):
    catalog = _catalog()
    words = COPY[language]
    plans = []
    for item in catalog['items']:
        locale = item[language]
        collection = catalog['collections'][item['collection']]
        source = dict(title=item['source_title'], publisher=collection['publisher'], url=item['source_url'],
                      rights_label='Adapted with permission' if collection['rights'] == 'permission' else collection['rights'],
                      adaptation=words['book_adaptation'] if collection.get('rights_url') else words['adaptation'])
        if collection.get('rights_url'):
            source['rights_url'] = collection['rights_url']
        plan = dict(
            id=item['id'] + ('-ko' if language == 'ko' else ''), kind='conundrum', interest=item['interest'],
            age_range=(item['min_age'], item['max_age']), title=locale['title'], opening=locale['opening'],
            kid_opening=locale['kid_opening'],
            educational_opportunity=words['opportunity'], source=source,
            session_guide=dict(minutes=item['minutes'], materials=locale.get('materials', []),
                               explore=locale['activity'], wrap_up=locale.get('finish', words['finish'])),
            inquiry_routes=[
                dict(kind='QUESTION', opening=locale['opening'], when=words['when'],
                     next=locale['follow_up'], skip_when=words['skip']),
                dict(kind='ACTION', opening=locale['activity'], when=words['action_when'],
                     next=words['action_next'], skip_when=words['action_skip']),
            ],
        )
        for field in ('parent_briefing', 'background_facts'):
            if field in locale:
                plan[field] = locale[field]
        if item.get('key') == 'dinosaur' and plan.get('background_facts'):
            plan['background_facts'] = [fact for fact in plan['background_facts']
                                        if fact['id'] not in ('fossil-casts', 'apex-auction')]
        plans.append(plan)
    return plans
