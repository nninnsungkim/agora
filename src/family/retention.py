"""Age out session transcripts while keeping a small, retractable, source-linked digest."""
from datetime import datetime, timedelta, timezone
import json
import re

from sqlalchemy import and_, delete, func, select, update

from .evidence import distinct_source_refs, reliable_source
from .child_memory import normalized
from .models import claims, claim_topics, entities, jobs, links, memory_documents, planning_drafts, retention_runs, revisions, saved_plans, session_digests, sessions, sources
from .repository import ref, stable


RAW_DAYS = 30
DIGEST = 'SESSION_DIGEST'
KINDS = ('SESSION_SUMMARY', 'OPEN_QUESTION', 'REASONING_OBSERVATION', 'INTEREST_TOPIC', 'INTEREST_ACTIVITY',
         'CHILD_CONTEXT', 'LEARNING_TOPIC', 'EXPERIENCE', 'CHILD_IDEA', 'IDEA', 'CHILD_LED_INQUIRY', 'NEXT_INQUIRY')


def stage_digest(c, family, sid):
    """Assemble verified conclusions, attributable excerpts and one parent-recorded closing line."""
    if _stored_digest(c,family,sid):
        return []
    session = c.execute(select(sessions).where(sessions.c.id == sid, sessions.c.family_id == family,
                        sessions.c.status == 'ENDED')).mappings().first()
    if not session:
        return []
    parts = []
    annotations=c.execute(select(sources.c.data,sources.c.text).where(sources.c.family_id==family,
        sources.c.subject_id==session['child_id'],sources.c.kind=='PARENT_NOTE',sources.c.deleted.is_(False),
        sources.c.data['origin'].as_string()=='FAMILY_NOTEBOOK')).all()
    rejected={tuple(meta['replaces']) for meta,text in annotations if len(meta.get('replaces') or ())==2
              and (meta.get('decision')=='DISMISS' or normalized(text)!=meta['replaces'][1])}
    from .inquiry import superseded_claims
    superseded=superseded_claims(c,family)
    turns = {r['id']:r for r in c.execute(select(sources).where(sources.c.family_id == family,
        sources.c.session_id == sid, sources.c.kind == 'TRANSCRIPT', sources.c.deleted.is_(False))
        .order_by(sources.c.occurred_at, sources.c.id)).mappings() if reliable_source(r)
        and ((r['data'].get('speaker')=='CHILD' and session['child_id'] and r['subject_id']==session['child_id']) or
             (r['data'].get('speaker')=='PARENT' and r['subject_id']==session['parent_id']))}
    for item in c.execute(select(claims).join(jobs, claims.c.origin_job == jobs.c.id).where(
            claims.c.family_id == family, jobs.c.family_id == family, jobs.c.scope == 'session:'+sid,
            claims.c.kind.in_(KINDS), claims.c.active.is_(True)).order_by(claims.c.recorded_at, claims.c.id)).mappings():
        refs = item['source_refs']
        if not refs or not all(r['source_id'] in turns and turns[r['source_id']]['revision'] == r['revision'] for r in refs):
            continue
        if item['subject_id'] not in (None, session['child_id'], session['parent_id']):
            continue
        if item['id'] in superseded or (item['kind'],normalized(item['text'])) in rejected:
            continue
        roles={turns[r['source_id']]['data'].get('speaker') for r in refs}
        attribution=next(iter(roles)) if len(roles)==1 and roles<={'CHILD','PARENT'} else None
        parts.append(dict(kind=item['kind'],text=item['text'],claim_id=item['id'],
                          attribution=attribution,source_refs=refs))
    # Avoid retaining an entire speech corpus disguised as an archive of quotes.
    child_turns = [r for r in turns.values() if r['data'].get('speaker') == 'CHILD'
                   and r['subject_id'] == session['child_id'] and r['text'].strip()]
    used = {v['source_id'] for p in parts for v in p['source_refs']}
    starred={r['source_id'] for n,_ in annotations if n.get('memory_kind')=='HIGHLIGHT'
             for r in n.get('source_refs',()) if r['source_id'] in turns}
    child_turns.sort(key=lambda r:(r['id'] not in starred,r['id'] not in used,r['occurred_at'],r['id']))
    reflection=c.execute(select(sources).where(sources.c.family_id==family,sources.c.subject_id==session['child_id'],
        sources.c.kind=='PARENT_NOTE',sources.c.deleted.is_(False),sources.c.data['origin'].as_string()=='FAMILY_NOTEBOOK',
        sources.c.data['memory_kind'].as_string()=='CHILD_REFLECTION',
        sources.c.data['from_session'].as_string()==sid).order_by(sources.c.recorded_at.desc(),sources.c.id).limit(1)).mappings().first()
    selected=child_turns[:2 if reflection else 3]
    excerpts={r['id']:r['text'][:220] for r in selected}
    # A compiler may echo a whole turn in an observation. A fourth quoted turn (or
    # the unretained tail of a long excerpt) must not survive under another label.
    def eligible_paraphrase(part):
        value=' '.join(part['text'].casefold().split())
        for r in turns.values():
            original=' '.join(r['text'].casefold().split())
            retained=' '.join(excerpts.get(r['id'],'').casefold().split())
            if original != retained and (value==original or (len(original)>=20 and original in value)):
                return False
        return True
    parts=[p for p in parts if eligible_paraphrase(p)]
    for turn in selected:
        parts.append(dict(kind='CHILD_QUOTE', text=turn['text'][:220], occurred_at=turn['occurred_at'],
                          turn_id=turn['data'].get('turn_id') or turn['id'], source_refs=[ref(turn)]))
    if reflection:
        parts.append(dict(kind='PARENT_REPORTED_REFLECTION',text=reflection['text'][:220],
                          occurred_at=reflection['occurred_at'],source_refs=[ref(reflection)]))
    c.execute(delete(session_digests).where(session_digests.c.family_id==family,session_digests.c.session_id==sid))
    if parts:
        c.execute(session_digests.insert().values(family_id=family,session_id=sid,sections=parts))
    return parts


