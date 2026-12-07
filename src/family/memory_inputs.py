"""Capture family observations against the actual child, session and version."""
from uuid import UUID
from ..guided_events import parent_memory_command

from .child_memory import normalized
from .evidence import reliable_source
from .repository import ContextError, ref, stable


def _session(service, payload, phase):
    sid = payload.get('session_id')
    app = service.rehearsal
    if not app.context_session or app.context_session['id'] != sid:
        raise ContextError('SESSION_NOT_FOUND')
    session = service.repo.session(service.family_id, sid)
    if session['status'] != phase or not session['child_id']:
        raise ContextError('MEMORY_SESSION_UNAVAILABLE')
    return session


def _source(service, session, tid):
    if not isinstance(tid,str) or not tid:
        raise ContextError('MEMORY_EVIDENCE_UNAVAILABLE')
    record = service.repo.source(service.family_id, stable(service.family_id, session['id'] + ':' + tid))
    if (record['kind'] != 'TRANSCRIPT' or record['session_id'] != session['id']
            or record['subject_id'] not in (session['child_id'], session['parent_id'])
            or not reliable_source(record)):
        raise ContextError('MEMORY_EVIDENCE_UNAVAILABLE')
    return record


def highlight(service, payload, *, command=None):
    with service.repo.plan_transaction():
        session = _session(service, payload, 'LIVE')
        target = _source(service, session, payload.get('turn_id'))
        if (target['subject_id'] != session['child_id'] or target['data'].get('speaker') != 'CHILD'
                or target['data']['transcript_version'] != payload.get('transcript_version')):
            raise ContextError('MEMORY_EVIDENCE_UNAVAILABLE')
        refs = [ref(target)]
        if command:
            parent = _source(service, session, command['turn_id'])
            if parent['subject_id'] != session['parent_id'] or not parent_memory_command(parent['data']):
                raise ContextError('MEMORY_EVIDENCE_UNAVAILABLE')
            refs.append(ref(parent))
        # Mark this occurrence. The retained quote is an exact excerpt, even for long turns.
        event = stable('highlight', *[(r['source_id'], r['revision']) for r in refs])
        return service.notebook.write(session['child_id'], target['text'][:220],
            dict(origin='FAMILY_NOTEBOOK', basis='OBSERVED', memory_kind='HIGHLIGHT',
                 source_refs=refs, from_session=session['id']), event)


def spoken_highlight(service, state, command):
    prior = [t for t in state.turns.values() if t['turn_id'] != command['turn_id']
             and t['transcript_status'] in ('FINAL','CORRECTED') and t['end_ms'] <= command['start_ms']]
    target = max(prior, key=lambda t:t['end_ms'], default=None)
    if not target or target['speaker'] != 'CHILD':
        return
    try:
        highlight(service, dict(session_id=state.session_id,turn_id=target['turn_id'],
            transcript_version=target['transcript_version']), command=command)
    except ContextError as error:
        if str(error) != 'MEMORY_EVIDENCE_UNAVAILABLE':
            raise


def review_note(service, payload):
    with service.repo.plan_transaction():
        session = _session(service, payload, 'ENDED')
        action, key = payload.get('action'), payload.get('section')
        event = payload.get('event_id')
        try:
            UUID(event)
        except (TypeError,ValueError,AttributeError):
            raise ContextError('INVALID_EVENT_ID') from None
        data = dict(origin='FAMILY_NOTEBOOK', basis='PARENT_REPORTED', from_session=session['id'])
        if action == 'closing_line':
            data.update(memory_kind='CHILD_REFLECTION', capture='PARENT_RECORDED_CHILD_WORDS')
            text=payload.get('text')
            if not isinstance(text,str) or not 1<=len(text.strip())<=500:
                raise ContextError('INVALID_NOTEBOOK_TEXT')
            return service.repo.put_source(service.family_id,external_key='closing:'+session['id'],
                text_value=text,kind='PARENT_NOTE',subject_id=session['child_id'],session_id=session['id'],
                data=data,event_id=event,queue=False)
        record = service.rehearsal.review or {}
        if record.get('session_id') != session['id'] or record.get('status') != 'READY':
            raise ContextError('REVIEW_UNAVAILABLE')
        point = (record.get('sections') or {}).get(key)
        if not point or action not in ('confirm','edit','dismiss'):
            raise ContextError('REVIEW_UNAVAILABLE')
        refs = []
        for turn in point['evidence']:
            row = _source(service,session,turn['turn_id'])
            if row['text'] != turn['text'] or row['data']['speaker'] != turn['speaker']:
                raise ContextError('MEMORY_EVIDENCE_UNAVAILABLE')
            refs.append(ref(row))
        if not refs:
            raise ContextError('MEMORY_EVIDENCE_UNAVAILABLE')
        # Facilitator feedback belongs to this conversation; never present it as a child's trait.
        kind = dict(child_moment='REASONING_OBSERVATION', revisit='OPEN_QUESTION',
                    keep_doing='SESSION_PARENT_FEEDBACK', try_next_time='SESSION_PARENT_FEEDBACK')[key]
        data.update(memory_kind=kind, source_refs=refs, review_section=key,
                    replaces=[kind, normalized(point['message'])])
        if action=='dismiss':
            data['decision']='DISMISS'
        text = {'confirm':point['message'],'edit':payload.get('text'),'dismiss':'Dismissed'}[action]
        if not isinstance(text,str) or not 1<=len(text.strip())<=500:
            raise ContextError('INVALID_NOTEBOOK_TEXT')
        external = 'review-memory:'+session['id']+':'+key
        return service.repo.put_source(service.family_id, external_key=external,
            text_value=text,kind='PARENT_NOTE',subject_id=session['child_id'] if kind!='SESSION_PARENT_FEEDBACK' else session['parent_id'],
            session_id=session['id'],data=data,event_id=event,queue=False)


def photo_description(service, payload):
    from ..session_materials import inspect_materials, photo_digest
    child = payload.get('child_id')
    service.repo.person(service.family_id, child, 'CHILD')
    photo = payload.get('photo')
    photo_digest(photo)
    provider = getattr(service.rehearsal.session_starters, 'provider', None)
    if not provider:
        raise ContextError('PHOTO_RECOGNITION_UNAVAILABLE')
    material, _ = inspect_materials(provider, '', photo, None, [], lambda:True,language=service.language)
    service.repo.person(service.family_id, child, 'CHILD')
    book = (material.get('printed_book') or {}).get('title')
    words = [book] if book else []
    words.extend(material['visible_materials'])
    words.extend(material.get('material_observations', [])[:1])
    return dict(text=' · '.join(dict.fromkeys(words))[:500])
