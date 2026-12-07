"""A parent-owned note and the separate line a child may choose to start with."""
from uuid import uuid4

from sqlalchemy import select, update

from .models import sources, workbench_onboarding as onboarding, workbench_turns
from .repository import ContextError, stable


TEXT_FIELDS = ('observation', 'parent_wish', 'shared_idea')


def _scope(family, child):
    return onboarding.c.family_id == family, onboarding.c.child_id == child


def _parent_view(c, family, child):
    row = c.execute(select(onboarding).where(*_scope(family, child))).mappings().first()
    source = None
    if row and row['source_id']:
        source = c.execute(select(sources).where(sources.c.id == row['source_id'],
            sources.c.family_id == family, sources.c.subject_id == child, sources.c.deleted.is_(False))).mappings().first()
        if source and source['data'].get('decision') == 'DISMISS':
            source = None
    view = {field: row[field] if row else '' for field in TEXT_FIELDS}
    if source:
        view['observation'] = source['text']
    settled = row['settled'] if row else bool(c.scalar(select(workbench_turns.c.id).where(
        workbench_turns.c.family_id == family, workbench_turns.c.child_id == child).limit(1)))
    return row, source, dict(view, version=row['version'] if row else 0, remember=bool(source), can_offer=not settled)


def parent_request(workbench, route, payload):
    family, child, repo = workbench.family, payload.get('child_id'), workbench.repo
    if not isinstance(child, str) or not child:
        raise ContextError('PERSON_NOT_IN_FAMILY')
    invalidated = set()
    with repo.plan_transaction() as c:
        repo._family(c, family)
        repo._person(c, family, child, 'CHILD')
        row, source, previous = _parent_view(c, family, child)
        if route == 'onboarding/view':
            return previous
        requested = {}
        for field in TEXT_FIELDS:
            text = payload.get(field)
            if not isinstance(text, str) or len(text) > 500:
                raise ContextError('INVALID_ONBOARDING_NOTE')
            requested[field] = text.strip()
        version, remember = payload.get('version'), payload.get('remember')
        if type(version) is not int or version < 0 or type(remember) is not bool or (remember and not requested['observation']):
            raise ContextError('INVALID_ONBOARDING_NOTE')
        if row and remember == previous['remember'] and all(previous[k] == v for k, v in requested.items()):
            return previous
        if version != previous['version']:
            raise ContextError('ONBOARDING_VERSION_CHANGED')
        # Only the explicitly remembered observation enters the family notebook. Its
        # source remains authoritative if the parent later corrects it in history.
        observation = requested['observation']
        if remember:
            if not source or observation != source['text']:
                if source:
                    invalidated.add(source['id'])
                source = workbench.service.notebook.write(child, observation, {
                    'origin':'FAMILY_NOTEBOOK', 'basis':'PARENT_REPORTED', 'memory_kind':'EXPERIENCE',
                    'date_unknown':True},
                    str(uuid4()), previous=source, invalidated=invalidated)
        elif source:
            invalidated.update(repo.erase_source(family, source['id'], source['revision']))
            source = None
        settled = not previous['can_offer']
        shared = requested['shared_idea']
        if settled or (observation != previous['observation'] and shared == previous['shared_idea']):
            shared = ''
        values = dict(requested, observation='' if source else observation,
                      shared_idea=shared, source_id=source['id'] if source else None,
                      settled=settled, version=version+1)
        if row:
            c.execute(update(onboarding).where(*_scope(family, child)).values(**values))
            if any(previous[field] and requested[field] != previous[field] for field in TEXT_FIELDS):
                repo.schedule_file_erasure(c)
        else:
            c.execute(onboarding.insert().values(family_id=family, child_id=child, **values))
        result = _parent_view(c, family, child)[2]
    if invalidated:
        workbench.service.invalidate_preparation(invalidated)
        workbench.service.rehearsal.invalidate_review()
        workbench.service.rehearsal.forget_sources(invalidated)
    return result


def starter(c, family, child, chat):
    if chat['title'] or chat['id'] != stable('workbench', family, child):
        return '', None
    row = c.execute(select(onboarding.c.shared_idea, onboarding.c.version).where(
        *_scope(family, child), onboarding.c.settled.is_(False), onboarding.c.shared_idea != '')).first()
    return (row.shared_idea, row.version) if row else ('', None)


def consume(c, repo, family, child):
    # Sending a different idea settles the offer too. Viewing or editing it does not.
    result = c.execute(update(onboarding).where(*_scope(family, child), onboarding.c.settled.is_(False))
                       .values(shared_idea='', settled=True, version=onboarding.c.version+1))
    if result.rowcount:
        repo.schedule_file_erasure(c)