def _display(parts):
    def line(p):
        if p['kind']=='CHILD_QUOTE':
            return f'{p["occurred_at"][:10]} · {p["turn_id"]} · “{p["text"]}”'
        if p['kind']=='PARENT_REPORTED_REFLECTION':
            return 'Recorded by the parent: '+p['text']
        return p['text']
    return '\n'.join(dict.fromkeys(line(p) for p in parts))


def _references(parts):
    return distinct_source_refs([r for p in parts for r in p['source_refs']])


def _metadata(parts):
    return dict(origin='RETAINED_SESSION',source_refs=_references(parts),
        summary=_display([p for p in parts if p['kind'] not in ('CHILD_QUOTE','PARENT_REPORTED_REFLECTION')]),
        parent_reflection=next((p['text'] for p in parts if p['kind']=='PARENT_REPORTED_REFLECTION'),None),
        claim_attribution={p['claim_id']:p['attribution'] for p in parts if p.get('attribution')},quotes=[
        dict(text=p['text'],turn_id=p['turn_id'],occurred_at=p['occurred_at'],**p['source_refs'][0])
        for p in parts if p['kind']=='CHILD_QUOTE'])


def _stored_digest(c, family, sid):
    return c.execute(select(sources).where(sources.c.id==stable(family,'session-digest',sid),
                                 sources.c.family_id==family)).mappings().first()


def _materialize(c, family, session, parts, timestamp):
    sid=session['id']
    did=stable(family,'session-digest',sid)
    # Only a normal compiler session, never a user-supplied memory, may create this kind.
    row=dict(id=did,family_id=family,external_key='session-digest:'+sid,kind=DIGEST,
             text=_display(parts),revision=1,subject_id=session['child_id'],session_id=sid,
             occurred_at=session['created_at'],recorded_at=timestamp,deleted=False,
             data=_metadata(parts))
    c.execute(sources.insert().values(**row))
    for r in _references(parts):
        c.execute(links.insert().values(id=stable(did,r['source_id']),family_id=family,
            from_id=did,to_id=r['source_id'],relation='REBASED_FROM',basis='OBSERVED',
            source_refs=[ref(row)],active=True,origin_job='RETENTION'))
    return row


