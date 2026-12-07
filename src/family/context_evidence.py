"""Bounded source exchanges for historical context, without model inference."""
from collections import defaultdict
import re
from sqlalchemy import select

from .evidence import reliable_source
from .models import sessions


MAX_NEIGHBORS = 8
GENERAL_TERMS = frozenset("""
    again also another answer asked before being both change changed child children
    compare comparing conversation could daughter did does doing even find first from give going
    good have here just keep know last later learn like look make might more much need
    next only other parent people question really same session should show some take
    talk tell than that them then there these they thing think this time today topic
    try trying turn used using very want were what when where which while will with
    would your after because about
    같이 거기 여기 그래서 그리고 그런데 어떻게 무엇 이번 저번 오늘 내일 나중 다음
""".split())
KOREAN_PARTICLE = re.compile(r'([가-힣]{2,})(?:에서|에게|까지|으로|처럼|하고|에는|만|은|는|이|가|을|를|에|와|과|도|로|의)$')
WORDS = re.compile(r"\b[^\W\d_]{4,}\b")
HANGUL = re.compile('[가-힣]')
KOREAN_WORDS = re.compile('[가-힣]{2,}')


def specific_terms(text):
    """Normalize enough to match literal evidence without rewarding conversational glue."""
    ascii_text = text.isascii()
    words = WORDS.findall(text.casefold())
    english = {word[:-1] if len(word) > 4 and word.endswith('s')
            and not word.endswith(('ss', 'us', 'is')) else word
            for word in words if word not in GENERAL_TERMS and (ascii_text or not HANGUL.search(word))}
    if ascii_text:
        return english - GENERAL_TERMS
    korean = {KOREAN_PARTICLE.sub(r'\1', word) for word in KOREAN_WORDS.findall(text)}
    return (english | korean) - GENERAL_TERMS


def relevance(query, terms):
    if any('@'+term in terms for term in query):
        return 2 + len(query & terms)
    shared = len(query & terms)
    return shared if query and shared >= min(2, len(query)) else 0


def tag_terms(row):
    """Only explicit index terms qualify for single-anchor matching."""
    terms = specific_terms(' '.join([*row.get('topics',()),*row.get('aliases',())]))
    return {'@'+term for term in terms}


def attach_tags(connection, family, rows):
    if not rows:
        return
    from .models import claim_topics
    by_id={row['id']:row for row in rows}
    for row in connection.execute(select(claim_topics).where(
            claim_topics.c.family_id==family,claim_topics.c.claim_id.in_(by_id))).mappings():
        by_id[row['claim_id']].update(topics=row['topics'],aliases=row['aliases'])


def observed_at(source):
    return None if source.get('data', {}).get('date_unknown') else source['occurred_at']


def source_order(source):
    """Stored UTC event time first; deterministic ties retain source identity."""
    data = source.get('data', {})
    start = data.get('start_ms')
    end = data.get('end_ms')
    return (observed_at(source) or '', start if type(start) is int else 0,
            end if type(end) is int else 0, source['id'])


def historical_transcript_ids(repo, family, rows, child_id, parent_id, *, exclude_session, at):
    """A parent's voice alone must not join different children's sessions."""
    session_ids = {row['session_id'] for row in rows if row['kind'] == 'TRANSCRIPT'
                   and row['session_id'] and row['family_id'] == family}
    if not session_ids:
        return set()
    with repo.transaction() as connection:
        repo._family(connection, family)
        query = select(sessions.c.id).where(sessions.c.family_id == family,
            sessions.c.id.in_(session_ids), sessions.c.status == 'ENDED',
            sessions.c.child_id == child_id, sessions.c.parent_id == parent_id,
            sessions.c.created_at <= at)
        if exclude_session is not None:
            query = query.where(sessions.c.id != exclude_session)
        ended = set(connection.execute(query).scalars())
    allowed = set()
    for row in rows:
        data = row.get('data', {})
        owner = child_id if data.get('speaker') == 'CHILD' else parent_id
        if (row['kind'] == 'TRANSCRIPT' and row['family_id'] == family
                and row['session_id'] in ended and owner is not None
                and row['subject_id'] == owner and not row.get('deleted')
                and not data.get('date_unknown') and row['occurred_at'] <= at
                and reliable_source(row)):
            allowed.add(row['id'])
    return allowed


def surrounding_source_ids(rows, seed_ids, eligible_ids):
    """Add at most one actual turn either side, capped across all seeds.

    Ineligible turns retain their place in the exchange. Skipping an uncertain
    neighbor never promotes a more distant turn into its place.
    """
    grouped = defaultdict(list)
    for row in rows:
        if row['kind'] == 'TRANSCRIPT' and row['session_id']:
            grouped[row['session_id']].append(row)
    neighbors = set()
    anchors = []
    for group in grouped.values():
        group.sort(key=source_order)
        for index, row in enumerate(group):
            if row['id'] in seed_ids and row['id'] in eligible_ids:
                anchors.append((row, group, index))
    for _, group, index in sorted(anchors, key=lambda value: source_order(value[0]), reverse=True):
        for position in (index - 1, index + 1):
            if not 0 <= position < len(group):
                continue
            candidate = group[position]['id']
            if candidate in eligible_ids and candidate not in seed_ids:
                neighbors.add(candidate)
                if len(neighbors) >= MAX_NEIGHBORS:
                    return neighbors
    return neighbors
