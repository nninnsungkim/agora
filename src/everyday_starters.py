"""Authored ways to start talking, imagining, designing, or testing together."""

from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path


_STARTERS = (
    dict(
        id='EA001', title='A word you hear everywhere', kind='mystery', interest='stories',
        opening='Have you ever learned a new word and then heard it everywhere? What do you think changed?',
        investigation='Are people saying it more, or are you noticing it more? '
        'What could we count tomorrow to tell?',
    ),
    dict(
        id='EA002', title='The room after lights-out', kind='mystery', interest='nature',
        opening='When the lights go out, why can you sometimes see more of the room a little later?',
        investigation='Did the room change, or did your eyes? '
        'What if you covered one eye before the lights went out?',
    ),
    dict(
        id='EA003', title='The missing puddle', kind='mystery', interest='everyday',
        opening='Say there was a puddle here this morning and now it’s gone. Where could the water have gone?',
        investigation='If the water went into the dirt, what would you expect on the pavement next to it? '
        'If they think it dried in the sun, ask where they would still look for water.',
    ),
    dict(
        id='EA004', title='The dog with the wrong sock', kind='perspective', interest='animals',
        opening='Imagine a dog comes home with a sock nobody recognizes. How would the dog tell the story?',
        investigation='One of you can be the dog and the other the sock’s owner. '
        'Could both of you tell the truth and still tell different stories?',
    ),
    dict(
        id='EA005', title='The part the book left out', kind='perspective', interest='stories',
        opening='Think of a bit in a story where someone did something strange. What might they have known that you didn’t?',
        investigation='What might have happened just before that page? '
        'Read the next line together and see if the missing scene fits.',
    ),
    dict(
        id='EA006', title='A thump in the night', kind='perspective', interest='everyday',
        opening='Imagine we both hear a loud thump at night. Why might one of us go look while the other goes back to sleep?',
        investigation='Maybe one of us has heard the cat knock a shoe off the shelf before. '
        'What else could you hear that would make you get up?',
    ),
    dict(
        id='EA007', title='A sign with no words', kind='building', interest='community',
        opening='How could we tell a visitor where to leave their shoes if our sign couldn’t use any words?',
        investigation='Draw the sign, then let someone follow it without a hint. '
        'If the shoes end up in the wrong place, which part of the sign would you change?',
    ),
    dict(
        id='EA008', title='A ride across the table', kind='building', interest='inventions',
        opening='How could we give a sock a ride across the table without picking it up?',
        investigation='Pick a spot where the sock should stop. '
        'If it goes too far or falls short, what would you change for the next delivery?',
    ),
    dict(
        id='EA009', title='Learn the game by watching', kind='building', interest='games',
        opening='Could you make up a game that I could learn just by watching one turn?',
        investigation='Watch your child play the first turn. Take the next turn as you understood it. '
        'If you play it differently, would they change the rule or show the move another way?',
    ),
    dict(
        id='EA010', title='Five words to remember', kind='experiment', interest='stories',
        opening='Would you remember five words better if they were in a tiny story? Want to try it?',
        investigation='Try two lists of familiar words. Tell a story with one list and read the other aloud. '
        'Would you get the same result if you switched the lists?',
    ),
    dict(
        id='EA011', title='A whisper across the room', kind='experiment', interest='everyday',
        opening='What would make my whisper easier to understand: if I moved closer or if I said it more slowly?',
        investigation='Pick one thing to change first: how far apart you stand or how slowly you speak. '
        'Whisper a fresh phrase each time so the listener has to hear it.',
    ),
    dict(
        id='EA012', title='A minute without a clock', kind='experiment', interest='games',
        opening='If you couldn’t see a clock, how would you tell when a minute was up?',
        investigation='Try it once in silence, then again while one of you tells a story. '
        'If the guesses change, how could you find out why?',
    ),
)
_BY_ID = {starter['id']: starter for starter in _STARTERS}
CONTENT = Path(__file__).resolve().parents[1] / 'content' / 'everyday_starters'


@lru_cache(maxsize=1)
def _korean_starters():
    return {row['id']: row for row in json.loads((CONTENT/'ko.json').read_text(encoding='utf-8'))}


@lru_cache(maxsize=1)
def _first_sessions():
    return json.loads((CONTENT/'problem_first.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def _conundrums():
    return json.loads((CONTENT/'conundrums.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def moon_sessions():
    return json.loads((CONTENT/'moon.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=2)
def _published_conundrums(language):
    from .published_conundrums import published_plans

    return published_plans(language)


def _guide_card(row):
    card = dict(id=row['id'], title=row['title'], kind=row['kind'], interest=row['interest'],
                opening=row['opening'], minutes=row['session_guide']['minutes'])
    if row.get('source'):
        card['source'] = deepcopy(row['source'])
    if 'age_range' in row:
        card['age_range'] = list(row['age_range'])
    return card


def first_session_catalog(language):
    return [_guide_card(row) for row in _first_sessions()[language]]


def featured_conundrums(language):
    return [_guide_card(row) for row in _conundrums()[language]]


def conundrum_library(language):
    originals = (dict(row, age_range=(7, 11)) for row in _conundrums()[language])
    return [_guide_card(row) for row in (*_published_conundrums(language), *originals)]


def _starters(language):
    originals = _korean_starters() if language == 'ko' else _BY_ID
    library = (moon_sessions()[language], *_first_sessions()[language], *_conundrums()[language], *_published_conundrums(language))
    return {**originals, **{row['id']: row for row in library}}


def everyday_catalog(language='en'):
    moon = _guide_card(moon_sessions()[language])
    if language == 'ko':
        return [_guide_card(row) for row in _korean_starters().values()] + [moon]
    return [dict(row) for row in _STARTERS] + [moon]


def prepare_everyday(starter_id):
    if not isinstance(starter_id, str):
        raise ValueError('Choose an available starter.')
    korean = starter_id.endswith('-ko')
    language = 'ko' if korean else 'en'
    catalog = _starters(language)
    if starter_id not in catalog:
        raise ValueError('Choose an available starter.')
    row = catalog[starter_id]
    revision = sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:16]
    brief = dict(
        schema_version='session.brief.v3', starter_id=starter_id, content_revision=revision,
        title=row['title'], opening=row['opening'], parent_request='', parent_brief=None,
        origin='AUTHORED_STARTER', evidence_status='SETUP_NOT_CONVERSATION_EVIDENCE',
        use='The opening is authored setup. The parent-only investigation is an optional direction. '
        'Neither is evidence of what the child heard, said, did or decided. Follow the child’s ideas '
        'and cite actual conversation turns for coaching.',
    )
    if korean:
        brief['language'] = language
    if row.get('source'):
        brief['source'] = deepcopy(row['source'])
    for field in ('kid_opening', 'parent_briefing', 'background_facts'):
        if field in row:
            brief[field] = deepcopy(row[field])
    if 'session_guide' in row:
        brief.update(session_guide=deepcopy(row['session_guide']), educational_opportunity=row['educational_opportunity'])
    else:
        brief['investigation'] = row['investigation']
    from .inquiry_routes import identify_routes, with_inquiry_routes
    if 'inquiry_routes' in row:
        brief.update(inquiry_routes=identify_routes(row['inquiry_routes'], language), inquiry_route_source='PLANNED')
    return with_inquiry_routes(brief)