def _scrub_ended_checkpoints(c, family, session_id, originals):
    ids={row['id'] for row in originals}
    # Include derived evidence aliases and older wording from before a correction.
    identifiers={session_id,*ids}
    for table in (claims,entities,links):
        for row in c.execute(select(table.c.id,table.c.source_refs).where(table.c.family_id==family)).mappings():
            if any(r['source_id'] in ids for r in row['source_refs']):
                identifiers.add(row['id'])
    texts={row['text'] for row in originals if row['text']}
    texts.update(t for t in c.execute(select(revisions.c.record['text'].as_string()).where(
        revisions.c.family_id==family,revisions.c.source_id.in_(ids))).scalars() if t)
    # Partial quotations in a later review can omit their source ID. Long
    # passages are recognizable; common one-word responses cannot identify a session.
    words=lambda value:re.findall(r'\w+',value.casefold())
    phrases=set()
    for text in texts:
        tokens=words(text)
        phrases.update(tuple(tokens[i:i+5]) for i in range(len(tokens)-4))
    related=select(sessions.c.id,sessions.c.checkpoint).where(
        sessions.c.family_id==family,sessions.c.status=='ENDED')
    for sid,payload in c.execute(related).all():
        if not payload:
            continue
        clear=sid==session_id or not isinstance(payload,dict)
        if not clear:
            # The other session's own final speech remains independent evidence
            # even if someone repeated exactly the same words.
            derived={k:v for k,v in payload.items() if k not in ('turns','events')}
            if isinstance(payload.get('events'),list):
                derived['events']=[e for e in payload['events'] if not isinstance(e,dict)
                                   or not str(e.get('event_type','')).startswith('TRANSCRIPT')]
            encoded=json.dumps(derived,ensure_ascii=False)
            clear=any((marker in encoded if len(marker)>=16 else json.dumps(marker) in encoded)
                      for marker in identifiers)
            if not clear:
                tokens=words(encoded)
                clear=any(tuple(tokens[i:i+5]) in phrases for i in range(len(tokens)-4))
            if not clear:
                clear=any(len(text)>3 and json.dumps(text,ensure_ascii=False) in encoded for text in texts)
            # Unversioned legacy context with no lineage cannot be safely linked.
            if not clear and (derived.get('historical_evidence') or derived.get('family_context')):
                clear=not bool(derived.get('context_source_manifest'))
        if clear:
            c.execute(update(sessions).where(sessions.c.family_id==family,sessions.c.id==sid).values(checkpoint={}))


