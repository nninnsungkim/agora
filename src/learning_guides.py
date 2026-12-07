"""Source-adapted and original guided sessions for parent-led inquiry."""

from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from .conundrums import INTERESTS


DIRECTORY = Path(__file__).resolve().parents[1] / 'content' / 'learning_guides'
COLLECTIONS = ('creative_discussion', 'creative_strategy', 'creative_making', 'discussion', 'homeschool')
RIGHTS = {'CC0 1.0', 'CC BY 4.0', 'U.S. public domain', 'Reference only'}
KINDS = {'discussion', 'story', 'math', 'experiment', 'building', 'mystery'}


def _text(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit


def _fields(value, limits):
    return (isinstance(value, dict) and value.keys() == limits.keys()
            and all(_text(value[key], limit) for key, limit in limits.items()))


def _https(value):
    if not _text(value, 500):
        return False
    url = urlsplit(value)
    return url.scheme == 'https' and bool(url.hostname) and not (url.username or url.password)


def _validate(row):
    guide = row['session_guide']
    source = {key: value for key, value in row['source'].items() if key not in ('url', 'rights_url')}
    options = row['prepared_investigations']
    valid = (
        re.fullmatch(r'LG[0-9]{3}', row['id']) and row['kind'] in KINDS and row['interest'] in INTERESTS
        and _text(row['title'], 72) and _text(row['opening'], 400)
        and _text(row['educational_opportunity'], 240)
        and type(row['age_min']) is int and type(row['age_max']) is int
        and 7 <= row['age_min'] <= row['age_max'] <= 11
        and set(guide) == {'minutes', 'materials', 'explore', 'wrap_up'}
        and type(guide['minutes']) is int and 5 <= guide['minutes'] <= 30
        and isinstance(guide['materials'], list) and len(guide['materials']) <= 6
        and all(_text(item, 100) for item in guide['materials'])
        and _text(guide['explore'], 950) and _text(guide['wrap_up'], 450)
        and _fields(source, dict(title=150, publisher=240, rights_label=24, adaptation=450))
        and source['rights_label'] in RIGHTS
        and _https(row['source']['url']) and _https(row['source']['rights_url'])
        and isinstance(options, list) and 1 <= len(options) <= 3
        and all(_fields(option, dict(id=60, distinction=240, move=450, skip_when=280)) for option in options)
        and len({option['id'] for option in options}) == len(options)
    )
    if not valid:
        raise ValueError(f"Invalid learning guide: {row['id']}")


@lru_cache(maxsize=1)
def _catalog():
    rows = {}
    for collection in COLLECTIONS:
        content = json.loads((DIRECTORY / f'{collection}.json').read_text(encoding='utf-8'))
        for row in content:
            _validate(row)
            if row['id'] in rows:
                raise ValueError(f"Duplicate learning guide: {row['id']}")
            rows[row['id']] = row
    return rows


def learning_catalog():
    fields = ('id', 'title', 'kind', 'interest', 'opening', 'age_min', 'age_max')
    return [{**{field: row[field] for field in fields}, 'minutes': row['session_guide']['minutes']}
            for row in _catalog().values()]


def prepare_learning(starter_id):
    row = _catalog().get(starter_id)
    if row is None:
        raise ValueError('Choose an available guided session.')
    revision = sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:16]
    origin = 'SOURCE_INSPIRED_GUIDE' if row['source']['rights_label'] == 'Reference only' else 'SOURCE_ADAPTED_GUIDE'
    from .inquiry_routes import with_inquiry_routes
    return with_inquiry_routes(dict(
        schema_version='session.brief.v3', starter_id=starter_id, content_revision=revision,
        title=row['title'], opening=row['opening'], parent_request='', parent_brief=None,
        origin=origin, evidence_status='SETUP_NOT_CONVERSATION_EVIDENCE',
        educational_opportunity=row['educational_opportunity'],
        session_guide=deepcopy(row['session_guide']), source=deepcopy(row['source']),
        prepared_investigations=deepcopy(row['prepared_investigations']),
        use='The opening and guide are possible starting material. None of the materials, '
        'activities or results should be assumed present or completed. Use the guide only where '
        'it helps the question the child is actually pursuing. Let the child try their own move '
        'before offering a planned clue. Offer the closing activity when the family is ready. '
        'Never treat the guide as evidence of family speech or as verified factual knowledge.',
    ))
