"""Persist and deliver explicit, local workbench reminders without starting work."""
from datetime import datetime, timedelta, timezone
import re
from uuid import UUID

from sqlalchemy import select, update

from .models import workbench_chats as chats, workbench_checkins as checkins, workbench_projects as projects
from .models import workbench_reminders as reminders
from .repository import ContextError


def scoped(family, child):
    return (reminders.c.family_id == family, reminders.c.child_id == child)


def _offer_handled(c, family, child, project):
    return c.scalar(select(checkins.c.project_id).where(checkins.c.family_id == family,
        checkins.c.child_id == child, checkins.c.project_id == project)) is not None


def _finish_offer(c, family, child, project):
    if not _offer_handled(c, family, child, project):
        c.execute(checkins.insert().values(family_id=family, child_id=child, project_id=project))


def check_in(c, family, child, chat, versions):
    project = chat['project_id']
    ready = [item for item in versions if item['ready_at'] and not item['failed_at']]
    if not project or not ready or not ready[-1]['interacted_at']:
        return None
    if _offer_handled(c, family, child, project) or c.scalar(select(reminders.c.id).where(
            *scoped(family, child), reminders.c.project_id == project).limit(1)):
        return None
    return {'project_id': project, 'chat_id': chat['id'], 'preview_ids': [item['id'] for item in ready[-2:]]}


def schedule(payload):
    try:
        local, zone = payload['local_time'], payload['zone']
        if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d', local):
            raise ValueError
        wall = datetime.fromisoformat(local)
        if not re.fullmatch(r'[A-Za-z0-9_+/-]{1,80}', zone):
            raise ValueError
        due = payload['due_at']
        if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:00\.000Z', due):
            raise ValueError
        utc = datetime.fromisoformat(due[:-1]).replace(tzinfo=timezone.utc)
        offset = (utc.replace(tzinfo=None) - wall).total_seconds()
        if abs(offset) > 14*3600 or offset % (15*60):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise ContextError('INVALID_REMINDER_TIME') from None
    return {'due_at': utc.isoformat(), 'local_time': local, 'zone': zone}


def _project(c, family, child, identifier):
    if not isinstance(identifier, str):
        raise ContextError('WORKBENCH_PROJECT_NOT_FOUND')
    row = c.execute(select(projects.c.title).where(projects.c.id == identifier,
        projects.c.family_id == family, projects.c.child_id == child)).first()
    if row is None:
        raise ContextError('WORKBENCH_PROJECT_NOT_FOUND')
    return row.title


def _version_ok(workbench, c, child, project, identifier):
    artifact = workbench._artifact(c, child, identifier)
    return bool(artifact and artifact['ready_at'] and not artifact['failed_at'] and c.scalar(
        select(chats.c.id).where(chats.c.id == artifact['chat_id'], chats.c.family_id == workbench.family,
            chats.c.child_id == child, chats.c.project_id == project)))


def _write_time(c, where, changes, timestamp):
    if changes['due_at'] <= timestamp:
        raise ContextError('REMINDER_TIME_PASSED')
    if where:
        c.execute(update(reminders).where(*where).values(**changes))
    else:
        c.execute(reminders.insert().values(**changes))


def _close(c, *where):
    c.execute(update(reminders).where(*where).values(closed=True, text='', preview_ids=[]))


def _can_claim(payload, timestamp):
    offset = payload.get('utc_offset_minutes')
    if payload.get('claim') is not True or type(offset) is not int or abs(offset) > 14*60 or offset % 15:
        return False
    local = datetime.fromisoformat(timestamp) + timedelta(minutes=offset)
    return 8 <= local.hour < 21


def operate(workbench, c, child, person, action, payload, timestamp):
    family = workbench.family
    scope = scoped(family, child)

    if action == 'list':
        query = select(reminders, projects.c.title.label('project_title')).join_from(reminders, projects,
            reminders.c.project_id == projects.c.id).where(*scope, reminders.c.closed.is_(False),
                projects.c.family_id == family, projects.c.child_id == child).order_by(reminders.c.due_at, reminders.c.id)
        items, announcement = [], None
        can_claim = _can_claim(payload, timestamp)
        for row in c.execute(query).mappings().all():
            if not all(_version_ok(workbench, c, child, row['project_id'], version) for version in row['preview_ids']):
                _close(c, *scope, reminders.c.id == row['id'])
                workbench.repo.schedule_file_erasure(c)
                continue
            key = ('id', 'project_id', 'project_title', 'text', 'preview_ids', 'due_at', 'local_time', 'zone', 'revision')
            data = {field: row[field] for field in key}
            data['due'] = row['due_at'] <= timestamp
            if announcement is None and can_claim and data['due'] and not row['claimed_at']:
                claimed = c.execute(update(reminders).where(*scope, reminders.c.id == row['id'],
                    reminders.c.revision == row['revision'], reminders.c.claimed_at.is_(None),
                    reminders.c.closed.is_(False)).values(claimed_at=timestamp)).rowcount
                if claimed:
                    announcement = {'id': row['id'], 'revision': row['revision']}
            items.append(data)
        return {'items': items, 'announcement': announcement}

    if action in ('off', 'decline-check-in'):
        project = payload.get('project_id')
        _project(c, family, child, project)
        _finish_offer(c, family, child, project)
        if action == 'off':
            _close(c, *scope, reminders.c.project_id == project, reminders.c.closed.is_(False))
            workbench.repo.schedule_file_erasure(c)
        return {}

    try:
        identifier = str(UUID(payload['id']))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ContextError('INVALID_REMINDER') from None
    where = (*scope, reminders.c.id == identifier)
    existing = c.execute(select(reminders).where(*where)).mappings().first()
    if action == 'save':
        if existing:
            return {'id': identifier}
        chat = workbench._chat(c, child, payload.get('chat_id'))
        project = chat['project_id']
        _project(c, family, child, project)
        versions = payload.get('preview_ids')
        if (not isinstance(versions, list) or len(versions) > 2 or
                any(not isinstance(item, str) for item in versions) or len(set(versions)) != len(versions) or
                not all(_version_ok(workbench, c, child, project, item) for item in versions)):
            raise ContextError('WORKBENCH_PREVIEW_NOT_READY')
        text = payload.get('text')
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise ContextError('INVALID_REMINDER_TEXT')
        if c.scalar(select(reminders.c.id).where(reminders.c.id == identifier)):
            raise ContextError('INVALID_REMINDER')
        _write_time(c, (), dict(id=identifier, family_id=family, child_id=child, project_id=project,
            chat_id=chat['id'], text=text, preview_ids=versions, revision=1, closed=False, **schedule(payload)), timestamp)
        _finish_offer(c, family, child, project)
        return {'id': identifier}

    if not existing or existing['closed'] or payload.get('revision') != existing['revision']:
        raise ContextError('REMINDER_CHANGED')
    if action == 'snooze':
        _write_time(c, where, dict(**schedule(payload), revision=existing['revision']+1, claimed_at=None), timestamp)
        return {'id': identifier}
    if action == 'open':
        chat = workbench._chat(c, child, existing['chat_id'])
        versions = existing['preview_ids']
        if chat['project_id'] != existing['project_id'] or not all(
                _version_ok(workbench, c, child, existing['project_id'], item) for item in versions):
            raise ContextError('REMINDER_CHANGED')
        result = {'view': workbench._view(c, child, person, chat), 'preview_ids': versions}
    elif action == 'dismiss':
        result = {}
    else:
        raise ContextError('UNKNOWN_WORKBENCH_REQUEST')
    _close(c, *where)
    workbench.repo.schedule_file_erasure(c)
    return result