def _expire(c, repo, family, session, timestamp):
    sid=session['id']
    originals=c.execute(select(sources.c.id,sources.c.text).where(sources.c.family_id==family,sources.c.session_id==sid,
                 sources.c.kind=='TRANSCRIPT',sources.c.deleted.is_(False))).mappings().all()
    if not originals:
        return 0
    raw=[row['id'] for row in originals]
    ids=set(raw)
    from .session_pack import prune_idle_checkpoints
    prune_idle_checkpoints(c,family,ids)
    _scrub_ended_checkpoints(c,family,sid,originals)
    parts=stage_digest(c,family,sid)
    digest=None
    if parts and not _stored_digest(c,family,sid):
        digest=_materialize(c,family,session,parts,timestamp)
        retained={p['claim_id']:p for p in parts if 'claim_id' in p}
        if retained:
            c.execute(update(claims).where(claims.c.family_id==family,claims.c.id.in_(retained))
                      .values(source_refs=[ref(digest)]))
    # A saved plan can inline a raw starting question. Keep unrelated plans.
    for table in (saved_plans, planning_drafts):
        for plan in c.execute(select(table.c.id,table.c.source_refs).where(table.c.family_id==family)).mappings():
            if any(r['source_id'] in ids for r in plan['source_refs']):
                c.execute(delete(table).where(table.c.family_id==family,table.c.id==plan['id']))
    # Replace confirmed/bookmarked copies with the bounded digest. Remove excess
    # literal quotes and historical revisions, and keep the parent’s independent notes.
    for note in c.execute(select(sources).where(sources.c.family_id==family,sources.c.kind=='PARENT_NOTE',
                  sources.c.deleted.is_(False),sources.c.data['origin'].as_string()=='FAMILY_NOTEBOOK')).mappings().all():
        dependencies=note['data'].get('source_refs',[])
        linked=[r for r in dependencies if r['source_id'] in ids]
        if not linked:
            continue
        allowed=next((p for p in parts if p['text']==note['text'] and
                      all(r in p['source_refs'] for r in linked)),None)
        dependent=repo._invalidate(c,family,note['id'],preserve_idle_checkpoint=True)
        for table in (claims,links,entities):
            c.execute(delete(table).where(table.c.family_id==family,table.c.id.in_(dependent)))
        c.execute(delete(revisions).where(revisions.c.family_id==family,revisions.c.source_id==note['id']))
        meta=note['data']
        replacement=meta.get('replaces') or ()
        authored_correction=(len(replacement)==2 and meta.get('basis')=='PARENT_REPORTED'
            and meta.get('decision')!='DISMISS' and normalized(note['text'])!=replacement[1]
            and not any(normalized(r['text']) in normalized(note['text']) for r in originals if len(r['text'])>=12))
        if (allowed and digest) or authored_correction:
            # No copy of a previous (possibly unbounded) line in replaces.
            data={k:v for k,v in meta.items() if k not in ('replaces','source_refs')}
            data['source_refs']=distinct_source_refs([r for r in dependencies if r['source_id'] not in ids]
                                                     +([ref(digest)] if allowed and digest else []))
            data['retained_originals']=distinct_source_refs([*meta.get('retained_originals',()),*linked])
            data['retained_quote']=bool(allowed and allowed['kind']=='CHILD_QUOTE')
            values=dict(data=data,text=note['text'])
        else:
            values=dict(deleted=True,data={'retention':'EXPIRED'},text='')
        c.execute(update(sources).where(sources.c.family_id==family,sources.c.id==note['id'])
                  .values(**values,revision=note['revision']+1))
    # Unsupported/cross-session derivatives may contain verbatim words. Erase those
    # text copies; do not silently promote them to independent historical evidence.
    for table in (claims,entities,links):
        rows=c.execute(select(table).where(table.c.family_id==family)).mappings()
        remove=[r['id'] for r in rows if any(ref_['source_id'] in ids for ref_ in r['source_refs'])]
        if table is entities:
            c.execute(update(sessions).where(sessions.c.family_id==family,sessions.c.id.in_(remove),
                      sessions.c.status=='ENDED')
                      .values(topic='Conversation',checkpoint={}))
            if digest:
                c.execute(update(claims).where(claims.c.family_id==family,claims.c.id.in_(retained),
                    claims.c.entity_id.in_(remove)).values(entity_id=None))
        if remove:
            if table is claims:
                c.execute(delete(claim_topics).where(claim_topics.c.family_id==family,claim_topics.c.claim_id.in_(remove)))
            c.execute(delete(table).where(table.c.family_id==family,table.c.id.in_(remove)))
    c.execute(delete(revisions).where(revisions.c.family_id==family,revisions.c.source_id.in_(raw)))
    c.execute(update(sources).where(sources.c.family_id==family,sources.c.id.in_(raw))
              .values(text='',data={'retention':'EXPIRED'},deleted=True,revision=sources.c.revision+1))
    # Do not let a queued compile turn the digest back into an alleged transcript.
    c.execute(update(jobs).where(jobs.c.family_id==family,jobs.c.scope=='session:'+sid,
              jobs.c.status.in_(('PENDING','RUNNING','RETRY','NOT_CONFIGURED')))
              .values(status='DONE',mode='RETENTION',error=None,lease_token=None,lease_until=None))
    # The timed sweep can retain the household's counters without keeping any raw
    # words, source IDs or judgments. Explicit corrections, erasure and withdrawal
    # continue to invalidate the corresponding checkpoints through the existing path.
    from ..coaching_health import retained_metrics
    totals = retained_metrics(session['checkpoint'])
    if totals:
        c.execute(update(sessions).where(sessions.c.family_id == family, sessions.c.id == sid)
                  .values(checkpoint=totals))
    return len(raw)


def sweep(repo, family, *, at=None, live_session=None):
    """Idempotent daily maintenance. Session creation uses the same family transaction lock."""
    if live_session is not None and live_session():
        return 'LIVE',0
    current=at or datetime.now(timezone.utc)
    timestamp=current.isoformat()
    cutoff=(current-timedelta(days=RAW_DAYS)).isoformat()
    with repo.transaction(write=True) as c:
        if not repo._family(c,family,consent=False)['consent']:
            return 'NO_CONSENT',0
        previous=c.scalar(select(retention_runs.c.checked_at).where(retention_runs.c.family_id==family))
        if previous and previous[:10]==timestamp[:10]:
            return 'ALREADY_CHECKED',0
        if (live_session() if live_session is not None else c.scalar(select(sessions.c.id).where(
                sessions.c.family_id==family,sessions.c.status=='LIVE').limit(1))):
            return 'LIVE',0
        # A parent's late correction must not restart the clock for every turn.
        collected=func.coalesce(revisions.c.record['recorded_at'].as_string(),sources.c.recorded_at)
        eligible=select(sources.c.session_id).outerjoin(revisions,and_(revisions.c.family_id==family,
            revisions.c.source_id==sources.c.id,revisions.c.revision==1)).where(
            sources.c.family_id==family,sources.c.kind=='TRANSCRIPT',sources.c.deleted.is_(False)
            ).group_by(sources.c.session_id).having(func.max(collected)<=cutoff)
        target=list(c.execute(select(sessions).where(sessions.c.family_id==family,sessions.c.status=='ENDED',
            sessions.c.id.in_(eligible)).order_by(sessions.c.created_at,sessions.c.id)).mappings())
        count=sum(_expire(c,repo,family,session,timestamp) for session in target)
        c.execute(delete(retention_runs).where(retention_runs.c.family_id==family))
        c.execute(retention_runs.insert().values(family_id=family,checked_at=timestamp))
        if count:
            c.execute(delete(memory_documents).where(memory_documents.c.family_id==family))
            repo._bump(c,family)
            repo.schedule_file_erasure(c, compact=True)
        return 'CHECKED',count


