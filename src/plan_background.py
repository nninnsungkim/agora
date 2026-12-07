"""Source-bound introductory reading. Live lookups use the existing research worker."""
import re
from functools import lru_cache

from .ede.web_search import public_citation


# The identifying phrases describe the subject, not a child's interest profile.
# A single ambiguous word (e.g. 'month' or '달') in a longer plan is insufficient.
_READINGS = (
    ('lunar-phases', 'NASA', 'https://science.nasa.gov/moon/moon-phases/',
     r'\b(?:phases? of the moon|lunar phases?|moon.{0,18}(?:phases?|shapes?)|half.moon|crescent moon)\b|달의?\s*(?:위상|모양)|반달|초승달|보름달',
     ('Why the Moon changes shape', 'Sunlight illuminates half the Moon. As it orbits Earth, our view of that sunlit half changes. At first quarter, the bright part looks like half a disk from Earth.'),
     ('달의 모양이 달라 보이는 까닭', '태양은 달의 절반을 비춰요. 달이 지구를 돌면 지구에서 볼 수 있는 밝은 부분의 크기가 달라져요. 상현달일 때는 밝은 부분이 반원으로 보입니다.')),
    ('lunar-eclipses', 'NASA', 'https://science.nasa.gov/moon/eclipses/',
     r'\b(?:lunar eclipse|solar eclipse|eclipses?)\b|월식|일식이|일식과|일식은|일식을',
     ('Why eclipses skip most months', 'The Moon’s orbit is tilted about five degrees relative to Earth’s path around the Sun. Most months the Sun, Earth and Moon miss the alignment needed for an eclipse.'),
     ('일식과 월식이 매달 일어나지 않는 까닭', '달의 궤도는 지구가 태양을 도는 면에 비해 약 5도 기울어져 있어요. 그래서 대부분의 달에는 해와 지구, 달이 그림자가 드리울 만큼 나란히 놓이지 않아요.')),
    ('rectangle-area', 'Illustrative Mathematics', 'https://im.kendallhunt.com/k5/teachers/grade-3/unit-2/lesson-4/lesson.html',
     r'\b(?:area of (?:a |the )?rectangles?|rectangular area|rectangle.{0,14}area|square units?)\b|직사각형의?\s*넓이',
     ('What a square unit measures', 'Tile a rectangle with equal squares, leaving no gaps or overlaps. The number of tiles is its area in square units. Counting the squares in each row gives another way to find the total.'),
     ('한 칸으로 넓이를 재는 법', '크기가 같은 정사각형으로 직사각형을 빈틈없이, 겹치지 않게 덮어요. 칸 수가 곧 그 단위로 잰 넓이예요. 한 줄의 칸 수를 세고 줄 수만큼 묶어 세어도 됩니다.')),
)


def plan_facts(brief, language='en'):
    """Select independently checked reading, never generated planning prose as a source."""
    brief = brief or {}
    selected_readings = (brief.get('parent_briefing') or {}).get('format') == 'one_page' and 'background_facts' in brief
    if brief.get('origin') in ('HOME_BOOK', 'SESSION_LIBRARY') or selected_readings:
        return []
    source = brief.get('source') or {}
    request = (brief.get('parent_request') or '').strip().casefold()
    title = (brief.get('title') or '').strip().casefold()
    subject = ' '.join((title, request, brief.get('opening') or ''))
    facts = []
    if (brief.get('origin') == 'TIMELY_PUBLIC_TOPIC' and brief.get('source_fact')
            and source.get('publisher') and source.get('title') and public_citation(source.get('url'))):
        facts.append(dict(id=source['url'], title=source['title'], publisher=source['publisher'],
                          url=source['url'], text=brief['source_fact']))
    for key, publisher, url, pattern, english, korean in _READINGS:
        matches = re.search(pattern, subject, re.I) or url == source.get('url')
        if key == 'lunar-phases' and {request, title} & {'달', '달 탐구', 'moon', 'the moon'}:
            matches = True
        if matches:
            heading, paragraph = korean if language == 'ko' else english
            facts.append(dict(id=key, title=heading, text=paragraph, url=url, publisher=publisher))
    return facts


@lru_cache(maxsize=2)
def _published_readings(language):
    from .everyday_starters import moon_sessions
    from .published_conundrums import published_plans
    from .book_discussion import book_readings
    from .session_library import library_readings
    plans = [moon_sessions()[language], *published_plans(language)]
    facts = [fact for plan in plans for fact in plan.get('background_facts', ())]
    for key, publisher, url, _, english, korean in _READINGS:
        title, text = korean if language == 'ko' else english
        facts.append(dict(id=key,title=title,text=text,publisher=publisher,url=url))
    return {fact['id']: fact for fact in (*facts, *book_readings(language), *library_readings(language))}


def preparation_readings(brief, language='en'):
    """Resolve the plan's study material against server-owned source text."""
    facts = plan_facts(brief, language)
    chosen = (brief or {}).get('background_facts') or ()
    if chosen:
        published = _published_readings(language)
        included = {row['id'] for row in facts}
        for row in chosen:
            if (isinstance(row, dict) and row.get('id') not in included and published.get(row.get('id')) == row
                    and public_citation(row.get('url'))):
                facts.append(row.copy())
                included.add(row['id'])
    return facts
