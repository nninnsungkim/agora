"""Select a small evidence-backed packet for creating a session opening."""
from functools import lru_cache

from sqlalchemy import select, literal

from .inquiry import candidates, read_project, superseded_claims, valid_sources
from .models import claims, inquiry_projects, jobs, project_sessions, sessions, sources, workbench_onboarding
from .repository import now, ref
from .evidence import reliable_source
from .context_evidence import observed_at, relevance, specific_terms, tag_terms
from .child_memory import memory_items
from .vault_context import OBSERVATION_KINDS, parent_document, vault_records


INTEREST_KINDS = ('INTEREST_TOPIC', 'INTEREST_ACTIVITY')
LOOKBACK_ROWS = 40
MAX_RECORDS = 3
MAX_TEXT_CHARS = 260
MAX_SESSION_CONTEXT_CHARS = 1600  # Match the existing Compiler claim bound.


def _current_claims(family, child, timestamp):
    return select(claims).where(
        claims.c.family_id == family,
        claims.c.subject_id == child,
        claims.c.active.is_(True),
        claims.c.valid_from.is_(None) | (claims.c.valid_from <= timestamp),
        claims.c.valid_to.is_(None) | (claims.c.valid_to > timestamp),
    )


def past_session_context(repo, family, child_id, *, parent_id=None, exclude_session=None):
    """A session's history is not a personal interest or parenting philosophy.

    Session-scoped summaries may legitimately have no individual subject and
    may cite only the facilitator. Validate participation and every original
    transcript instead of inventing a child-owned claim to make them visible.
    """
    if child_id is None and parent_id is None:
        return []
    timestamp=now()
    with repo.transaction() as connection:
        repo._family(connection,family)
        if child_id is not None:repo._person(connection,family,child_id,'CHILD')
        query=select(claims,sessions.c.id.label('summary_session_id'),
                     sessions.c.parent_id.label('summary_parent_id')).join(jobs,claims.c.origin_job==jobs.c.id).join(
            sessions,jobs.c.scope==literal('session:')+sessions.c.id).where(
            claims.c.family_id==family,jobs.c.family_id==family,sessions.c.family_id==family,
            claims.c.kind=='SESSION_SUMMARY',claims.c.active.is_(True),sessions.c.status=='ENDED',
            sessions.c.child_id==child_id,
            claims.c.valid_from.is_(None)|(claims.c.valid_from<=timestamp),
            claims.c.valid_to.is_(None)|(claims.c.valid_to>timestamp))
        if parent_id is not None:query=query.where(sessions.c.parent_id==parent_id)
        if exclude_session is not None:query=query.where(sessions.c.id!=exclude_session)
        superseded=superseded_claims(connection,family)
        result=[]
        for row in connection.execute(query.order_by(claims.c.recorded_at.desc(),claims.c.id).limit(LOOKBACK_ROWS)).mappings():
            session,parent=row['summary_session_id'],row['summary_parent_id']
            if (row['id'] in superseded or row['entity_id'] not in (None,session)
                    or row['subject_id'] not in (None,child_id,parent)):
                continue
            evidence=valid_sources(connection,family,row['source_refs'])
            if not evidence:
                continue
            if any(source['kind'] not in ('TRANSCRIPT','SESSION_DIGEST') or source['session_id']!=session or
                   source['subject_id'] != (parent if source['data'].get('speaker')=='PARENT' else child_id) or
                   not reliable_source(source) for source in evidence):
                continue
            result.append(dict(claim={key:row[key] for key in claims.c.keys()},
                               evidence=evidence,session_id=session))
        return result


