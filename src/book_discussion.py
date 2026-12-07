"""A parent's reading point stays private setup, even for a familiar book."""
from functools import lru_cache
import json
from pathlib import Path
import re

from .inquiry_routes import identify_routes


_GUIDE = Path(__file__).resolve().parents[1] / 'content' / 'learning_guides' / 'home_book.json'
_SOURCES = {
    'page': ('Library of Congress', 'https://www.loc.gov/programs/teachers/getting-started-with-primary-sources/guides/'),
    'web': ('Scholastic', 'https://clubs.scholastic.com/on/demandware.static/-/Sites-master-catalog-rco-us/default/dw81af2029/pdfs/CharlottesWeb_TGwithCCSS.PDF#page=2'),
}


@lru_cache(maxsize=1)
def _editions():
    return json.loads(_GUIDE.read_text(encoding='utf-8'))


def book_readings(language):
    readings = _editions()[language]['readings']
    return tuple(dict(id='home-book-' + key, publisher=publisher, url=url, **readings[key])
                 for key, (publisher, url) in _SOURCES.items())


def _at_first_message(note):
    """Offer a scene-specific reading only with a recognizable title AND landmark."""
    plain = note.casefold().replace('’', "'")
    title = re.search(r"\bcharlotte'?s web\b|샬롯의\s*거미줄", plain)
    if not title:
        return False
    scene = plain[:title.start()] + ' ' + plain[title.end():]
    if re.search(r"\b(?:before|until|not|never|haven't|hasn't|didn't|spoilers?|tomorrow|"
                 r"predict\w*|second|third|fourth|next|later|terrific|radiant|humble)\b|"
                 r"아직|예상|스포|(?:두|세|네)\s*번째|다음|나중|눈부신|겸손|근사한|"
                 r"안\s*(?:읽|나오|나왔|봤)|못\s*(?:읽|봤)|(?:나오기|나타나기|읽기)\s*전", scene):
        return False
    if re.search(r'\bsome pig\b|\bfirst (?:web )?message\b', scene):
        return True
    first = re.search(r'\bfirst\b|처음|첫', scene)
    web = re.search(r'\bweb\b|거미줄', scene)
    words = re.search(r'\b(?:words?|message|writing)\b|글씨|글자|글귀|글이|낱말', scene)
    return bool(first and web and words)


def book_session(note, language='en', preferences=None):
    edition = _editions()[language]
    ko = language == 'ko'
    parts = re.split(r'\s*[—–]\s*|\s+-\s+|[:,]\s+|：|\n', note, maxsplit=1)
    # A parent can also type conversationally with no separator. Keep those words
    # in the shelf title so plans for unfamiliar books are distinguishable.
    title = parts[0].strip() or note
    if len(title) > 60:
        title = title[:59].rstrip() + '…'
    # Only use the visual route when the parent mentions a visual in the scene.
    what_they_read = parts[-1]
    visual = re.search(r'\b(?:photo(?:graph)?s?|illustrations?|diagrams?|maps?)\b|사진|지도|도표|삽화',
                       what_they_read, re.I)
    which = 'web' if _at_first_message(note) else 'picture' if visual else 'page'
    if which != 'web' and len(parts) == 2:
        from .session_library import at_published_page
        pinned = at_published_page(parts[0], parts[1], language)
        if pinned:
            candidate = {key:pinned[key] for key in ('title','opening','session_guide','educational_opportunity',
                         'inquiry_routes','parent_briefing','background_facts')}
            candidate['session_guide']['minutes'] = (preferences or {}).get('minutes')
            return candidate
    copy = edition[which]
    readings = book_readings(language)
    return dict(title=copy.get('title', title), opening=copy['opening'],
                session_guide=dict(minutes=(preferences or {}).get('minutes', 10),
                                   materials=['읽던 책'] if ko else ['Your copy of the book'],
                                   explore=copy['explore'], wrap_up=copy['wrap_up']),
                educational_opportunity=copy['educational_opportunity'],
                inquiry_routes=identify_routes(copy['routes'], language),
                parent_briefing=dict(format='one_page', responses=copy['responses']),
                background_facts=list(reversed(readings)) if which == 'web' else [readings[0]])
