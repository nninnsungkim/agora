"""단일 비동기 검색 작업·캐시·예산. 교육적 필요성은 Reasoner가 판단한다."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date
from hashlib import sha256
from ipaddress import ip_address
from threading import RLock
from urllib.parse import urlsplit
import re


MAX_EVENTS = 100
MAX_CACHE_ENTRIES = 64
NOTE_FIELDS = dict(source_id=100, publisher=200, title=300, url=2000,
                   reviewed_on=10, scope=1200)


class InvalidSearchResult(ValueError):
    pass


def _safe_context(value, digest):
    if not isinstance(value, dict):
        raise InvalidSearchResult('INVALID_SEARCH_RESPONSE')
    if value.get('status') in ('FAILED', 'ERROR'):
        raise InvalidSearchResult('PROVIDER_REPORTED_FAILURE')
    review_status, notes = value.get('review_status'), value.get('notes')
    if (not isinstance(review_status, str) or not re.fullmatch(r'[A-Z_]{1,80}', review_status)
            or not isinstance(notes, list) or len(notes) > 3):
        raise InvalidSearchResult('INVALID_SEARCH_RESPONSE')
    clean, seen = [], set()
    for note in notes:
        if not isinstance(note, dict):
            raise InvalidSearchResult('INVALID_SEARCH_NOTE')
        for field, limit in NOTE_FIELDS.items():
            text = note.get(field)
            if not isinstance(text, str) or not text.strip() or len(text) > limit:
                raise InvalidSearchResult('INVALID_SEARCH_NOTE')
        if (not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', note['source_id']) or
                note['source_id'] in seen):
            raise InvalidSearchResult('INVALID_SEARCH_SOURCE_ID')
        seen.add(note['source_id'])
        try:
            date.fromisoformat(note['reviewed_on'])
            url = urlsplit(note['url'])
            if (url.scheme != 'https' or not url.hostname or url.username or url.password
                    or url.port not in (None, 443)
                    or url.hostname.lower() == 'localhost'
                    or url.hostname.lower().endswith(('.localhost', '.local'))):
                raise ValueError('Not a public HTTPS source.')
            try:
                address = ip_address(url.hostname)
            except ValueError:
                address = None
            if address is not None and not address.is_global:
                raise ValueError('Not a public source.')
        except ValueError:
            raise InvalidSearchResult('INVALID_SEARCH_SOURCE_URL') from None
        facts = note.get('facts')
        if (not isinstance(facts, list) or not 1 <= len(facts) <= 6 or
                any(not isinstance(fact, str) or not fact.strip() or len(fact) > 1200 for fact in facts)
                or sum(map(len, facts)) > 3600):
            raise InvalidSearchResult('INVALID_SEARCH_FACTS')
        clean.append({**{field: note[field] for field in NOTE_FIELDS}, 'facts': deepcopy(facts)})
    return dict(mode='ON_DEMAND_SEARCH', status='AVAILABLE' if clean else 'NO_RESULTS',
                question_digest=digest, review_status=review_status, notes=clean)


class ResearchBroker:
    def __init__(self, provider=None, max_auto_calls=4, min_interval_ms=30000,
                 ttl_ms=900000, failure_ttl_ms=30000, *, language='en'):
        for value, name, minimum in ((max_auto_calls, 'max_auto_calls', 0),
                (min_interval_ms, 'min_interval_ms', 0), (ttl_ms, 'ttl_ms', 1),
                (failure_ttl_ms, 'failure_ttl_ms', 1)):
            if type(value) is not int or value < minimum:
                raise ValueError(f'Invalid {name}.')
        if provider is not None and not callable(getattr(provider, 'search', None)):
            raise ValueError('Search provider needs search(question).')
        self.provider = provider
        self.language = language
        self.max_auto_calls, self.min_interval_ms = max_auto_calls, min_interval_ms
        self.ttl_ms, self.failure_ttl_ms = ttl_ms, failure_ttl_ms
        self.auto_calls, self.manual_calls = 0, 0
        self.events = []
        self._lock = RLock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='agora-research')
        self._future, self._active, self._ready = None, None, None
        self._generation, self._closed = 0, False
        self._last_auto_started = None
        self._cache, self._last_delivered = {}, None
        self._context = self._empty('NOT_CONFIGURED' if provider is None else 'EMPTY')

    @staticmethod
    def _empty(status, digest=None):
        return dict(mode='ON_DEMAND_SEARCH', status=status, review_status='UNVERIFIED',
                    notes=[], question_digest=digest)

    def _event(self, status, now_ms, digest=None, reason=None):
        self.events.append(dict(status=status, at_ms=now_ms, question_digest=digest,
            reason=reason, auto_calls=self.auto_calls, manual_calls=self.manual_calls))
        del self.events[:-MAX_EVENTS]

    def _reject(self, status, reason, now_ms, digest=None):
        self._event(status, now_ms, digest, reason)
        return dict(status=status, reason=reason, question_digest=digest,
                    auto_calls=self.auto_calls, manual_calls=self.manual_calls)

    def _harvest(self, now_ms):
        if self._future is None or not self._future.done():
            return
        future, meta = self._future, self._active
        self._future, self._active = None, None
        if self._closed or meta['generation'] != self._generation:
            self._event('IGNORED', now_ms, meta['digest'], 'CANCELLED_GENERATION')
            return
        error = None
        try:
            context = _safe_context(future.result(), meta['digest'])
        except InvalidSearchResult as exc:
            error = str(exc)
            context = self._empty('FAILED', meta['digest'])
        except Exception as exc:
            error = 'SEARCH_PROVIDER_FAILED'
            context = self._empty('FAILED', meta['digest'])
            # Type only: provider exceptions can contain a query or credentials.
            context['provider_error_type'] = type(exc).__name__[:80]
        if error:
            context['error'] = error
        ttl = self.failure_ttl_ms if context['status'] in ('FAILED', 'NO_RESULTS') else self.ttl_ms
        if meta['time_sensitive']:
            ttl = min(ttl, 60000)
        context.update(retrieved_at_ms=now_ms, expires_at_ms=now_ms+ttl)
        self._context = context
        if len(self._cache) >= MAX_CACHE_ENTRIES and meta['digest'] not in self._cache:
            del self._cache[next(iter(self._cache))]
        self._cache[meta['digest']] = dict(context=deepcopy(context), completed_at=now_ms,
            expires_at=now_ms+ttl)
        self._ready = self._result(meta, context, from_cache=False)
        self._event(context['status'], now_ms, meta['digest'], error)

    @staticmethod
    def _result(meta, context, *, from_cache):
        return dict(status=context['status'], based_on_version=meta['state_version'],
            evidence_turn_ids=deepcopy(meta['evidence_turn_ids']), question_digest=meta['digest'],
            context=deepcopy(context), from_cache=from_cache, _request_key=meta['request_key'])

    def request(self, question, *, state_version, evidence_turn_ids, now_ms,
                time_sensitive=False, manual=False):
        with self._lock:
            if self._closed:
                return self._reject('CLOSED', 'BROKER_CLOSED', now_ms)
            if (not isinstance(question, str) or not 3 <= len(question.strip()) <= 400 or
                    type(state_version) is not int or state_version < 0 or
                    type(now_ms) is not int or now_ms < 0 or
                    type(time_sensitive) is not bool or type(manual) is not bool or
                    not isinstance(evidence_turn_ids, list) or len(evidence_turn_ids) > 80 or
                    any(not isinstance(tid, str) or not 1 <= len(tid) <= 100 for tid in evidence_turn_ids) or
                    len(set(evidence_turn_ids)) != len(evidence_turn_ids)):
                return self._reject('REJECTED', 'INVALID_SEARCH_REQUEST', now_ms)
            if not manual and not evidence_turn_ids:
                return self._reject('REJECTED', 'MISSING_SEARCH_EVIDENCE', now_ms)
            normalized = ' '.join(question.casefold().split())
            digest = sha256(normalized.encode('utf-8')).hexdigest()
            key = (digest, state_version, tuple(evidence_turn_ids), time_sensitive)
            meta = dict(state_version=state_version, evidence_turn_ids=deepcopy(evidence_turn_ids),
                digest=digest, request_key=key, generation=self._generation,
                time_sensitive=time_sensitive)
            self._harvest(now_ms)
            if self._ready is not None:
                if self._ready['_request_key'] == key:
                    return dict(status='RESULT_PENDING', question_digest=digest)
                return self._reject('BUSY', 'PREVIOUS_RESULT_NOT_POLLED', now_ms, digest)
            if self._future is not None:
                status = 'IN_FLIGHT' if self._active['digest'] == digest else 'BUSY'
                reason = 'DUPLICATE_IN_FLIGHT' if status == 'IN_FLIGHT' else 'SEARCH_ALREADY_RUNNING'
                return self._reject(status, reason, now_ms, digest)
            cached = self._cache.get(digest)
            expires = cached['expires_at'] if cached else -1
            if cached and time_sensitive:
                expires = min(expires, cached['completed_at']+60000)
            if cached and cached['completed_at'] <= now_ms < expires:
                context = deepcopy(cached['context'])
                # A time-sensitive caller may impose a shorter lifetime than
                # the original general-purpose lookup. Expose that to Engine.
                context['expires_at_ms'] = expires
                self._context = deepcopy(context)
                if self._last_delivered != key:
                    self._ready = self._result(meta, context, from_cache=True)
                status = 'NEGATIVE_CACHE_HIT' if context['status'] in ('FAILED', 'NO_RESULTS') else 'CACHE_HIT'
                self._event(status, now_ms, digest, context['status'])
                return dict(status=status, question_digest=digest, based_on_version=state_version,
                            evidence_turn_ids=deepcopy(evidence_turn_ids), reason=context['status'],
                            result_pending=self._ready is not None)
            if self.provider is None:
                return self._reject('NOT_CONFIGURED', 'SEARCH_PROVIDER_NOT_CONFIGURED', now_ms, digest)
            if not manual and self.auto_calls >= self.max_auto_calls:
                return self._reject('REJECTED', 'AUTO_SEARCH_BUDGET_EXHAUSTED', now_ms, digest)
            if (not manual and self._last_auto_started is not None and
                    now_ms-self._last_auto_started < self.min_interval_ms):
                return {**self._reject('REJECTED', 'AUTO_SEARCH_MIN_INTERVAL', now_ms, digest),
                        'retry_at_ms': self._last_auto_started + self.min_interval_ms}
            if manual:
                self.manual_calls += 1
            else:
                self.auto_calls += 1
                self._last_auto_started = now_ms
            self._context = self._empty('PENDING', digest)
            self._active = meta
            localized = getattr(self.provider, 'search_localized', None)
            if self.language == 'ko' and callable(localized):
                self._future = self._pool.submit(localized, question.strip(), 'ko')
            else:
                self._future = self._pool.submit(self.provider.search, question.strip())
            self._event('PENDING', now_ms, digest, 'SEARCH_STARTED')
            return dict(status='PENDING', reason='SEARCH_STARTED', question_digest=digest,
                        auto_calls=self.auto_calls, manual_calls=self.manual_calls)

    def poll(self, now_ms):
        with self._lock:
            if self._closed:
                return None
            self._harvest(now_ms)
            if self._ready is None:
                return None
            result, self._ready = self._ready, None
            self._last_delivered = result.pop('_request_key')
            return deepcopy(result)

    def context(self):
        with self._lock:
            return deepcopy(self._context)

    def diagnostics(self):
        with self._lock:
            return dict(mode='ON_DEMAND_SEARCH', configured=self.provider is not None,
                closed=self._closed, pending=self._future is not None,
                auto_calls=self.auto_calls, manual_calls=self.manual_calls,
                max_auto_calls=self.max_auto_calls, cache_entries=len(self._cache),
                status=self._context['status'], events=deepcopy(self.events))

    def cancel(self):
        with self._lock:
            self._generation += 1
            self._ready = None
            self._cache.clear()
            self._last_delivered = None
            self._context = self._empty('CANCELLED')
            self._event('CANCELLED', None, reason='GENERATION_INVALIDATED_HTTP_MAY_STILL_RUN')
            if self._future is not None and (self._future.cancel() or self._future.done()):
                self._future, self._active = None, None

    def close(self):
        with self._lock:
            if self._closed:
                return
            self.cancel()
            self._closed = True
            self._context = self._empty('CLOSED')
            self._event('CLOSED', None)
        self._pool.shutdown(wait=False, cancel_futures=True)
