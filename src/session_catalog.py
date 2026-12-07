"""A bilingual discovery index over the existing, independently versioned lesson loaders.

The work ID identifies a public lesson; only the localized starter ID selects a plan.
Private starter and saved-plan IDs never enter this index. Changes to one original
edition suspend the pair from discovery until its pins are updated together.
"""
import csv
from copy import deepcopy
from datetime import date
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from . import conundrums, everyday_starters, learning_guides, session_library


DIRECTORY = Path(__file__).resolve().parents[1] / 'content' / 'catalog'
TOPICS = {
    'animals': ('Animals', '동물'), 'art': ('Art', '예술'),
    'community': ('Community', '함께 사는 사회'), 'environment': ('Environment', '환경'),
    'everyday': ('Everyday life', '일상'), 'food': ('Food', '음식'),
    'games': ('Games', '게임'), 'history': ('History', '역사'),
    'inventions': ('Inventions', '발명'), 'language': ('Language', '말과 글'),
    'light': ('Light', '빛'), 'math': ('Math', '수학'), 'nature': ('Nature', '자연'),
    'school': ('School', '학교'), 'sound': ('Sound', '소리'), 'space': ('Space', '우주'),
    'sports': ('Sports', '스포츠'), 'stories': ('Stories', '이야기'),
    'technology': ('Technology', '기술'), 'transport': ('Getting around', '교통'),
    'water': ('Water', '물'), 'weather': ('Weather', '날씨'),
}
ACTIVITIES = {
    'compare': ('Compare', '견줘 보기'), 'design': ('Design', '만들고 설계하기'),
    'experiment': ('Try an experiment', '시험해 보기'), 'explain': ('Explain', '설명하기'),
    'infer': ('Follow the evidence', '단서 따라가기'), 'interpret': ('Interpret', '뜻 풀기'),
    'observe': ('Look closely', '자세히 보기'), 'perspective': ('Switch roles', '입장 바꾸기'),
    'predict': ('Make a prediction', '예측하기'), 'prioritize': ('Set priorities', '우선순위 정하기'),
    'revise': ('Rethink an idea', '생각 고치기'),
}
_GENRE_KINDS = dict(phenomena='experiment', dilemmas='conundrum', concepts='discussion',
                    history='discussion', books='story', news='discussion')
GENRES = (*session_library.GENRES, ('first_sessions', 'Try a first session', '처음 해보는 수업'))
_LANGUAGES = ('en', 'ko')


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':')).encode()).hexdigest()[:16]


def _read_rows(filename):
    with (DIRECTORY / filename).open(encoding='utf-8-sig', newline='') as stream:
        result = {}
        for row in csv.DictReader(stream, delimiter='\t'):
            work = row['catalog_id']
            if work in result:
                raise ValueError(f'{filename} contains duplicate catalog ID {work}')
            result[work] = row
        return result


def _tags(row, key, vocabulary):
    values = row[key].split()
    if not values or len(set(values)) != len(values) or not all(x in vocabulary for x in values):
        raise ValueError(f'Invalid {key} for {row["catalog_id"]}: {values}')
    return values


def _legacy_editions():
    groups = {}
    for language in _LANGUAGES:
        groups[language] = {r['id']: r for r in (
            *everyday_starters.everyday_catalog(language),
            *everyday_starters.first_session_catalog(language),
            *everyday_starters.conundrum_library(language))}
    return groups


def _reference_only(publisher, url):
    return dict(publisher=publisher, url=url, use='reference_link')


def _r09_pair(work_id, genre, row, pin):
    """Read discovery fields directly from the source; no plan assembly on home open."""
    if (pin['en_id'], pin['ko_id']) != (work_id, work_id + '-ko'):
        raise ValueError(f'Incorrect library selectors for {work_id}')
    if _digest(row) != pin['source_revision']:
        return None
    references = [_reference_only(src['publisher'], src['url']) for src in row['sources']]
    pair = {}
    for language in _LANGUAGES:
        edition = row[language]
        item = dict(title=edition['title'], opening=edition['opening'], issue=edition['aim'],
                    kind=_GENRE_KINDS[genre], genre=genre, rights_basis='agora_lesson_with_references',
                    references=references)
        if genre == 'books':
            item.update(book=row['book'], reading_point=row['boundary'][language])
        if genre == 'news':
            item['date'] = row['date']
        if pin['adaptation_source'] != '-':
            # Carry the project's recorded permission for the exact upstream scenario.
            selector = pin['adaptation_source'] + ('-ko' if language == 'ko' else '')
            source = everyday_starters.prepare_everyday(selector).get('source', {})
            if not source.get('rights_label') or source.get('url') not in {s['url'] for s in references}:
                return None
            item.update(source=source, rights_basis=source['rights_label'])
        pair[language] = item
    return pair


def _legacy_pair(rows, pin):
    if any(pin[language + '_id'] not in rows[language] for language in _LANGUAGES):
        return None
    if _digest([pin[lang + '_revision'] for lang in _LANGUAGES]) != pin['source_revision']:
        raise ValueError(f'Inconsistent legacy edition pins for {pin["catalog_id"]}')
    pair = {}
    for language in _LANGUAGES:
        starter = pin[language + '_id']
        row = rows[language][starter]
        brief = everyday_starters.prepare_everyday(starter)
        if brief['content_revision'] != pin[language + '_revision']:
            return None
        item = dict(title=row['title'], opening=brief['opening'], issue=brief['educational_opportunity'],
                    kind=row['kind'], genre=pin['genre'],
                    references=[_reference_only(f['publisher'], f['url']) for f in brief.get('background_facts', [])
                                if f.get('publisher') and f.get('url')], rights_basis='agora_lesson')
        if brief.get('source'):
            item['source'] = brief['source']
            item['rights_basis'] = brief['source']['rights_label']
            if 'parent_briefing' in brief and brief['parent_briefing'].get('choices'):
                question = next((r for r in brief['inquiry_routes'] if r['kind'] == 'QUESTION'), None)
                if question:
                    item['issue'] = question['next']
        pair[language] = item
    return pair


