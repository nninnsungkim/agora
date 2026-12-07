"""Versioned, authored starting situations for the existing Guided coach.

No model calls, child profiling, or fabricated conversation turns. Selection
uses an explicit interest; presentation changes how a family explores the same
problem, never its constraints or an alleged correct answer.
"""
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / 'content' / 'conundrums' / 'catalog.jsonl'
SETTINGS = CATALOG.with_name('settings.json')
VERSION = 'conundrums.v1'
APPROACHES = ('talk', 'draw', 'try')
FEATURED = ('LA012', 'LA022', 'LA031', 'LA042', 'LA051', 'LA071')
STOP_WORDS = set('a an the my our kid kids child children likes like loves love interested in about and or is are to of i we today'.split())
INTERESTS = {
    'community': ('town', 'city', 'community', 'school', 'rules', 'fairness'),
    'games': ('game', 'games', 'minecraft', 'roblox', 'sport', 'sports', 'soccer', 'football', 'chess'),
    'animals': ('animal', 'animals', 'pet', 'pets', 'dinosaur', 'dinosaurs', 'fossil', 'wildlife',
                'fish', 'shark', 'sharks', 'aquarium'),
    'space': ('space', 'planet', 'planets', 'rocket', 'astronaut', 'alien', 'moon',
              'mars', 'rover', 'rovers', 'telescope', 'telescopes', 'astronomy'),
    'inventions': ('robot', 'robots', 'invent', 'invention', 'inventions', 'engineering', 'building', 'lego', 'machine'),
    'stories': ('story', 'stories', 'book', 'books', 'art', 'drawing', 'music', 'film', 'comic', 'comics'),
    'nature': ('nature', 'garden', 'gardening', 'ocean', 'environment', 'weather', 'plants'),
    'technology': ('ai', 'computer', 'computers', 'coding', 'technology', 'internet', 'video'),
    'teams': ('friend', 'friends', 'team', 'teams', 'club', 'clubs', 'friendship'),
    'everyday': ('food', 'cooking', 'travel', 'money', 'shopping', 'family', 'design'),
}
FIELDS = {'id', 'title', 'interest', 'situation', 'question', 'kid_opening', 'tension',
          'perspectives', 'twist', 'coach_focus', 'try_it'}


def validate(rows):
    if len(rows) != 100:
        raise ValueError('The first collection must contain exactly 100 conundrums.')
    ids, titles = set(), set()
    for row in rows:
        if set(row) != FIELDS:
            raise ValueError('Unexpected or missing conundrum fields.')
        opening = row['kid_opening']
        if not isinstance(opening, str) or not 1 <= len(opening.split()) <= 25:
            raise ValueError('The first question must fit in 25 words.')
        if not re.fullmatch(r'LA\d{3}', row['id']) or row['id'] in ids:
            raise ValueError('Duplicate or invalid conundrum ID.')
        if row['title'] in titles or row['interest'] not in INTERESTS:
            raise ValueError('Duplicate title or unsupported interest.')
        for field in FIELDS - {'perspectives'}:
            if not isinstance(row[field], str) or not row[field].strip() or len(row[field]) > 1200:
                raise ValueError('Invalid conundrum text: ' + field)
        if (not isinstance(row['perspectives'], list) or len(row['perspectives']) != 2
                or len(set(row['perspectives'])) != 2
                or any(not isinstance(p, str) or not 10 <= len(p) <= 500 for p in row['perspectives'])):
            raise ValueError('Two distinct starting perspectives are required.')
        ids.add(row['id']); titles.add(row['title'])
    if ids != {f'LA{i:03}' for i in range(1, 101)}:
        raise ValueError('The first collection must have stable LA001–LA100 IDs.')


@lru_cache(maxsize=1)
def _catalog():
    rows = [json.loads(line) for line in CATALOG.read_text(encoding='utf-8').splitlines() if line.strip()]
    validate(rows)
    return sorted(rows, key=lambda row: row['id'])


@lru_cache(maxsize=1)
def _settings():
    variants=json.loads(SETTINGS.read_text(encoding='utf-8'))
    for cid, settings in variants.items():
        if cid not in {r['id'] for r in _catalog()}:
            raise ValueError('Setting points to an unknown conundrum.')
        for theme, changes in settings.items():
            if (theme not in INTERESTS or 'kid_opening' not in changes
                    or set(changes)-{'title','situation','question','kid_opening','try_it','twist'}):
                raise ValueError('Unsupported scenario adaptation.')
            if any(not isinstance(v,str) or not 1<=len(v)<=1200 for v in changes.values()):
                raise ValueError('Invalid setting text.')
            if not 1 <= len(changes['kid_opening'].split()) <= 25:
                raise ValueError('The adapted first question must fit in 25 words.')
    return variants


