"""Rank published sessions on shared topic/activity tags and validated family evidence."""
from dataclasses import dataclass
import re

from sqlalchemy import select

from ..everyday_starters import everyday_catalog
from ..learning_guides import learning_catalog
from ..session_catalog import ACTIVITIES, TOPICS, GENRES, canonical_catalog_id, catalog_items
from .evidence import distinct_source_refs
from .feed_tags import tags, today_conditions
from .models import links, sessions, sources
from ..session_starters import continuation_identity


ROWS = {
    'today': ('Your picks for today', '오늘 고른 조건으로'),
    'continue': ('Questions to come back to', '다시 꺼낸 질문'),
    'topic': ('What’s caught their interest', '관심을 보인 주제'),
    'activity': ('Another way to do what they like', '좋아했던 방식으로'),
    'discover': ('Something new to explore', '새로 만나볼 주제'),
}
GENRE_LABELS = {genre: (en, ko) for genre, en, ko in GENRES}


def recent_selections(repo, family, child):
    """Read only the selected IDs from recent sessions, never transcript checkpoints."""
    if not child:
        return []
    brief = sessions.c.checkpoint['session_brief']
    with repo.transaction() as connection:
        repo._family(connection, family)
        repo._person(connection, family, child, 'CHILD')
        joined = sessions.outerjoin(links,(links.c.family_id == family) & (links.c.from_id == sessions.c.id) &
            (links.c.relation == 'CONTINUES') & (links.c.origin_job == 'SERVICE_CONTINUATION') & links.c.active.is_(True))
        query = select(brief['catalog_id'].as_string(), brief['starter_id'].as_string(), brief['conundrum_id'].as_string(),
                       brief['feed_starter_id'].as_string(), brief['origin'].as_string(), links.c.source_refs
                       ).select_from(joined).where(
            sessions.c.family_id == family, sessions.c.child_id == child,
        ).order_by(sessions.c.created_at.desc(), sessions.c.id).limit(12)
        selected = []
        for catalog_id, starter_id, puzzle_id, feed_id, origin, anchor in connection.execute(query):
            if not catalog_id and origin == 'FAMILY_CONTINUATION' and anchor:
                catalog_id = continuation_identity(child, anchor)
            choice = catalog_id or feed_id or starter_id or puzzle_id
            if choice:
                selected.append(choice)
        return selected


def revisited_sources(repo, family, child, context):
    """Existing explicit cross-day continuations are stronger evidence than a topic word alone."""
    candidates = {r['source_id'] for row in context for r in row['source_refs']}
    if not child or not candidates:
        return set()
    with repo.transaction() as connection:
        repo._family(connection, family)
        query = (select(links.c.to_id, sessions.c.created_at, sources.c.occurred_at)
                 .select_from(links).join(sessions, sessions.c.id == links.c.from_id)
                 .join(sources, sources.c.id == links.c.to_id).where(
                     links.c.family_id == family, sessions.c.family_id == family, sources.c.family_id == family,
                     sessions.c.child_id == child, links.c.active.is_(True), links.c.relation == 'CONTINUES',
                     links.c.basis == 'EXPLICIT', sources.c.deleted.is_(False), links.c.to_id.in_(candidates)))
        return {source_id for source_id, started, occurred in connection.execute(query)
                if started[:10] > occurred[:10]}


def _label(pair, language):
    return pair[language == 'ko']


@dataclass
class Match:
    tag: str
    records: list
    days: tuple

    def evidence_strength(self):
        return (len(self.days) >= 2, self.days[-1] if self.days else '', len(self.days))

    def priority(self, axis):
        repeated, latest, count = self.evidence_strength()
        # A recent subject may be new. A familiar activity should have
        # independent support above an equally specific single mention.
        return (latest, repeated, count) if axis == 'topic' else (repeated, latest, count)