def starter_context(repo, family, child_id, seed='', *, include_recent_turns=True, material=None,
                    for_feed=False):
    """Read current interests and prior child speech without exposing the full history."""
    if not child_id:
        return []

    options = []
    summaries=[] if material is not None or for_feed else past_session_context(repo,family,child_id)
    seed_terms = specific_terms(seed)
    if material is not None:
        book = material.get('printed_book', {})
        seed_terms |= specific_terms(' '.join([*material['visible_materials'],
            *material.get('material_observations', ()), book.get('title', '')]))

    def offer(kind, value, basis, evidence, occurred_at, *, origin_topic='', tags=frozenset()):
        value = ' '.join(value.split())
        limit = MAX_SESSION_CONTEXT_CHARS if kind == 'PAST_SESSION_CONTEXT' else MAX_TEXT_CHARS
        if for_feed and kind == 'EXPERIENCE':
            limit = 500  # Feed tag matching consumes the whole opted-in observation locally.
        if not 1 <= len(value) <= limit:
            return
        terms = specific_terms(value) | tags
        if kind == 'RECENT_CHILD_TURN' and len(terms) < 2 and not (terms and '?' in value):
            return
        row = dict(record_kind=kind, text=value, basis=basis,
                   source_refs=[ref(source) for source in evidence])
        if for_feed:
            # An adult may save a note about a much older observation. Its
            # backing events establish when it happened, not the edit time.
            underlying = [s for s in evidence if not s['data'].get('source_refs')] or evidence
            dated = {}
            for source in underlying:
                when = observed_at(source) or ''
                event = source.get('session_id') or source['id']
                if when:
                    dated[event] = max(when[:10], dated.get(event, ''))
            row.update(days=sorted(set(dated.values())), events=dated,
                       tags=sorted(t.removeprefix('@') for t in tags))
            if kind == 'CHILD_LED_INQUIRY':
                row['child_anchor'] = next((source['text'] for source in evidence if
                    source['kind'] == 'TRANSCRIPT' and source['data'].get('speaker') == 'CHILD'), '')
        # A line can mention one part of a multi-day experiment by itself.
        # The session title only helps if the actual line also shares an anchor.
        if seed_terms & terms:
            terms |= specific_terms(origin_topic)
        options.append((occurred_at, terms, row))

    timestamp=now()
    index=memory_items(repo.listing(family,limit=1000),child_id,timestamp)
    with repo.transaction() as connection:
        repo._family(connection, family)
        repo._person(connection, family, child_id, 'CHILD')

        @lru_cache(maxsize=None)
        def ended_session(session_id):
            return connection.execute(select(sessions.c.parent_id).where(
                sessions.c.family_id == family, sessions.c.child_id == child_id,
                sessions.c.status == 'ENDED', sessions.c.id == session_id,
            )).scalar_one_or_none()

        def scoped_evidence(evidence):
            if not any(source['subject_id'] == child_id for source in evidence):
                return False
            for source in evidence:
                session_id, data = source['session_id'], source['data']
                parent = ended_session(session_id) if session_id else None
                if session_id and parent is None:
                    return False
                if source['kind'] == 'TRANSCRIPT':
                    owner = child_id if data.get('speaker') == 'CHILD' else parent
                    if not parent or source['subject_id'] != owner or not reliable_source(source):
                        return False
                elif source['subject_id'] != child_id or data.get('asr_quality') == 'UNMEASURED':
                    return False
            return True

        current = _current_claims(family, child_id, timestamp)
        superseded = superseded_claims(connection, family)
        indexed={cid:item for item in index for cid in item['claim_ids']}
        # Only the notebook source explicitly selected for future suggestions is eligible.
        # The parent's planning wish and single-use handoff stay outside this query.
        remembered = connection.execute(select(sources).join(workbench_onboarding,
            workbench_onboarding.c.source_id == sources.c.id).where(
                workbench_onboarding.c.family_id == family, workbench_onboarding.c.child_id == child_id,
                sources.c.family_id == family, sources.c.subject_id == child_id,
                sources.c.occurred_at <= timestamp, sources.c.deleted.is_(False))).mappings().first()
        if remembered and remembered['data'].get('decision') != 'DISMISS' and scoped_evidence([remembered]):
            offer('EXPERIENCE', remembered['text'], 'PARENT_REPORTED', [remembered], observed_at(remembered) or '')
        for item in index:
            if not item['source_id'] or not item['promotable'] or item['kind'] not in (
                    'OPEN_QUESTION','CHILD_IDEA','IDEA','INTEREST_TOPIC','INTEREST_ACTIVITY'):
                continue
            evidence=valid_sources(connection,family,item['source_refs'])
            if scoped_evidence(evidence):
                offer(item['kind'],item['text'],'PARENT_REPORTED',evidence,item['occurred_at'],tags=tag_terms(item))
        kinds = INTEREST_KINDS
        if seed_terms or material is not None:
            kinds += ('CHILD_CONTEXT', 'LEARNING_TOPIC', 'REASONING_OBSERVATION','CHILD_IDEA','IDEA','OPEN_QUESTION')
        for kind in kinds:
            for claim in connection.execute(current.where(claims.c.kind == kind)
                    .order_by(claims.c.recorded_at.desc(), claims.c.id).limit(LOOKBACK_ROWS)).mappings():
                item=indexed.get(claim['id'])
                if claim['id'] in superseded or not item or not item['promotable']:
                    continue
                evidence = valid_sources(connection, family, claim['source_refs'])
                if scoped_evidence(evidence):
                    basis = ('PARENT_REPORTED' if claim['basis'] != 'INFERRED' and
                             all(parent_document(source) for source in evidence) else claim['basis'])
                    offer(kind, claim['text'], basis, evidence,
                          max(observed_at(source) or '' for source in evidence),tags=tag_terms(item))

        vault_kinds = OBSERVATION_KINDS if seed_terms else ('LEARNING_TOPIC', 'OPEN_QUESTION')
        if seed_terms or material is None and not seed.strip():
            for record, evidence in vault_records(connection, family, child_id, timestamp,
                    kinds=vault_kinds, terms=seed_terms, raw_fallback=True):
                if record['basis']=='INFERRED' and not indexed.get(record['record_id'].removeprefix('claim:'),{}).get('promotable'):
                    continue
                offer(record['record_kind'], record['text'], record['basis'], evidence,
                      record['occurred_at'] or '')

        open_inquiries = {} if material is not None else {
            candidate['id']: candidate for candidate in candidates(connection, family, child_id)}
        for claim in connection.execute(current.where(claims.c.id.in_(tuple(open_inquiries)))).mappings():
            if claim['id'] in superseded:
                continue
            evidence = valid_sources(connection, family, claim['source_refs'])
            if scoped_evidence(evidence):
                candidate = open_inquiries[claim['id']]
                if candidate['child_led']:
                    # Use the child's initiating turn as the continuation anchor.
                    evidence_by_id = {source['id']: source for source in evidence}
                    evidence = [evidence_by_id[row['source_id']] for row in candidate['evidence']]
                offer(claim['kind'], claim['text'], claim['basis'], evidence, candidate['occurred_at'])

        for summary in summaries:
            claim=summary['claim']
            evidence=valid_sources(connection,family,claim['source_refs'])
            if not evidence:continue
            offer('PAST_SESSION_CONTEXT',claim['text'],claim['basis'],evidence,
                  max(source['occurred_at'] for source in evidence))

        @lru_cache(maxsize=None)
        def completed_project_session(session_id):
            linked = select(project_sessions.c.project_id).where(
                project_sessions.c.family_id == family, project_sessions.c.session_id == session_id)
            project_ids = connection.execute(select(inquiry_projects.c.id).where(
                inquiry_projects.c.family_id == family, inquiry_projects.c.child_id == child_id,
                (inquiry_projects.c.origin_session_id == session_id) | inquiry_projects.c.id.in_(linked),
            )).scalars().all()
            return any(project_completed(project_id) for project_id in project_ids)

        @lru_cache(maxsize=None)
        def project_completed(project_id):
            return read_project(connection, family, project_id)['status'] == 'COMPLETED'

        if include_recent_turns and not for_feed:
            recent_turns = connection.execute(select(sources, sessions.c.topic.label('origin_topic'))
                .join(sessions, sources.c.session_id == sessions.c.id).where(
                sources.c.family_id == family, sources.c.subject_id == child_id,
                sources.c.kind == 'TRANSCRIPT', sources.c.deleted.is_(False),
                sessions.c.family_id == family, sessions.c.child_id == child_id, sessions.c.status == 'ENDED',
            ).order_by(sources.c.occurred_at.desc(), sources.c.id).limit(LOOKBACK_ROWS)).mappings()
            for source in recent_turns:
                if (source['data'].get('speaker') == 'CHILD' and reliable_source(source)
                        and not completed_project_session(source['session_id'])):
                    offer('RECENT_CHILD_TURN', source['text'], 'SOURCE_STATEMENT', [source], source['occurred_at'],
                          origin_topic=source['origin_topic'])

    if for_feed:
        # Keep independent occurrences of a topic/activity. The three-record
        # prompt selector intentionally deduplicates these for generation.
        return [row for _, _, row in options
                if row['record_kind'] in (*INTEREST_KINDS,'OPEN_QUESTION','CHILD_LED_INQUIRY','EXPERIENCE')]
    if material is not None:
        return _material_records(options, seed_terms, bool(book))
    return _rank(options, seed_terms, has_seed=bool(seed.strip()))