def catalog(interest=''):
    if not isinstance(interest, str) or len(interest) > 100:
        raise ValueError('Use an interest of at most 100 characters.')
    words = set(re.findall(r'[a-z0-9]+', interest.lower())) - STOP_WORDS
    groups = {group for group, aliases in INTERESTS.items() if words.intersection(aliases)}
    scored = []
    for row in _catalog():
        local = set(re.findall(r'[a-z0-9]+', row['title'].lower() + ' ' + row['situation'].lower()))
        score = 4 * (row['interest'] in groups) + len(words.intersection(local))
        score += 2 * bool(groups.intersection(_settings().get(row['id'],{})))
        scored.append((score, row))
    scored.sort(key=lambda item: (-item[0],
        FEATURED.index(item[1]['id']) if item[1]['id'] in FEATURED else 100, item[1]['id']))
    return dict(schema_version=VERSION, review_status='DRAFT_FOR_FAMILY_REVIEW',
        total=len(scored), matched=bool(words and scored[0][0]),
        selection_basis='EXPLICIT_INTEREST_ONLY' if words else 'BROWSE',
        interests=list(INTERESTS), approaches=list(APPROACHES),
        items=[dict(deepcopy(row), interest_match=bool(score),
                    settings=deepcopy(_settings().get(row['id'],{}))) for score, row in scored])


def prepare(selection):
    """Only server-owned content enters the brief; client text is not a prompt."""
    if selection is None:
        return None
    if not isinstance(selection, dict) or set(selection) - {'id', 'approach', 'setting'}:
        raise ValueError('Choose a conundrum ID and an approach.')
    approach = selection.get('approach', 'talk')
    if approach not in APPROACHES:
        raise ValueError('Choose talk, draw, or try.')
    cid = selection.get('id')
    if not isinstance(cid, str):
        raise ValueError('Choose a conundrum ID.')
    row = next((r for r in _catalog() if r['id'] == cid), None)
    if row is None:
        raise ValueError('Unknown conundrum.')
    row=deepcopy(row)
    setting=selection.get('setting','original')
    if not isinstance(setting,str):raise ValueError('Unknown scenario setting.')
    if setting!='original':
        variant=_settings().get(row['id'],{}).get(setting)
        if not variant:raise ValueError('Unknown scenario setting.')
        row.update(variant)
    revision = sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:16]
    opening = {'talk': row['question'],
        'draw': 'Sketch two ways this could work. Point to who gains and what each version gives up. ' + row['question'],
        'try': row['try_it']}[approach]
    hints = (['Does the museum have to choose just one?',
              'What should someone know for sure when they see the picture?']
             if cid == 'LA026' and setting == 'original' else [])
    from .inquiry_routes import with_inquiry_routes
    return with_inquiry_routes(dict(schema_version='session.brief.v1', catalog_version=VERSION,
        conundrum_id=row['id'], content_revision=revision, title=row['title'],
        evidence_status='AUTHORED_HYPOTHETICAL_NOT_CONVERSATION_EVIDENCE',
        review_status='DRAFT_FOR_FAMILY_REVIEW', approach=approach, setting=setting,
        situation=row['situation'], question=row['question'], first_move=opening,
        **({'kid_opening': row['kid_opening']} if approach == 'talk' else {}),
        **({'stuck_help': hints} if hints else {}),
        investigation=row['twist'] if approach == 'try' else row['try_it'],
        competing_considerations=row['tension'], possible_perspectives=deepcopy(row['perspectives']),
        educational_opportunity=row['coach_focus'],
        use='These are fictional premises and optional paths, not observed child behavior, '
            'verified real-world facts, or an answer key. Follow the actual conversation; '
            'the child may reject the framing or invent another option. Cite actual turns for guidance.'))


def export_markdown(path):
    lines = ['# Agora — 100 original conundrums', '',
        'Original Agora scenarios, informed by the Ad Astra / Astra Nova approach. '
        'Not affiliated with or endorsed by those schools. All premises are fictional. '
        'Drafts for family review; no child engagement or educational effectiveness claim.', '',
        'Pick an interest, then Talk, Sketch, or Try it. The two perspectives are openings, '
        'not exhaustive choices. Optional twists are for a later moment, never a required script. '
        'Paper and tokens are optional; model activities on the table rather than enacting risks.', '']
    lines += ['## Browse the collection', '', '| ID | Title | Interest |', '|---|---|---|']
    lines += [f"| {r['id']} | {r['title']} | {r['interest']} |" for r in _catalog()]
    lines += ['']
    for row in _catalog():
        lines += [f"## {row['id']} · {row['title']}", '', f"Interest: {row['interest']}", '',
            row['situation'], '', '**Start:** ' + row['question'], '',
            '**What makes it difficult:** ' + row['tension'], '',
            '**Two defensible starting positions:**', '',
            *['- ' + p for p in row['perspectives']], '',
            '**Try it:** ' + row['try_it'], '', '**Optional complication:** ' + row['twist'], '',
            '**Opportunity for the coach:** ' + row['coach_focus'], '']
        for theme,changes in _settings().get(row['id'],{}).items():
            lines += [f"**Optional {theme} setting — {changes['title']}:**", '',changes['situation'],'',
                '**Start:** '+changes['question'],'','**Try it:** '+changes['try_it'],'']
    Path(path).write_text('\n'.join(lines), encoding='utf-8')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--export')
    args = parser.parse_args()
    validate(_catalog())
    if args.export:
        export_markdown(args.export)
    print('100 authored conundrums structurally valid; educational quality not established.')
