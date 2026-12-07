"""Carry an evidence-backed follow-up from an ended review into plan editing."""
from sqlalchemy import select

from .evidence import reliable_source
from .inquiry import valid_sources
from .models import sources
from .repository import ContextError, ref, stable


def follow_up_sources(service, session, state):
    """Capture the exact persisted revisions while the original session is available."""
    if (not session or not session['child_id'] or service.recording_test or not service.companion
            or session['child_id'] != service.companion.child_id):
        return {}
    family = service.family_id
    expected = {stable(family, state.session_id + ':' + turn['turn_id']): turn
                for turn in state.turns.values() if turn['transcript_status'] in ('FINAL', 'CORRECTED')}
    with service.repo.transaction() as connection:
        rows = connection.execute(select(sources).where(
            sources.c.family_id == family, sources.c.session_id == state.session_id,
            sources.c.kind == 'TRANSCRIPT', sources.c.deleted.is_(False))).mappings()
        result = {}
        for row in rows:
            turn = expected.get(row['id'])
            if (turn and row['text'] == turn['text'].strip()
                    and row['data'].get('transcript_version') == turn['transcript_version']
                    and row['data'].get('speaker') == turn['speaker']):
                result[turn['turn_id']] = ref(row)
        return result


def follow_up_refs(record):
    if record['status'] != 'READY':
        return []
    point = record['sections'].get('revisit')
    if not point or not point['evidence']:
        return []
    sources_at_end = record.get('follow_up_sources', {})
    refs = [sources_at_end.get(turn['turn_id']) for turn in point['evidence']]
    return refs if all(refs) else []


def open_follow_up(rehearsal, payload):
    unavailable = 'This follow-up is no longer available.'
    if set(payload) != {'session_id', 'section'} or payload['section'] != 'revisit':
        raise ContextError(unavailable)
    record = rehearsal.review
    sid = payload['session_id']
    service = rehearsal.context_service
    if not record or rehearsal.phase != 'ended' or record['session_id'] != sid or not service.companion:
        raise ContextError(unavailable)
    refs = follow_up_refs(record)
    if not refs:
        raise ContextError(unavailable)
    family = service.family_id
    with service.repo.plan_transaction() as connection:
        row = service.repo.session(family, sid)
        child = row['child_id']
        if row['status'] != 'ENDED' or child != service.companion.child_id:
            raise ContextError(unavailable)
        evidence = valid_sources(connection, family, refs)
        if not evidence or any(source['session_id'] != sid or not reliable_source(source) for source in evidence):
            raise ContextError(unavailable)
        starter = service.rehearsal.session_starters.recommend_continuation(
            dict(text=record['sections']['revisit']['message'], source_refs=refs), child, language=service.language)
    return dict(choice=dict(starter['item'], opening=starter['brief']['opening'], child_id=child))