def _material_records(options, material_terms, identified_book):
    """One play preference, one topic, and one relevant example of prior experience."""
    choices = {}
    for occurred_at, terms, row in options:
        kind = row['record_kind']
        group = kind if kind in INTEREST_KINDS else 'experience'
        overlap = len(terms & material_terms)
        if group == 'experience' and (not overlap or row['basis'] == 'INFERRED'):
            continue
        if kind == 'INTEREST_TOPIC' and identified_book and not overlap:
            continue
        rank = (overlap, row['basis'] != 'INFERRED', occurred_at)
        if group not in choices or rank > choices[group][0]:
            choices[group] = rank, row
    return [choices[group][1] for group in ('INTEREST_ACTIVITY', 'experience', 'INTEREST_TOPIC')
            if group in choices]


def _rank(options, seed_terms, *, has_seed):
    preferred = ({'RECENT_CHILD_TURN': 1} if has_seed else
                 {'OPEN_QUESTION':3,'CHILD_LED_INQUIRY': 2, 'NEXT_INQUIRY': 1})
    ranked = []
    for occurred_at, terms, row in options:
        overlap = relevance(seed_terms,terms)
        if not has_seed or overlap:
            priority = (overlap, preferred.get(row['record_kind'], 0), occurred_at, row['basis'] != 'INFERRED')
            ranked.append((priority, row))
    selected, deferred, used_kinds, used_text = [], [], set(), set()
    # One of each kind gets a chance before adding more of the same. A suggestion
    # and the child's original words both occupy the recent-conversation slot.
    for _, row in sorted(ranked, key=lambda item: item[0], reverse=True):
        text_key = row['text'].casefold()
        if text_key in used_text:
            continue
        used_text.add(text_key)
        record_kind = row['record_kind']
        kind = (record_kind if record_kind in INTEREST_KINDS else
                'OBSERVATION' if record_kind in (*OBSERVATION_KINDS, 'PARENT_NOTE') else 'CONVERSATION')
        if kind in used_kinds:
            deferred.append(row)
        else:
            selected.append(row)
            used_kinds.add(kind)
    return (selected + deferred)[:MAX_RECORDS]