def _index(context, kind):
    vocabulary = 'topic' if kind == 'INTEREST_TOPIC' else 'activity'
    matches = {}
    for record in context:
        if not record.get('source_refs'):
            continue
        if record['record_kind'] == kind:
            text = ' '.join((record['text'], *record.get('tags', ())))
        elif record['record_kind'] == 'EXPERIENCE' and record.get('basis') == 'PARENT_REPORTED':
            text = record['text']
        elif kind == 'INTEREST_TOPIC' and record['record_kind'] == 'CHILD_LED_INQUIRY':
            # The actual question can anchor a recent subject. The compiler's
            # proposed future wording cannot establish a new child interest.
            text = record.get('child_anchor','')
        else:
            continue
        for tag in tags(text, vocabulary):
            matches.setdefault(tag, []).append(record)
    index = {}
    for tag, records in matches.items():
        records.sort(key=lambda r: (max(r.get('days', ()), default=''), r.get('basis') != 'INFERRED',
                                    r['source_refs'][0]['source_id']), reverse=True)
        events = {}
        for record in records:
            for event, day in record.get('events', {}).items():
                events[event] = max(events.get(event, ''), day)
        days = tuple(sorted(set(events.values()) |
                            {d for record in records if 'events' not in record for d in record.get('days', ())}))
        index[tag] = Match(tag, records, days)
    return index


def _best(item_tags, index, axis):
    common = [index[t] for t in item_tags if t in index]
    return max(common, key=lambda m: m.priority(axis), default=None)


def _support(match):
    if not match:
        return []
    # Preserve each complete group of source revisions behind an attributed
    # claim, including a second dated observation when repetition is cited.
    primary = match.records[0]
    refs = list(primary['source_refs'])
    if len(match.days) >= 2 and len(primary.get('days', ())) < 2:
        second = next((r for r in match.records[1:] if
                       set(r.get('days',())) - set(primary.get('days',()))),None)
        if second:
            refs.extend(second['source_refs'])
    return refs


def _reason(match, axis, language):
    vocabulary = TOPICS if axis == 'topic' else ACTIVITIES
    label = _label(vocabulary[match.tag], language)
    # Family-note or model attribution stays explicit. No quote or claim
    # that the child enjoyed a session solely because the parent opened it.
    if language == 'ko':
        if len(match.days) >= 2:
            return f'서로 다른 날의 기록에 ‘{label}’이 나와요.'
        if match.records[0].get('basis') == 'PARENT_REPORTED':
            return f'부모가 알려준 ‘{label}’과 이어져요.'
        return f'이전 기록에 나온 ‘{label}’과 이어져요.'
    if len(match.days) >= 2:
        return f'{label} came up on different days.'
    if match.records[0].get('basis') == 'PARENT_REPORTED':
        return f'You mentioned {label.lower()}.'
    return f'{label} came up in an earlier record.'


def _diverse(pool, seen, limit):
    """Within an ordered eligible pool, alternate genres before repeating one."""
    fresh, familiar = [], []
    for item in pool:
        (familiar if item['catalog_id'] in seen else fresh).append(item)
    picks = []
    for group in (fresh, familiar):
        genres = set()
        remaining = []
        for item in group:
            if item['genre'] in genres:
                remaining.append(item)
            else:
                picks.append(item)
                genres.add(item['genre'])
        picks.extend(remaining)
    return picks[:limit]


def _asks_to_return(words):
    """A conservative fallback on the child's own final words. A question mark is insufficient."""
    for clause in reversed(re.split(r'[.!?。！？]+', words.casefold().replace('’', "'"))):
        if re.search(r"\b(?:not|never|no|don't|won't|can't|stop|stopped|hate|finished)\b|싫|그만|말자|않|하기 싫|안\s*(?:하|할|해|가|보)",clause):
            return False
        later = re.search(r'\b(?:again|tomorrow|later|next time|next week|come back to|revisit|another day)\b|다시|내일|다음번|다음에|나중에',clause)
        volunteers = re.search(r"\b(?:i(?:'d| would)? (?:want|like|will)|i'll|let's|can (?:i|we)|could (?:i|we)|shall we)\b|해\s*보[자고]|해\s*볼[래까]|하고\s*싶|할래|해도\s*돼|해\s*보면\s*안\s*될까|볼래|보자",clause)
        if later and volunteers:
            return True
    return False