def redact(c,repo,family,original):
    """Remove any digest entries that relied on this exact source and retire old digest consumers."""
    sid=original['session_id'] or (original['data'].get('from_session')
        if original['data'].get('origin')=='FAMILY_NOTEBOOK' else None)
    if not sid:
        return set()
    where=(session_digests.c.family_id==family,session_digests.c.session_id==sid)
    parts=c.scalar(select(session_digests.c.sections).where(*where))
    if not parts:
        return set()
    if original['kind']==DIGEST:
        remaining=[]
    else:
        remaining=[p for p in parts if not any(r['source_id']==original['id'] for r in p['source_refs'])]
        if len(remaining)==len(parts):
            return set()
    c.execute(delete(session_digests).where(*where))
    if remaining:
        c.execute(session_digests.insert().values(family_id=family,session_id=sid,sections=remaining))
    digest=_stored_digest(c,family,sid)
    if not digest or digest['deleted'] or original['kind']==DIGEST:
        return set()
    did=digest['id']
    # Surviving contributions are verified separately; consumers of the old digest
    # cannot carry a corrected or removed quotation into a prepared session.
    possible={p['claim_id'] for p in remaining if 'claim_id' in p}
    keep=set(c.execute(select(claims.c.id).where(claims.c.family_id==family,claims.c.id.in_(possible),
                                                 claims.c.active.is_(True))).scalars())
    updated=dict(source_id=did,revision=digest['revision']+1)
    c.execute(update(claims).where(claims.c.family_id==family,claims.c.id.in_(keep)).values(source_refs=[]))
    # A bookmarked second excerpt can outlive removal of the first. Keep its
    # exact original lineage, and prevent the old digest revision invalidating it.
    surviving_refs=_references(remaining)
    notebooks=[]
    for note in c.execute(select(sources).where(sources.c.family_id==family,sources.c.deleted.is_(False),
                    sources.c.kind=='PARENT_NOTE',sources.c.data['origin'].as_string()=='FAMILY_NOTEBOOK')).mappings().all():
        details=note['data']
        lineage=details.get('retained_originals')
        if (lineage and all(r in surviving_refs for r in lineage) and
                any(r['source_id']==did for r in details.get('source_refs',()))):
            detached=dict(details,source_refs=[r for r in details['source_refs'] if r['source_id']!=did])
            c.execute(update(sources).where(sources.c.family_id==family,sources.c.id==note['id']).values(data=detached))
            notebooks.append((note['id'],dict(detached,source_refs=[*detached['source_refs'],updated])))
    # Link IDs are stable, but obsolete originals and digest refs must not linger.
    c.execute(delete(links).where(links.c.family_id==family,links.c.relation=='REBASED_FROM',links.c.from_id==did))
    affected=repo._invalidate(c,family,did)
    for nid,data in notebooks:
        c.execute(update(sources).where(sources.c.family_id==family,sources.c.id==nid).values(data=data))
    for table in (claims,links,entities):
        # Session records have an independent lifetime, as in explicit turn erasure.
        c.execute(delete(table).where(table.c.family_id==family,table.c.id.in_(affected-keep)))
    c.execute(update(claims).where(claims.c.family_id==family,claims.c.id.in_(keep))
              .values(active=True,source_refs=[updated]))
    c.execute(update(sources).where(sources.c.id==did,sources.c.family_id==family).values(
        text=_display(remaining),revision=updated['revision'],deleted=not bool(remaining),
        data=_metadata(remaining) if remaining else {}))
    for r in _references(remaining):
        c.execute(links.insert().values(id=stable(did,r['source_id']),family_id=family,from_id=did,
            to_id=r['source_id'],relation='REBASED_FROM',basis='OBSERVED',source_refs=[updated],
            active=True,origin_job='RETENTION'))
    return affected | {did}
