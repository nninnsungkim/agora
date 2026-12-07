"""Reviewed, reusable investigations for exact published lesson editions."""
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path

from .ede.contracts import validate
from .session_preparation import MEANING_UNITS, material_from_output, material_version


PUBLIC_CATALOG_PREPARATION = 'PUBLIC_CATALOG'
FILE = Path(__file__).resolve().parents[1] / 'content' / 'catalog' / 'preparation.json'


@lru_cache(maxsize=1)
def _editions():
    return json.loads(FILE.read_text(encoding='utf-8'))


@lru_cache(maxsize=128)
def _material(selector, revision, reading_ids):
    try:
        row = _editions().get(selector)
        if not row or row['content_revision'] != revision:
            return None
        investigations = row['investigations']
        cited = {fact['reading_id'] for option in investigations for fact in option['fact_questions']}
        if not cited or not cited.issubset(reading_ids):
            return None
        payload = [{key:value for key,value in option.items() if key != 'answer_units'} for option in investigations]
        options = material_from_output(dict(glossary=[], investigations=payload),
                                       [dict(id=key) for key in reading_ids])
        if len(options) != len(investigations):
            return None
        for option, original in zip(options, investigations):
            if 'answer_units' in original:
                validate(original['answer_units'], MEANING_UNITS)
                option['answer_units'] = deepcopy(original['answer_units'])
        return options, material_version(options)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # Optional material can be held while its lesson stays available.
        return None


def attach_catalog_preparation(brief):
    """Only call on the server's unedited edition as resolved from the public index."""
    selector = brief['starter_id']
    if brief.get('origin') != 'SESSION_LIBRARY' or not brief.get('catalog_revision'):
        return brief
    revision = brief['content_revision']
    reading_ids = tuple(row['id'] for row in brief.get('background_facts', ()))
    material = _material(selector, revision, reading_ids)
    if material is None:
        return brief
    options, version = material
    return dict(brief, prepared_investigations=deepcopy(options), plan_preparation=dict(
        id=f'catalog:{selector}:{revision}', version=version, origin=PUBLIC_CATALOG_PREPARATION))