@lru_cache(maxsize=1)
def _index():
    metadata = _read_rows('works.tsv')
    pins = _read_rows('editions.tsv')
    if metadata.keys() != pins.keys():
        raise ValueError('Catalog metadata and edition pins must name the same works.')
    legacy = _legacy_editions()
    library, _ = session_library._editions()
    public = {language: {} for language in _LANGUAGES}
    identities = {}
    audit = {}
    reserved = set()
    for work_id, meta in metadata.items():
        pin = pins[work_id]
        selectors = [pin[lang + '_id'] for lang in _LANGUAGES]
        if len(set(selectors)) != 2 or reserved.intersection(selectors):
            raise ValueError(f'Conflicting catalog selectors for {work_id}')
        reserved.update(selectors)
        topics = _tags(meta, 'topic_tags', TOPICS)
        activities = _tags(meta, 'activity_tags', ACTIVITIES)
        if not all(meta['action_' + lang].strip() for lang in _LANGUAGES):
            raise ValueError(f'Missing child activity for {work_id}')
        if work_id.startswith('AG'):
            found = library.get(work_id[2:])
            pair = _r09_pair(work_id, *found, pin) if found and found[0] == pin['genre'] else None
        else:
            pair = _legacy_pair(legacy, pin)
        if pair is None:
            audit[work_id] = dict(status='held', reason='edition_changed_or_unavailable', selectors=selectors)
            continue
        pair_revision = _digest([pin, meta])
        for i, language in enumerate(_LANGUAGES):
            starter = selectors[i]
            item = dict(**pair[language], id=starter, catalog_id=work_id, catalog_revision=pair_revision,
                        content_revision=pin[language + '_revision'], topic_tags=topics, activity_tags=activities,
                        activity_label=meta['action_' + language], interest=topics[0],
                        topic_labels=[TOPICS[k][i] for k in topics], activity_labels=[ACTIVITIES[k][i] for k in activities],
                        open_mode='in_app', publication_status='published')
            public[language][work_id] = item
            identities[starter] = work_id
            if work_id.startswith('AG') and 'listening' in library[work_id[2:]][1]:
                variant = work_id + '-listen' + ('-ko' if language == 'ko' else '')
                identities[variant] = work_id
        audit[work_id] = dict(status='published', reason=pair['en']['rights_basis'], selectors=selectors)

    for key in library:
        work = 'AG' + key
        if work not in audit:
            audit[work] = dict(status='held', reason='unreviewed_edition_pair', selectors=[work, work + '-ko'])
    return public, identities, audit


@lru_cache(maxsize=1)
def _legacy_dispositions():
    """Do not load old English guide and draft catalogs on the home request."""
    audit = {}
    reserved = {s for pin in _read_rows('editions.tsv').values() for s in [pin['en_id'], pin['ko_id']]}
    legacy = _legacy_editions()
    for language in _LANGUAGES:
        for selector in legacy[language]:
            if selector not in reserved:
                reason = 'missing_adaptation_credit' if selector == 'EA103-ko' else 'unreviewed_edition_pair'
                audit[selector] = dict(status='held', reason=reason, selectors=[selector])
    for item in learning_guides.learning_catalog():
        reason = 'korean_adaptation_credit_pending' if item['id'] == 'LG102' else 'no_reviewed_korean_edition'
        audit[item['id']] = dict(status='held', reason=reason, selectors=[item['id']])
    for item in conundrums.catalog()['items']:
        audit[item['id']] = dict(status='archive', reason='english_draft', selectors=[item['id']])
    return audit


def canonical_catalog_id(selector):
    """Return a public work only for a recognized selector of an eligible pair."""
    return _index()[1].get(selector) if isinstance(selector, str) else None


def catalog_identity(selector):
    work = canonical_catalog_id(selector)
    if not work:
        return {}
    item = _index()[0]['en'][work]
    return dict(catalog_id=work, catalog_revision=item['catalog_revision'])


def catalog_items(language, *, today=None):
    public = _index()[0][language]
    current = today or date.today()
    rows = deepcopy(list(public.values()))
    for item in rows:
        stamp = item.get('date')
        if stamp:
            item['recent'] = len(stamp) == 10 and 0 <= (current - date.fromisoformat(stamp)).days < 7
    return rows


def catalog_shelf(language, *, today=None):
    groups = {g: dict(genre=g, title=ko if language == 'ko' else en, items=[])
              for g, en, ko in GENRES}
    for item in catalog_items(language, today=today):
        groups[item['genre']]['items'].append(item)
    return [group for group in groups.values() if group['items']]


def catalog_audit():
    """Per-work/selector disposition; held legacy editions do not count as published pairs."""
    return deepcopy({**_legacy_dispositions(), **_index()[2]})


@lru_cache(maxsize=1)
def _external_sources():
    """These are the originals that inspired archived guides, not translated lessons."""
    sources = {}
    for row in learning_guides.learning_catalog():
        source = learning_guides.prepare_learning(row['id'])['source']
        if source['rights_label'] == 'Reference only':
            sources[source['url']] = dict(title=source['title'], publisher=source['publisher'],
                url=source['url'], language='en', open_mode='external')
    return list(sources.values())


def catalog_external_sources():
    return deepcopy(_external_sources())
