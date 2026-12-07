"""Local, child-scoped text conversations and durable Codex work receipts."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
import os
from queue import Empty, SimpleQueue
from secrets import token_urlsafe
from threading import Event, RLock
from time import monotonic
from uuid import UUID, uuid4

from sqlalchemy import delete, select, update

from .models import entities, family_preferences, sources, workbench_chats as chats, workbench_checkins, workbench_gallery as gallery
from .models import workbench_outputs as outputs, workbench_projects as projects, workbench_reminders, workbench_turns as turns
from .repository import ContextError, now, stable
from . import workbench_onboarding
from .planning_budget import PlanningLimit
from .workbench_codex import CodexUnavailable


ACTIVE = ('QUEUED', 'RUNNING', 'STOPPING')


@dataclass
class Actions:
    stop: Event = field(default_factory=Event)
    followups: SimpleQueue = field(default_factory=SimpleQueue)
    preview: dict | None = None
    previous_preview: str | None = None
    previous_title: str | None = None
    first_reply_at: str | None = None
    turn_id: str | None = None
    previous_turn_id: str | None = None
    base_preview_id: str | None = None
    full_preview_only: bool = False
    used_preview_edit: bool = False
    erased_inputs: tuple = ()
    usage: dict | None = None

    @property
    def cancelled(self):
        return self.stop.is_set()

    def drain(self):
        while not self.followups.empty():
            try:
                yield self.followups.get_nowait()
            except Empty:
                return


class Workbench:
    def __init__(self, family, runner, max_turns=4, *, reminder_clock=now, account_budget=None):
        self.family = family.family_id
        self.service = family
        family.workbench_enabled = True
        self.repo = family.repo
        self.runner = runner
        self.max_turns = max_turns
        self.account_budget = account_budget
        if account_budget is not None:
            self.daily_limits = (int(os.getenv('AGORA_WORKBENCH_DAILY_TURNS', '12')),
                                 int(os.getenv('AGORA_WORKBENCH_SERVICE_DAILY_TURNS', '120')))
            if min(self.daily_limits) < 0:
                raise ValueError('Workbench turn limits must be nonnegative.')
        self.reminder_clock = reminder_clock
        self.grants = {}
        self.preview_tickets = {}
        self.actions = {}
        self.lock = RLock()
        self.runners = [runner]
        if hasattr(runner, 'new_connection'):
            self.runners.append(runner.new_connection())
        self.available = list(self.runners)
        self.executor = ThreadPoolExecutor(max_workers=len(self.runners), thread_name_prefix='workbench')
        with self.repo.transaction(write=True) as c:
            c.execute(update(turns).where(turns.c.family_id == self.family, turns.c.status.in_(ACTIVE),
                                         turns.c.dispatched.is_(False)).values(status='STOPPED'))
            c.execute(update(turns).where(turns.c.family_id == self.family, turns.c.status.in_(ACTIVE))
                      .values(status='UNKNOWN'))
            from .workbench_evidence import backfill
            children = c.scalars(select(projects.c.child_id).where(projects.c.family_id == self.family).distinct()).all()
            for child in children:
                backfill(c, self.family, child)

    def open(self, child):
        if not isinstance(child, str) or not child:
            raise ContextError('PERSON_NOT_IN_FAMILY')
        with self.lock:
            with self.repo.transaction(write=True) as c:
                self.repo._family(c, self.family)
                self.repo._person(c, self.family, child, 'CHILD')
                self._ensure_first_chat(c, child)
            return self._grant(child)

    def open_gallery(self):
        with self.lock, self.repo.transaction() as c:
            self.repo._family(c, self.family)
            return self._grant(None)

    def open_evidence(self, payload):
        identifier, revision, child = (payload.get(key) for key in ('record_id', 'revision', 'child_id'))
        if not isinstance(identifier, str) or type(revision) is not int or not isinstance(child, str):
            raise ContextError('WORKBENCH_SOURCE_NOT_FOUND')
        guard = (identifier, revision, child)
        with self.lock, self.repo.transaction() as c:
            self.repo._family(c, self.family)
            record = self._evidence(c, guard)
            data = record['data']
            opened = self._open_preview(c, None, None, data['preview_id'], data['project_id'], guard)
            return dict(url=opened['url'], title=data['project_title'], text=record['text'])

    def _evidence(self, c, guard):
        from .inquiry import valid_sources
        from .workbench_evidence import KIND
        identifier, revision, child = guard
        records = valid_sources(c, self.family, [dict(source_id=identifier, revision=revision)], child_id=child)
        if not records or records[0]['kind'] != KIND:
            raise ContextError('WORKBENCH_SOURCE_NOT_FOUND')
        return records[0]

    def _grant(self, child):
        current = monotonic()
        self.grants = {k: v for k, v in self.grants.items()
                       if (self.account_budget is not None or v[0] != child) and v[1] > current}
        if len(self.grants) >= 128:
            del self.grants[next(iter(self.grants))]
        token = token_urlsafe(32)
        self.grants[token] = child, current + 8 * 3600
        return {'grant': token}

    def _ensure_first_chat(self, c, child):
        chat_id = stable('workbench', self.family, child)
        if c.scalar(select(chats.c.id).where(chats.c.id == chat_id)):
            return
        first = c.execute(select(turns.c.inputs, turns.c.created_at).where(
            *self._scope(child), turns.c.chat_id == chat_id).order_by(turns.c.created_at).limit(1)).first()
        artifact = c.execute(select(outputs.c.title, outputs.c.prepared_at).where(
            outputs.c.family_id == self.family, outputs.c.chat_id == chat_id,
            outputs.c.html.is_not(None)).order_by(outputs.c.prepared_at).limit(1)).first()
        project_id = None
        if artifact:
            project_id = stable('workbench-project', chat_id)
            c.execute(projects.insert().values(id=project_id, family_id=self.family, child_id=child,
                      title=artifact.title, created_at=artifact.prepared_at))
        c.execute(chats.insert().values(id=chat_id, family_id=self.family, child_id=child, project_id=project_id,
                  title=self._chat_title(first.inputs[0]['text']) if first else '',
                  created_at=first.created_at if first else now()))
        if artifact:
            from .workbench_evidence import backfill
            backfill(c, self.family, child)

    @staticmethod
    def _chat_title(text):
        return ' '.join(text.split())[:80]

    def _chat(self, c, child, chat_id):
        if chat_id is None:
            chat_id = stable('workbench', self.family, child)
        if not isinstance(chat_id, str):
            raise ContextError('WORKBENCH_CHAT_NOT_FOUND')
        chat = c.execute(select(chats).where(chats.c.family_id == self.family, chats.c.child_id == child,
                         chats.c.id == chat_id)).mappings().first()
        if not chat:
            raise ContextError('WORKBENCH_CHAT_NOT_FOUND')
        return chat

    def _new_chat(self, c, child, project_id):
        if project_id is not None:
            if not isinstance(project_id, str) or not c.scalar(select(projects.c.id).where(
                    projects.c.family_id == self.family, projects.c.child_id == child, projects.c.id == project_id)):
                raise ContextError('WORKBENCH_PROJECT_NOT_FOUND')
        empty = c.scalar(select(chats.c.id).where(chats.c.family_id == self.family, chats.c.child_id == child,
                         chats.c.project_id == project_id, chats.c.title == '').order_by(chats.c.created_at).limit(1))
        if empty:
            return self._chat(c, child, empty)
        chat_id = str(uuid4())
        c.execute(chats.insert().values(id=chat_id, family_id=self.family, child_id=child,
                                        project_id=project_id, title='', created_at=now()))
        return self._chat(c, child, chat_id)

    def clear(self):
        with self.lock:
            self.grants.clear()
            self.preview_tickets.clear()
            for actions in self.actions.values():
                actions.stop.set()
            for runner in self.runners:
                if runner:
                    runner.close()

    def close(self):
        self.clear()
        self.executor.shutdown(wait=True)
        for runner in self.runners:
            if runner:
                runner.close()

    def _scope(self, child):
        return turns.c.family_id == self.family, turns.c.child_id == child

    def _view(self, c, child, person, chat):
        from .workbench_reminders import check_in
        if self.account_budget is not None:
            remaining = self.account_budget.workbench_remaining(self.family, *self.daily_limits)
            busy = set(c.scalars(select(turns.c.chat_id).where(*self._scope(child), turns.c.status.in_(ACTIVE))))
        else:
            receipts = list(c.execute(select(turns.c.chat_id, turns.c.dispatched, turns.c.status)
                                      .where(*self._scope(child))))
            remaining = self.max_turns - sum(row.dispatched or row.status in ACTIVE for row in receipts)
            busy = {row.chat_id for row in receipts if row.status in ACTIVE}
        conversations = [dict(row, busy=row['id'] in busy) for row in c.execute(select(
            chats.c.id, chats.c.title, chats.c.project_id).where(chats.c.family_id == self.family,
            chats.c.child_id == child).order_by(chats.c.created_at, chats.c.id)).mappings()]
        project_rows = list(c.execute(select(projects.c.id, projects.c.title).where(
            projects.c.family_id == self.family, projects.c.child_id == child)
            .order_by(projects.c.created_at, projects.c.id)).mappings())
        audience = c.scalar(select(family_preferences.c.language).where(
            family_preferences.c.family_id == self.family)) or 'en'
        project_chats = self._project_chats(c, child, chat)
        by_turn = self._output_index(c, project_chats)
        versions = [self._preview_metadata(by_turn, row['turn_id'])['preview'] for row in sorted(
            (row for row in by_turn.values() if row['turn_id'] == row['preview_id']),
            key=lambda row: (row['prepared_at'], row['turn_id']))]
        working = next((version for version in reversed(versions) if version['ready_at'] and not version['failed_at']), None)
        starting_idea, idea_version = workbench_onboarding.starter(c, self.family, child, chat)
        return {'name': person['name'], 'chat_id': chat['id'], 'project_id': chat['project_id'],
                'projects': [dict(row) for row in project_rows], 'chats': conversations,
                'project_busy': any(cid != chat['id'] and cid in busy for cid in project_chats),
                'gallery': self._gallery(c, child), 'working': working, 'versions': versions,
                'language': audience, 'ready': bool(self.runner), 'remaining': max(0, remaining),
                'turn_limit_period': 'day' if self.account_budget is not None else 'rehearsal',
                'starting_idea': starting_idea, 'starting_idea_version': idea_version,
                'reminder_scope': stable('workbench-reminders', self.family, child),
                'check_in': check_in(c, self.family, child, chat, versions),
                'turns': self._turn_history(c, child, [chat['id']], by_turn)}

    def _output_index(self, c, chat_ids):
        indexed = c.execute(select(outputs.c.turn_id, outputs.c.preview_id, outputs.c.title,
            outputs.c.first_reply_at, outputs.c.prepared_at, outputs.c.ready_at, outputs.c.failed_at,
            outputs.c.interacted_at).where(outputs.c.family_id == self.family, outputs.c.chat_id.in_(chat_ids))
            ).mappings().all()
        return {row['turn_id']: row for row in indexed}

    def _turn_history(self, c, child, chat_ids, by_turn):
        rows = c.execute(select(turns).where(*self._scope(child), turns.c.chat_id.in_(chat_ids)).order_by(
            turns.c.created_at, turns.c.id)).mappings()
        return [dict({key: row[key] for key in ('id', 'chat_id', 'inputs', 'answers', 'status', 'usage', 'created_at')},
                     **self._preview_metadata(by_turn, row['id'])) for row in rows]

    def _family_projects(self):
        return select(projects.c.id, projects.c.title, projects.c.child_id, entities.c.name).join_from(
            projects, entities, projects.c.child_id == entities.c.id).where(projects.c.family_id == self.family,
            entities.c.family_id == self.family, entities.c.kind == 'CHILD', entities.c.active.is_(True))

    def _history(self, c, project_id):
        if not isinstance(project_id, str):
            raise ContextError('WORKBENCH_PROJECT_NOT_FOUND')
        project = c.execute(self._family_projects().where(projects.c.id == project_id)).mappings().first()
        if not project:
            raise ContextError('WORKBENCH_PROJECT_NOT_FOUND')
        child = project['child_id']
        conversations = c.execute(select(chats.c.id, chats.c.title).where(
            chats.c.family_id == self.family, chats.c.child_id == child, chats.c.project_id == project_id
        ).order_by(chats.c.created_at, chats.c.id)).mappings().all()
        identifiers = [row['id'] for row in conversations]
        turns = self._turn_history(c, child, identifiers, self._output_index(c, identifiers))
        return {'project': dict(project), 'chats': [dict(row) for row in conversations], 'turns': turns}

    def _delete_project(self, project_id):
        if not isinstance(project_id, str):
            raise ContextError('WORKBENCH_PROJECT_NOT_FOUND')
        affected = set()
        with self.repo.plan_transaction() as c:
            self.repo._family(c, self.family)
            project = c.execute(self._family_projects().where(projects.c.id == project_id)).mappings().first()
            if not project:
                raise ContextError('WORKBENCH_PROJECT_NOT_FOUND')
            child = project['child_id']
            identifiers = list(c.scalars(select(chats.c.id).where(chats.c.family_id == self.family,
                chats.c.child_id == child, chats.c.project_id == project_id)))
            for turn_id in c.scalars(select(turns.c.id).where(*self._scope(child), turns.c.chat_id.in_(identifiers))):
                if actions := self.actions.get(turn_id):
                    actions.stop.set()
            from .workbench_evidence import KIND
            references = c.execute(select(sources.c.id, sources.c.revision).where(
                sources.c.family_id == self.family, sources.c.subject_id == child, sources.c.kind == KIND,
                sources.c.deleted.is_(False), sources.c.data['project_id'].as_string() == project_id)).all()
            for source_id, revision in references:
                affected.update(self.repo.erase_source(self.family, source_id, revision))
            c.execute(delete(outputs).where(outputs.c.family_id == self.family, outputs.c.chat_id.in_(identifiers)))
            scope = (*self._scope(child), turns.c.chat_id.in_(identifiers))
            c.execute(delete(turns).where(*scope, turns.c.dispatched.is_(False)))
            # Keep only the charge receipt. Deleting a project cannot refill the turn allowance.
            c.execute(update(turns).where(*scope, turns.c.dispatched.is_(True)).values(
                chat_id=stable('workbench-erased',self.family,child), inputs=[], answers=[], status='ERASED'))
            c.execute(delete(chats).where(chats.c.family_id == self.family, chats.c.id.in_(identifiers)))
            c.execute(delete(gallery).where(gallery.c.family_id == self.family, gallery.c.project_id == project_id))
            for table in (workbench_checkins, workbench_reminders):
                c.execute(delete(table).where(table.c.family_id == self.family, table.c.child_id == child,
                                              table.c.project_id == project_id))
            c.execute(delete(projects).where(projects.c.family_id == self.family, projects.c.id == project_id))
            self._ensure_first_chat(c, child)
            self.repo._bump(c, self.family)
            self.repo.schedule_file_erasure(c)
        if affected:
            self.service.invalidate_preparation(affected)
            self.service.rehearsal.invalidate_review()
            self.service.rehearsal.forget_sources(affected)
        return {'deleted': True}

    def _project_chats(self, c, child, chat):
        if not chat['project_id']:
            return [chat['id']]
        return list(c.scalars(select(chats.c.id).where(chats.c.family_id == self.family, chats.c.child_id == child,
                                                     chats.c.project_id == chat['project_id'])))

    @staticmethod
    def _preview_metadata(by_turn, turn_id):
        output = by_turn.get(turn_id)
        if not output:
            return {}
        data = {'first_reply_at': output['first_reply_at']}
        preview = by_turn.get(output['preview_id'])
        if preview:
            data['preview'] = {key: preview[key] for key in (
                'title', 'prepared_at', 'ready_at', 'failed_at', 'interacted_at')}
            data['preview']['id'] = preview['turn_id']
        return data

    def _artifact(self, c, child, preview_id, history_project=None):
        rows = outputs.join(chats, chats.c.id == outputs.c.chat_id)
        if child is not None:
            scope = (chats.c.child_id == child,)
        elif history_project is None:
            rows = rows.join(gallery, gallery.c.project_id == chats.c.project_id)
            scope = (gallery.c.family_id == self.family, gallery.c.child_id == chats.c.child_id,
                     gallery.c.preview_id == outputs.c.turn_id)
        else:
            allowed = self._family_projects().where(projects.c.id == history_project,
                                                     projects.c.child_id == chats.c.child_id).exists()
            scope = (chats.c.project_id == history_project, allowed)
        return c.execute(select(outputs).select_from(rows).where(outputs.c.family_id == self.family,
            chats.c.family_id == self.family, *scope, outputs.c.turn_id == preview_id,
            outputs.c.html.is_not(None))).mappings().first()

    def _gallery(self, c, child=None):
        query = select(gallery.c.project_id, gallery.c.preview_id, gallery.c.title, gallery.c.note,
                       gallery.c.updated_at).where(gallery.c.family_id == self.family)
        if child is not None:
            query = query.where(gallery.c.child_id == child)
        return [dict(row) for row in c.execute(query.order_by(gallery.c.updated_at.desc())).mappings()]

    def _update_gallery(self, c, child, chat, route, payload):
        project_id = chat['project_id']
        if not project_id:
            raise ContextError('WORKBENCH_PROJECT_NOT_FOUND')
        scope = (gallery.c.project_id == project_id, gallery.c.family_id == self.family, gallery.c.child_id == child)
        current = c.execute(select(gallery).where(*scope)).mappings().first()
        if route == 'gallery/remove':
            if current and current['preview_id'] == payload.get('expected_preview_id'):
                c.execute(delete(gallery).where(*scope))
            return
        preview_id = payload.get('preview_id')
        if not isinstance(preview_id, str):
            raise ContextError('WORKBENCH_PREVIEW_NOT_FOUND')
        artifact = self._artifact(c, child, preview_id)
        if (not artifact or artifact['chat_id'] not in self._project_chats(c, child, chat)
                or not artifact['ready_at'] or artifact['failed_at']):
            raise ContextError('WORKBENCH_PREVIEW_NOT_READY')
        title = payload.get('title', current['title'] if current else artifact['title'])
        note = payload.get('note', current['note'] if current else '')
        if not isinstance(title, str) or not isinstance(note, str) or len(title) > 120 or len(note) > 500:
            raise ContextError('INVALID_WORKBENCH_GALLERY_TEXT')
        data = dict(preview_id=preview_id, title=title.strip() or artifact['title'], note=note.strip())
        if current and all(data[key] == current[key] for key in data):
            return
        if payload.get('expected_preview_id') != (current['preview_id'] if current else None):
            raise ContextError('WORKBENCH_GALLERY_CHANGED')
        data['updated_at'] = now()
        if current:
            c.execute(update(gallery).where(*scope).values(**data))
        else:
            c.execute(gallery.insert().values(project_id=project_id, family_id=self.family, child_id=child, **data))

    def preview_document(self, ticket, *, required_grant_hash=None):
        with self.lock:
            grant, preview_id, history_project, guard = self.preview_tickets.get(ticket, (None, None, None, None))
            if required_grant_hash is not None and (
                    not grant or not compare_digest(required_grant_hash, sha256(grant.encode('ascii')).hexdigest())):
                raise PermissionError('WORKBENCH_ACCESS_REQUIRED')
            permission = self.grants.get(grant)
            if not guard and (not permission or permission[1] <= monotonic()):
                raise PermissionError('WORKBENCH_ACCESS_REQUIRED')
            with self.repo.transaction() as c:
                self.repo._family(c, self.family)
                child = permission[0] if permission else None
                if child is not None:
                    self.repo._person(c, self.family, child, 'CHILD')
                if guard:
                    data = self._evidence(c, guard)['data']
                    if (data['preview_id'], data['project_id']) != (preview_id, history_project):
                        raise PermissionError('WORKBENCH_ACCESS_REQUIRED')
                artifact = self._artifact(c, child, preview_id, history_project)
                if not artifact:
                    raise PermissionError('WORKBENCH_ACCESS_REQUIRED')
                return artifact['html']

    def _open_preview(self, c, grant, child, preview_id, history_project=None, guard=None):
        if not isinstance(preview_id, str) or not self._artifact(c, child, preview_id, history_project):
            raise ContextError('WORKBENCH_PREVIEW_NOT_FOUND')
        self.preview_tickets = {key: scope for key, scope in self.preview_tickets.items()
                                if scope[0] in self.grants or scope[3]}
        scope = grant, preview_id, history_project, guard
        ticket = next((key for key, allowed in self.preview_tickets.items() if allowed == scope), None)
        if ticket is None:
            ticket = token_urlsafe(32)
            self.preview_tickets[ticket] = scope
            if len(self.preview_tickets) > 256:
                del self.preview_tickets[next(iter(self.preview_tickets))]
        return {'ticket': ticket, 'url': '/workbench-preview?ticket='+ticket}

    def _record_preview(self, c, grant, child, payload):
        ticket, event = payload.get('ticket'), payload.get('event')
        if not isinstance(ticket, str) or event not in ('ready', 'failed', 'interaction'):
            raise ContextError('INVALID_WORKBENCH_PREVIEW_EVENT')
        owner, preview_id, _, _ = self.preview_tickets.get(ticket, (None, None, None, None))
        artifact = self._artifact(c, child, preview_id) if owner == grant else None
        if not artifact:
            raise ContextError('WORKBENCH_PREVIEW_NOT_FOUND')
        values = {}
        if event == 'ready':
            values = {'ready_at': artifact['ready_at'] or now(), 'failed_at': None}
        elif event == 'failed':
            values = {'failed_at': now()}
        elif not artifact['failed_at'] and not artifact['interacted_at']:
            values = {'interacted_at': now()}
        if values:
            c.execute(update(outputs).where(outputs.c.turn_id == preview_id).values(**values))
        return {}

    @staticmethod
    def _message(payload):
        try:
            value = payload['text']
            request_id = str(UUID(payload['request_id']))
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ContextError('INVALID_WORKBENCH_MESSAGE') from None
        if not isinstance(value, str) or not value.strip() or len(value) > 12000:
            raise ContextError('INVALID_WORKBENCH_MESSAGE')
        return {'id': request_id, 'text': value}

    def request(self, grant, route, payload):
        with self.lock:
            permission = self.grants.get(grant)
            if not permission or monotonic() >= permission[1]:
                raise PermissionError('WORKBENCH_ACCESS_REQUIRED')
            child = permission[0]
            if route == 'leave':
                self.grants.pop(grant)
                return {}
            if route == 'history/delete':
                if child is not None:
                    raise PermissionError('WORKBENCH_ACCESS_REQUIRED')
                return self._delete_project(payload.get('project_id'))
            with self.repo.transaction(write=route not in ('view', 'gallery/view', 'history/view')) as c:
                self.repo._family(c, self.family)
                if child is None:
                    if route == 'gallery/view':
                        return {'gallery': self._gallery(c), 'projects': [dict(row) for row in c.execute(
                            self._family_projects().order_by(projects.c.created_at.desc())).mappings()],
                            'language': c.scalar(select(
                            family_preferences.c.language).where(family_preferences.c.family_id == self.family)) or 'en'}
                    if route == 'preview/open':
                        return self._open_preview(c, grant, child, payload.get('preview_id'))
                    if route == 'history/view':
                        return self._history(c, payload.get('project_id'))
                    if route == 'history/preview':
                        project = payload.get('project_id')
                        if not isinstance(project, str):
                            raise ContextError('WORKBENCH_PROJECT_NOT_FOUND')
                        return self._open_preview(c, grant, child, payload.get('preview_id'), project)
                    raise PermissionError('WORKBENCH_ACCESS_REQUIRED')
                person = self.repo._person(c, self.family, child, 'CHILD')
                if route.startswith('reminders/'):
                    from .workbench_reminders import operate
                    return operate(self, c, child, person, route.removeprefix('reminders/'), payload, self.reminder_clock())
                if route == 'chat/new':
                    return self._view(c, child, person, self._new_chat(c, child, payload.get('project_id')))
                chat_id = payload.get('chat_id')
                if route == 'view' and chat_id is None:
                    chat_id = c.scalar(select(turns.c.chat_id).join(chats, chats.c.id == turns.c.chat_id)
                        .where(*self._scope(child), chats.c.family_id == self.family, chats.c.child_id == child)
                        .order_by(turns.c.created_at.desc(), turns.c.id.desc()).limit(1))
                chat = self._chat(c, child, chat_id)
                if route == 'view':
                    return self._view(c, child, person, chat)
                if route in ('gallery/pin', 'gallery/remove'):
                    self._update_gallery(c, child, chat, route, payload)
                    return self._view(c, child, person, chat)
                if route == 'preview/open':
                    return self._open_preview(c, grant, child, payload.get('preview_id'))
                if route == 'preview/event':
                    return self._record_preview(c, grant, child, payload)
                if route == 'send':
                    message = self._message(payload)
                    base_id = payload.get('base_preview_id')
                    if base_id is not None:
                        if not isinstance(base_id, str):
                            raise ContextError('WORKBENCH_PREVIEW_NOT_FOUND')
                        message['base_preview_id'] = base_id
                    previous = c.execute(select(turns).where(turns.c.id == message['id'])).mappings().first()
                    if previous:
                        if not previous['inputs'] or (previous['family_id'], previous['child_id'], previous['chat_id'], previous['inputs'][0]) != (
                                self.family, child, chat['id'], message):
                            raise ContextError('WORKBENCH_REQUEST_CONFLICT')
                        return self._view(c, child, person, chat)
                    view = self._view(c, child, person, chat)
                    if 'starting_idea_version' in payload and (type(payload['starting_idea_version']) is not int
                            or view['starting_idea_version'] != payload['starting_idea_version']):
                        raise ContextError('WORKBENCH_STARTING_IDEA_CHANGED')
                    if self.account_budget is not None and not view['remaining']:
                        raise ContextError('WORKBENCH_DAILY_LIMIT')
                    if not self.runner or not view['remaining']:
                        raise ContextError('WORKBENCH_NOT_READY')
                    if view['project_busy'] or any(row['status'] in ACTIVE for row in view['turns']):
                        raise ContextError('WORKBENCH_TURN_IN_PROGRESS')
                    base = None
                    if base_id is not None:
                        base = self._artifact(c, child, base_id)
                        if (not base or not base['ready_at'] or base['failed_at']
                                or base['chat_id'] not in self._project_chats(c, child, chat)):
                            raise ContextError('WORKBENCH_PREVIEW_NOT_READY')
                    if self.account_budget is not None:
                        try:
                            self.account_budget.workbench_remaining(
                                self.family, *self.daily_limits, admit=message['id'])
                        except PlanningLimit as exc:
                            raise ContextError('WORKBENCH_DAILY_LIMIT') from exc
                    c.execute(turns.insert().values(id=message['id'], family_id=self.family, child_id=child,
                              chat_id=view['chat_id'], created_at=now(), inputs=[message], answers=[],
                              status='QUEUED', dispatched=False))
                    workbench_onboarding.consume(c, self.repo, self.family, child)
                    actions = self.actions[message['id']] = Actions(turn_id=message['id'],
                        previous_preview=base['html'] if base else None,
                        previous_title=base['title'] if base else None, base_preview_id=base_id)
                    if not chat['title']:
                        c.execute(update(chats).where(chats.c.id == chat['id'])
                                  .values(title=self._chat_title(message['text'])))
                elif route in ('steer', 'stop'):
                    turn_id = payload.get('turn_id')
                    if not isinstance(turn_id, str):
                        raise ContextError('WORKBENCH_TURN_NOT_FOUND')
                    turn = c.execute(select(turns).where(*self._scope(child), turns.c.chat_id == chat['id'],
                        turns.c.id == turn_id)).mappings().first()
                    if not turn:
                        raise ContextError('WORKBENCH_TURN_NOT_FOUND')
                    return self._control(c, child, person, chat, turn, route, payload)
                else:
                    raise ContextError('UNKNOWN_WORKBENCH_REQUEST')
            self.executor.submit(self._run, message, child, view['chat_id'], actions)
            with self.repo.transaction() as c:
                return self._view(c, child, person, self._chat(c, child, chat['id']))

    def _control(self, c, child, person, chat, turn, route, payload):
        actions = self.actions.get(turn['id'])
        if route == 'stop':
            if actions and turn['status'] in ('QUEUED', 'RUNNING'):
                actions.stop.set()
                c.execute(update(turns).where(turns.c.id == turn['id']).values(status='STOPPING'))
        else:
            message = self._message(payload)
            previous = next((item for item in turn['inputs'] if item['id'] == message['id']), None)
            if previous and previous != message:
                raise ContextError('WORKBENCH_REQUEST_CONFLICT')
            if not previous:
                if not actions or turn['status'] != 'RUNNING' or len(turn['inputs']) >= 6:
                    raise ContextError('WORKBENCH_TURN_NOT_STEERABLE')
                c.execute(update(turns).where(turns.c.id == turn['id']).values(inputs=turn['inputs'] + [message]))
                actions.followups.put(message['text'])
        return self._view(c, child, person, chat)

    def _take_runner(self, chat, actions):
        with self.lock:
            # The executor limits active jobs to the number of connections.
            for index, runner in enumerate(self.available):
                can_resume = getattr(runner, 'can_resume', None)
                if can_resume and can_resume(chat, actions):
                    return self.available.pop(index)
            return self.available.pop(0)

    def _erased_inputs(self, c, child, chat):
        # Only the last six turns are replayed cold. A warm thread can contain older turns.
        inputs = c.scalars(select(turns.c.inputs).where(
            *self._scope(child), turns.c.chat_id == chat, turns.c.status == 'COMPLETE'))
        return tuple(sorted(message['id'] for group in inputs for message in group if not message.get('text')))

    def _preview_current(self, c, child, actions):
        artifact = self._artifact(c, child, actions.base_preview_id)
        return (artifact is not None and artifact['ready_at'] and not artifact['failed_at']
                and artifact['html'] == actions.previous_preview)

    def _run(self, message, child, chat, actions):
        request_id = message['id']
        dispatched = False
        runner = None

        def mark_dispatched():
            nonlocal dispatched
            with self.repo.transaction(write=True) as c:
                self.repo._family(c, self.family)
                if (actions.cancelled or self._erased_inputs(c, child, chat) != actions.erased_inputs
                        or actions.base_preview_id and not self._preview_current(c, child, actions)):
                    actions.stop.set()
                    raise ContextError('WORKBENCH_TURN_CANCELLED')
                changed = c.execute(update(turns).where(turns.c.id == request_id, turns.c.status == 'RUNNING')
                                    .values(dispatched=True)).rowcount
                if not changed:
                    raise ContextError('WORKBENCH_TURN_CANCELLED')
                dispatched = True
        try:
            with self.repo.transaction(write=True) as c:
                self.repo._family(c, self.family)
                current_chat = self._chat(c, child, chat)
                history = c.execute(select(turns.c.id, turns.c.inputs, turns.c.answers).where(*self._scope(child),
                    turns.c.chat_id == chat,
                    turns.c.status == 'COMPLETE').order_by(turns.c.created_at.desc(), turns.c.id.desc()).limit(6)).all()
                actions.previous_turn_id = history[0].id if history else None
                actions.erased_inputs = self._erased_inputs(c, child, chat)
                if actions.previous_preview is None:
                    base = c.execute(select(outputs.c.turn_id, outputs.c.html, outputs.c.title).where(
                        outputs.c.family_id == self.family,
                        outputs.c.chat_id.in_(self._project_chats(c, child, current_chat)),
                        outputs.c.html.is_not(None), outputs.c.ready_at.is_not(None), outputs.c.failed_at.is_(None)).order_by(
                        outputs.c.prepared_at.desc(), outputs.c.turn_id.desc()).limit(1)).first()
                    if base:
                        actions.base_preview_id, actions.previous_preview, actions.previous_title = base
                if actions.base_preview_id:
                    last_status = c.scalar(select(turns.c.status).where(*self._scope(child), turns.c.chat_id == chat,
                        turns.c.dispatched.is_(True)).order_by(turns.c.created_at.desc(), turns.c.id.desc()).limit(1))
                    # A rejected edit leaves the earlier edition playable. An explicit next
                    # request can use the full-document path without a hidden model retry.
                    actions.full_preview_only = last_status == 'PREVIEW_FAILED'
                c.execute(update(turns).where(turns.c.id == request_id, turns.c.status == 'QUEUED')
                          .values(status='RUNNING'))
            # A cold native thread gets only a short excerpt of this child's earlier conversation.
            context = [{'child': [m['text'][:1400] for m in row.inputs if m.get('text')][:2],
                        'codex': [a[:1400] for a in row.answers[:2]] if all(m.get('text') for m in row.inputs) else []}
                       for row in reversed(history)]
            if actions.cancelled:
                result = ('STOPPED', [], None)
            else:
                runner = self._take_runner(chat, actions)
                result = runner.run(chat, message['text'], context, actions, mark_dispatched)
        except CodexUnavailable:
            result = ('UNKNOWN' if dispatched else 'UNAVAILABLE', [], actions.usage if dispatched else None)
            if runner is not None:
                runner.close()
        except Exception:
            result = ('UNKNOWN' if dispatched else 'STOPPED' if actions.cancelled else 'FAILED',
                      [], actions.usage if dispatched else None)
            if runner is not None:
                runner.close()
        finally:
            with self.lock:
                try:
                    with self.repo.transaction(write=True) as c:
                        status, answers, usage = result
                        if status == 'COMPLETE' and (actions.cancelled or
                                self._erased_inputs(c, child, chat) != actions.erased_inputs):
                            status, answers = 'STOPPED', []
                        if (status == 'COMPLETE' and actions.used_preview_edit
                                and not self._preview_current(c, child, actions)):
                            status, answers = 'PREVIEW_FAILED', []
                        changed = c.execute(update(turns).where(turns.c.id == request_id, turns.c.status.in_(ACTIVE))
                                            .values(status=status, answers=answers, usage=usage)).rowcount
                        if changed:
                            self._save_output(c, request_id, child, chat, status, actions)
                        elif dispatched and usage is not None:
                            # Project deletion retains a charge receipt, never a late reply or artwork.
                            c.execute(update(turns).where(*self._scope(child), turns.c.id == request_id,
                                turns.c.status == 'ERASED').values(usage=usage))
                finally:
                    self.actions.pop(request_id, None)
                    if runner is not None:
                        self.available.append(runner)

    def _save_output(self, c, request_id, child, chat, status, actions):
        prepared = actions.preview if status == 'COMPLETE' and not actions.cancelled else None
        data = dict(turn_id=request_id, family_id=self.family, chat_id=chat, first_reply_at=actions.first_reply_at)
        if prepared:
            current_chat = self._chat(c, child, chat)
            if not current_chat['project_id']:
                project_id = stable('workbench-project', chat)
                c.execute(projects.insert().values(id=project_id, family_id=self.family, child_id=child,
                          title=prepared['title'], created_at=now()))
                c.execute(update(chats).where(chats.c.id == chat).values(project_id=project_id))
            digest = sha256(prepared['html'].encode('utf-8')).hexdigest()
            existing = c.scalar(select(outputs.c.turn_id).where(outputs.c.family_id == self.family,
                outputs.c.chat_id.in_(self._project_chats(c, child, current_chat)),
                outputs.c.digest == digest, outputs.c.html.is_not(None)))
            if existing:
                data['preview_id'] = existing
            else:
                data.update(prepared, preview_id=request_id, digest=digest, prepared_at=now())
        if prepared or actions.first_reply_at:
            c.execute(outputs.insert().values(**data))
        base = actions.base_preview_id or data.get('preview_id')
        if status == 'COMPLETE' and base:
            from .workbench_evidence import register
            current_chat = self._chat(c, child, chat)
            turn = c.execute(select(turns.c.inputs, turns.c.created_at).where(turns.c.id == request_id)).one()
            register(c, self.family, child, chat, request_id, current_chat['project_id'], base, turn.inputs, turn.created_at)
