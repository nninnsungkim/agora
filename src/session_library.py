"""Server-owned bilingual editions of the conversation library."""
from copy import deepcopy
from datetime import date
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re

from .inquiry_routes import identify_routes


ROOT = Path(__file__).resolve().parents[1] / 'content' / 'r09'
GENRES = (
    ('phenomena', 'Everyday science', '생활 속 현상'),
    ('dilemmas', 'Hard choices', '선택 딜레마'),
    ('history', 'What if history had gone differently?', '만약의 역사'),
    ('concepts', 'Big ideas', '개념과 철학'),
    ('books', 'Talk about a book', '우리 집 책 토론'),
    ('news', 'US news discussions', '미국 시사토론'),
)


def _revision(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


@lru_cache(maxsize=1)
def _editions():
    # A later edition adds a numbered directory. Saved plans retain the
    # original material, with source text still verifiable after a restart.
    entries = {}
    history = []
    updates = ROOT / 'editions'
    folders = [ROOT]
    if updates.is_dir():
        folders.extend(sorted((p for p in updates.iterdir() if p.is_dir() and p.name.isdigit()),
                              key=lambda p: int(p.name)))
    for folder in folders:
        seen = set()
        for genre, _, _ in GENRES:
            file = folder / (genre + '.json')
            if folder != ROOT and not file.exists():
                continue
            for row in json.loads(file.read_text(encoding='utf-8-sig')):
                key = row['id']
                if not re.fullmatch(r'[0-9]{3}', key) or key in seen:
                    raise ValueError(f'Invalid or duplicate session ID in {file.name}: {key}')
                seen.add(key)
                entries[key] = (genre, row)
                history.append(row)
    return entries, history


def shelf(language, *, today=None):
    entries, _ = _editions()
    ko = language == 'ko'
    today = today or date.today()
    def dated(row):
        stamp = row.get('date')
        if not stamp:
            return {}
        recent = len(stamp) == 10 and 0 <= (today - date.fromisoformat(stamp)).days < 7
        return dict(date=stamp, recent=recent)
    return [dict(genre=genre, title=korean if ko else english,
                 items=[dict(id='AG' + key + ('-ko' if ko else ''), title=row[language]['title'],
                             **dated(row),
                             **({'book':row['book']} if genre == 'books' else {}))
                        for key, (category, row) in sorted(entries.items()) if category == genre])
            for genre, english, korean in GENRES]


def _readings(row, language):
    facts = []
    for heading, text, source_index in row[language]['readings']:
        source = row['sources'][source_index]
        value = dict(title=heading, text=text, publisher=source['publisher'], url=source['url'])
        facts.append(dict(id=f"ag-{row['id']}-{language}-{_revision(value)}", **value))
    return facts


def library_readings(language):
    return [fact for row in _editions()[1] for fact in _readings(row, language)]


def at_published_page(title, scene, language):
    """Only an identified book AND reading boundary establish a known page."""
    def plain(value):
        return ' '.join(re.findall(r'[^\W_]+',value.casefold().replace('’', "'")))
    for key, (genre, row) in _editions()[0].items():
        if (genre == 'books' and plain(title) == plain(row['book']) and
                plain(scene) == plain(row['boundary'][language])):
            return prepare_library('AG' + key + ('-ko' if language == 'ko' else ''))
    return None


def suggested_readings(request, language):
    """Retrieve a small set for the planner. Only the parent's request is searched."""
    stop = {'the','this','that','what','why','how','with','about','does','from','should',
            'when','have','could','would','make','your','우리','어떻게','어떤','무엇','왜'}
    def words(text):
        return {w for w in re.findall(r'[a-z]{3,}|[가-힣]{2,}', text.casefold()) if w not in stop}
    tokens = words(request)
    ranked = []
    for key, (genre, row) in _editions()[0].items():
        if genre == 'books':
            continue  # A title alone does not establish the family's reading point.
        article = row[language]
        title_words = words(article['title'])
        matches = tokens & (title_words | words(article['aim']))
        if (len(matches) >= 2 and matches & title_words) or article['title'].casefold() in request.casefold():
            ranked.append((len(matches & title_words) * 2 + len(matches), key, row))
    return [fact for _, _, row in sorted(ranked, key=lambda item: (-item[0], item[1]))[:2]
            for fact in _readings(row, language)]


def prepare_library(starter_id):
    match = re.fullmatch(r'AG([0-9]{3})(-listen)?(-ko)?', starter_id)
    found = _editions()[0].get(match[1]) if match else None
    if not found or (match[2] and 'listening' not in found[1]):
        raise ValueError('Choose an available library session.')
    genre, row = found
    ko = bool(match[3])
    language = 'ko' if ko else 'en'
    edition = row['listening'] if match[2] else row
    article = edition[language]
    branches = article['branches']
    skip = ('아이가 이미 짚었거나 다른 궁금증을 따라가면 건너뛰세요.' if ko else
            'Leave this aside if your child has covered it or is pursuing another question.')
    routes = identify_routes([dict(kind=kind, when=when, opening=opening, next=reply, skip_when=skip)
                              for (when, reply), kind, opening in zip(branches, ('QUESTION', 'ACTION'),
                                  (article['opening'], article['explore']))], language)
    readings = [] if match[2] else _readings(row, language)
    guide = dict(minutes=None, materials=(['읽던 책' if ko else 'Your copy of the book'] if genre == 'books' else []),
                 explore=article['explore'], wrap_up=article['finish'])
    brief = dict(schema_version='session.brief.v3', starter_id=starter_id, language=language,
                 title=article['title'], educational_opportunity=article['aim'], opening=article['opening'],
                 session_guide=guide, inquiry_routes=routes, inquiry_route_source='PLANNED',
                 parent_request='', parent_brief=None, origin='SESSION_LIBRARY',
                 parent_briefing=dict(format='one_page', responses=[dict(said=w, reply=r) for w, r in branches]),
                 background_facts=readings, library_id='AG' + row['id'], genre=genre,
                 evidence_status='SETUP_NOT_CONVERSATION_EVIDENCE',
                 use='These are possible directions and published background. Follow the conversation. '
                     'Only actual turns are evidence of what the family said or did.')
    if genre == 'news':
        brief['event_date'] = row['date']
    if genre == 'books':
        brief['book'] = deepcopy(row['book'])
        brief['reading_point'] = row['boundary'][language]
    if 'listening' in row:
        brief['alternate_intent'] = dict(id='AG' + row['id'] + ('' if match[2] else '-listen') + ('-ko' if ko else ''),
            title=(row if match[2] else row['listening'])[language]['title'])
    brief['content_revision'] = _revision(brief)
    return brief