def recommendations(workshop, child, context, selected, revisited=(), *, language='en',
                    first_interest=None, age=None, today='', fictional_demo=False, workbench=()):
    """Use a common catalog; language only selects its edition and parent-facing text."""
    topic_index = _index(context, 'INTEREST_TOPIC')
    activity_index = _index(context, 'INTEREST_ACTIVITY')
    ranked = catalog_items(language)
    text, wanted, omitted = today_conditions(today)
    state = dict(text=text, status='none')
    used_ids = {canonical_catalog_id(s) or s for s in selected}
    source_ids = set(revisited)
    ko = language == 'ko'
    news = dict(timely=[], timely_status='UNAVAILABLE')
    # This supplemental English service currently has no paired Korean
    # editions. It never changes common rows or their order.
    if workshop.timely_sessions and not ko and (context or selected):
        news = workshop.timely_sessions.recommend(set(topic_index), include_discovery=True)
        discovery = news.pop('discovery', [])
        if not news['timely']:
            news['timely'] = discovery[:2]
    result = dict(items=[], rows=[], today=state, everyday=everyday_catalog(language),
                  guides=[] if ko else learning_catalog(), **news)
    if text:
        def fits(item):
            topics, activities = set(item['topic_tags']), set(item['activity_tags'])
            return (not omitted.intersection(topics | activities)
                    and (not wanted.intersection(TOPICS) or bool(wanted & topics))
                    and (not wanted.intersection(ACTIVITIES) or bool(wanted & activities)))
        ranked = [item for item in ranked if fits(item)] if wanted or omitted else []
        state['status'] = 'applied' if ranked else 'unmatched'

    available = {item['catalog_id']: item for item in ranked}
    feature = {work: index for index, work in enumerate(available)}
    taken = set()

    def add_row(axis, choices):
        choices = list(choices)
        if choices:
            result['rows'].append(dict(id=axis, title=_label(ROWS[axis], language), items=choices))

    def card(item, axis, *, reason='', refs=()):
        if refs:
            item = workshop.bind_feed_item(item, child, list(refs))
        work = item['catalog_id']
        taken.add(work)
        lane = 'adjacent' if axis in ('topic', 'activity') else 'discover'
        return dict(item, feed_lane=lane, session_type=_label(GENRE_LABELS[item['genre']],language),
                    reason=reason, source_refs=list(refs))

    demo_earlier = None
    workbench_pick = None
    if not text:
        candidates = [r for r in context if r['record_kind'] in ('CHILD_LED_INQUIRY','OPEN_QUESTION')]
        for record in sorted(candidates, key=lambda r: max(r.get('days', ()), default=''), reverse=True):
            evidence = record['source_refs']
            work = continuation_identity(child, evidence)
            if work in selected:
                continue
            parent_return = bool(source_ids.intersection(v['source_id'] for v in evidence))
            child_return = record['record_kind']=='CHILD_LED_INQUIRY' and _asks_to_return(record.get('child_anchor',''))
            if not (child_return or parent_return):
                # The historical fictional inbox has a separate three-choice
                # demonstration. Its authored map suggestion is not a return
                # signal, and must never enter the real family's return row.
                from .companion_fixture import MAP_EVIDENCE
                if fictional_demo and record.get('child_anchor') == MAP_EVIDENCE:
                    prior = workshop.recommend_continuation(record, child, language=language)
                    if prior['item']['id'] not in selected:
                        demo_earlier = dict(prior['item'],catalog_id=work,kind='continuation',opening=prior['brief']['opening'],
                            source_refs=record['source_refs'],feed_lane='continue',
                            session_type=_label(('Discuss an earlier question','지난 질문으로 이야기하기'),language))
                continue
            # Stable across UI-language changes; private selector remains
            # scoped to the current child and source revisions.
            prior = workshop.recommend_continuation(record, child, language=language, include_source_context=parent_return)
            if prior['item']['id'] in selected:
                continue
            reason = (_label(('You chose to come back to this question.', '다시 다루기로 한 질문이에요.'), language)
                      if parent_return else _label(('Your child asked to try this again.', '아이가 다시 해 보고 싶다고 했어요.'), language))
            add_row('continue', [dict(prior['item'], catalog_id=work, kind='continuation',
                opening=prior['brief']['opening'], activity_label=prior['brief']['opening'], reason=reason,
                feed_lane='continue', session_type='이어서 탐구하기' if ko else 'Continue exploring',
                source_refs=evidence, content_revision=prior['brief']['content_revision'])])
            break
        if workbench:
            from .context_evidence import specific_terms
            from .workbench_evidence import reference
            latest = {}
            for record in workbench:
                returning = _asks_to_return(record['text'])
                if returning or len(specific_terms(record['text'])) >= 2:
                    latest.setdefault(record['data']['project_id'], (record, returning))
            for record, returning in latest.values():
                work_ref = reference(record)
                work = continuation_identity(child, [work_ref])
                if not returning:
                    work = 'work_' + work.removeprefix('return_')
                if work in selected:
                    continue
                item = workshop.recommend_workbench(child, work, work_ref, record['data']['project_title'],
                                                    language=language, returning=returning)
                if returning and not any(row['id'] == 'continue' for row in result['rows']):
                    add_row('continue', [item])
                else:
                    workbench_pick = dict(item, feed_lane='adjacent')
                break

    axes = []
    for axis, index, other in [('topic',topic_index,activity_index),('activity',activity_index,topic_index)]:
        matches = []
        for item in ranked:
            tags_key = axis + '_tags'
            match = _best(item[tags_key], index, axis)
            if match:
                other_tags = item['activity_tags' if axis == 'topic' else 'topic_tags']
                # A known activity can introduce an unfamiliar topic.
                cross = bool(set(other_tags) & other.keys())
                secondary = cross if axis == 'topic' else not cross
                matches.append((match.priority(axis), secondary, item['catalog_id'] not in used_ids,
                                -feature[item['catalog_id']], item, match))
        if matches:
            axes.append((max(row[-1].evidence_strength() for row in matches), axis, matches))
    axes.sort(key=lambda x: x[0], reverse=True)
    if text:
        preferred = {row[4]['catalog_id'] for _, _, matches in axes for row in matches}
        ordered = sorted(ranked, key=lambda item: (item['catalog_id'] not in preferred, feature[item['catalog_id']]))
        # Requested picks describe this visit only, without info from a family
        # source unless that source is guarded by a personal selector.
        rows = []
        for item in _diverse(ordered, used_ids, 6):
            refs = distinct_source_refs(_support(_best(item['topic_tags'],topic_index,'topic')) +
                                        _support(_best(item['activity_tags'],activity_index,'activity')))
            rows.append(card(item, 'today', refs=refs, reason=_label(("Fits what you asked for today.", "오늘 고른 조건에 맞아요."), language)))
        add_row('today', rows)
    else:
        if workbench_pick and not any(axis == 'topic' for _, axis, _ in axes):
            add_row('topic', [workbench_pick])
        for _, axis, matches in axes:
            extra = workbench_pick if axis == 'topic' else None
            picks = []
            for *_, item, match in sorted(matches, key=lambda row: row[:4], reverse=True):
                if item['catalog_id'] in taken:
                    continue
                # A second activity match can promote a topic pick. Its
                # supporting revision must expire along with that selector.
                secondary = _best(item['activity_tags'],activity_index,'activity') if axis == 'topic' else None
                refs = distinct_source_refs(_support(match) + _support(secondary))
                picks.append(card(item, axis, reason=_reason(match,axis,language), refs=refs))
                if len(picks) == (3 if extra else 4):
                    break
            if extra:
                picks.append(extra)
            add_row(axis, picks)
        discover = [item for item in ranked if item['catalog_id'] not in taken]
        if first_interest and not context and not selected:
            first = tags(first_interest,'topic')
            discover.sort(key=lambda item: not bool(first.intersection(item['topic_tags'])))
        picks = []
        for item in _diverse(discover,used_ids,6):
            matched_parent = first_interest and not context and not selected and first.intersection(item['topic_tags'])
            reason = _label(('You picked this topic during setup.', '처음에 부모가 고른 주제예요.'),language) if matched_parent else ''
            picks.append(card(item, 'discover', reason=reason))
        add_row('discover', picks)
    # Older home clients have room for three picks. Use a sample of the
    # same rows; each eligible lane gets a first pick before taking seconds.
    rows = result['rows']
    flat = [r['items'][0] for r in rows]
    flat.extend(it for r in rows for it in r['items'][1:])
    if demo_earlier and not any(r['id']=='continue' for r in rows):
        flat.insert(0,demo_earlier)
    result['items'] = flat[:3]
    return result
