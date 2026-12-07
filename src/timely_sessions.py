"""Shared daily recommendations built from public stories, independent of family data."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from .news_activities import NASA, NOAA, make_activity
from .inquiry_routes import with_inquiry_routes
from .news_feeds import fetch_stories


MAX_AGE_DAYS = 7
FAILURE_RETRY_SECONDS = 15 * 60


def _pilot_order(row):
    # A US public source is a preference for this pilot, not the event's location.
    source = row['item']['source']
    return (urlsplit(source['url']).hostname in NASA | NOAA, source['published_on'])


def _fresh(published_on, today):
    try:
        age = (today - date.fromisoformat(published_on)).days
    except (ValueError, TypeError):
        return False
    return 0 <= age < MAX_AGE_DAYS


def _prepare_story(story):
    activity = make_activity(story)
    if activity is None:
        return None
    source = {key: story[key] for key in ('title', 'publisher', 'url', 'published_on')}
    revision = sha256(json.dumps([source, activity], sort_keys=True).encode()).hexdigest()
    starter_id = 'NT_' + revision[:24]
    plan = activity['session_guide']
    common = dict(title=activity['title'], opening=activity['opening'],
                  source=source, source_fact=activity['fact'])
    item = dict(id=starter_id, kind=activity['kind'], minutes=plan['minutes'], **common)
    brief = dict(schema_version='session.brief.v3', starter_id=starter_id,
                 content_revision=revision[:16], origin='TIMELY_PUBLIC_TOPIC', **common,
                 parent_request='', parent_brief=None, session_guide=plan,
                 prepared_investigations=activity['prepared_investigations'],
                 evidence_status='SETUP_NOT_CONVERSATION_EVIDENCE',
                 use='The source_fact is a fact reported by the publisher. The opening and activities '
                     'are proposed starting material. A fictional condition is not a real event. '
                     'Use actual conversation for evidence of what the child said or decided and '
                     'the existing fact verification for new claims. Follow the child’s inquiry.')
    return dict(item=item, brief=with_inquiry_routes(brief), interests=set(activity['interests']))


class TimelySessions:
    def __init__(self, *, fetch=fetch_stories, today=date.today, clock=monotonic):
        self.fetch = fetch
        self.today = today
        self.clock = clock
        self.lock = Lock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='agora-public-topics')
        self.pending = None
        self.attempt_day = None
        self.status = 'EMPTY'
        self.retry_at = 0
        self.cards = {}
        self.recommended_ids = []

    def _collect(self, today):
        stories = self.fetch()
        by_url = {story['url']: story for story in stories}
        rows = []
        for story in by_url.values():
            if _fresh(story['published_on'], today):
                row = _prepare_story(story)
                if row:
                    rows.append(row)
        return set(by_url), rows

    def _prune(self, today):
        self.cards = {sid: row for sid, row in self.cards.items()
                      if _fresh(row['item']['source']['published_on'], today)}

    def recommend(self, interests, *, include_discovery=False):
        with self.lock:
            today = self.today()
            self._prune(today)
            if self.pending and self.pending.done():
                try:
                    seen_urls, rows = self.pending.result()
                except (OSError, ValueError):
                    self.status = 'UNAVAILABLE'
                    self.retry_at = self.clock() + FAILURE_RETRY_SECONDS
                else:
                    # Stable IDs stay selectable while fresh, unless the same
                    # source was revised or is no longer suitable after refresh.
                    self.cards = {sid: row for sid, row in self.cards.items()
                                  if row['item']['source']['url'] not in seen_urls}
                    self.cards.update((row['item']['id'], row) for row in rows)
                    self._prune(today)
                    self.recommended_ids = [row['item']['id'] for row in rows]
                    self.status = 'READY'
                self.pending = None
            if self.pending is None and (self.attempt_day != today
                    or self.status == 'UNAVAILABLE' and self.clock() >= self.retry_at):
                self.attempt_day = today
                self.pending = self.pool.submit(self._collect, today)

            rows = [self.cards[sid] for sid in self.recommended_ids if sid in self.cards]
            relevant = [row for row in rows if not interests or interests & row['interests']]
            relevant.sort(key=lambda row: (len(interests & row['interests']),
                          *_pilot_order(row)), reverse=True)
            visible, titles, openings = [], set(), set()
            for row in relevant:
                item = row['item']
                if item['title'] in titles or item['opening'] in openings:
                    continue
                visible.append(item)
                titles.add(item['title'])
                openings.add(item['opening'])
                if len(visible) == 2:
                    break
            status = 'REFRESHING' if self.pending else self.status
            if status == 'READY' and not visible:
                status = 'EMPTY'
            result = dict(timely=deepcopy(visible), timely_status=status)
            if include_discovery:
                # A family can discover an unfamiliar subject. Rank locally and share only public feed requests.
                fresh = sorted(rows, key=_pilot_order, reverse=True)
                result['discovery'] = [dict(deepcopy(row['item']), interests=sorted(row['interests']))
                                       for row in fresh]
                if fresh and status == 'EMPTY':
                    result['timely_status'] = 'READY'
            return result

    def prepare(self, starter_id):
        with self.lock:
            row = self.cards.get(starter_id)
            if row is None or not _fresh(row['item']['source']['published_on'], self.today()):
                raise ValueError('This news idea is no longer available. Choose a current starting point.')
            return deepcopy(row['brief'])

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
