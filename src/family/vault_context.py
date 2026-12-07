"""Small, current records from parent-authored Vault notes."""
from sqlalchemy import select

from .context_evidence import observed_at, relevance, specific_terms
from .evidence import reliable_source
from .models import claims, sources
from .repository import ref


VAULT_ORIGIN = 'OBSIDIAN_MARKDOWN'
OBSERVATION_KINDS = ('CHILD_CONTEXT', 'LEARNING_TOPIC', 'REASONING_OBSERVATION', 'EXPERIENCE', 'OPEN_QUESTION')


def parent_document(row):
    return row['data'].get('origin') == VAULT_ORIGIN


def vault_excerpt(text, terms, *, limit=500):
    body = text.split('\n---\n', 1)[-1] if text.startswith('---\n') else text
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if terms:
        scored = [(relevance(terms, specific_terms(line)), line) for line in lines]
        score, line = max(scored, key=lambda item:item[0], default=(0, ''))
        if not score:
            return ''
    else:
        line = body.strip()
    return line[:limit].strip()


def vault_records(connection, family, child, at, *, kinds, terms, limit=1, raw_fallback=False, stated_only=False):
    """Return eligible family records and their exact source revisions. Empty terms mean a deliberate browse."""
    from .inquiry import superseded_claims, valid_sources
    if not child:
        return []
    query = select(claims).where(claims.c.family_id == family, claims.c.subject_id == child,
        claims.c.active.is_(True), claims.c.kind.in_(kinds),
        claims.c.valid_from.is_(None) | (claims.c.valid_from <= at),
        claims.c.valid_to.is_(None) | (claims.c.valid_to > at))
    if stated_only:
        query = query.where(claims.c.basis == 'EXPLICIT')
    superseded = superseded_claims(connection, family)
    ranked = []
    for claim in connection.execute(query.order_by(claims.c.recorded_at.desc(), claims.c.id).limit(24)).mappings():
        if claim['id'] in superseded:
            continue
        evidence = valid_sources(connection, family, claim['source_refs'])
        if (not evidence or any(row['subject_id'] != child or not parent_document(row)
                                or row['kind'] == 'PHILOSOPHY' or not reliable_source(row)
                                or (observed_at(row) or '') > at for row in evidence)):
            continue
        score = relevance(terms, specific_terms(claim['text']))
        if terms and not score:
            continue
        text = claim['text'].strip()
        if not 1 <= len(text) <= 500:
            continue
        date = max((observed_at(row) or '' for row in evidence), default='')
        record = dict(record_id='claim:'+claim['id'], record_kind=claim['kind'], text=text,
                      basis='INFERRED' if claim['basis'] == 'INFERRED' else 'PARENT_REPORTED',
                      source_refs=[ref(row) for row in evidence], occurred_at=date or None)
        ranked.append(((score, date, claim['basis'] != 'INFERRED'), record, evidence))
    if ranked:
        chosen, seen = [], set()
        for _, record, evidence in sorted(ranked, key=lambda item:item[0], reverse=True):
            key = tuple(sorted(row['id'] for row in evidence))
            if key in seen:
                continue
            chosen.append((record, evidence))
            seen.add(key)
            if len(chosen) == limit:
                break
        return chosen
    if not (terms and raw_fallback):
        return []
    # Short exact lines from the original can cover the gap while Compiler catches up.
    rows = connection.execute(select(sources).where(sources.c.family_id == family, sources.c.subject_id == child,
        sources.c.kind == 'PARENT_NOTE', sources.c.deleted.is_(False),
        sources.c.data['origin'].as_string() == VAULT_ORIGIN)
        .order_by(sources.c.recorded_at.desc(), sources.c.id).limit(24)).mappings()
    matches = []
    for source in rows:
        date = observed_at(source) or ''
        if date > at or not reliable_source(source):
            continue
        excerpt = vault_excerpt(source['text'], terms, limit=260)
        score = relevance(terms, specific_terms(excerpt))
        if score:
            record = dict(record_id='src:'+source['id'], record_kind='PARENT_NOTE', text=excerpt,
                          basis='PARENT_REPORTED', source_refs=[ref(source)], occurred_at=date or None)
            matches.append(((score, date), record, [source]))
    if not matches:
        return []
    _, record, evidence = max(matches, key=lambda item:item[0])
    return [(record, evidence)]
