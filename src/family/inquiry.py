"""Evidence-linked continuation and deliberately small live memory packets."""
from hashlib import sha256
from datetime import date
import json
import re
from threading import Lock
from uuid import uuid4

from sqlalchemy import delete, select, func, literal, union_all

from .models import (claims, family_preferences, jobs, links, sessions, sources, inquiry_projects, project_artifacts, project_notes,
                     project_offers, project_sessions, project_steps)
from .repository import ContextError, now, ref, stable
from . import project_artifacts as artifacts
from .project_challenges import completion_evidence, describe_offer, next_offer
from ..ede.contracts import reliable_turn
from ..ede.context import historical_terms as context_terms
from ..ede.reasoner import ProviderError
from .evidence import reliable_source
from .compiler import INQUIRY_KINDS
from .context_evidence import observed_at, specific_terms
from .vault_context import OBSERVATION_KINDS, parent_document, vault_excerpt, vault_records

PROGRESS_KINDS = ('ATTEMPT', 'REVISION', 'RESULT')
PROJECT_FOCI = ('CURIOSITY', 'CREATIVITY', 'CRITICAL_THINKING', 'PERSISTENCE')


def valid_sources(connection, family, refs, *, child_id=None):
    if not refs:
        return []
    found = {row['id']:dict(row) for row in connection.execute(select(sources).where(
        sources.c.family_id == family, sources.c.id.in_([item['source_id'] for item in refs]),
        sources.c.deleted.is_(False))).mappings()}
    if any(item['source_id'] not in found or found[item['source_id']]['revision'] != item['revision'] for item in refs):
        return []
    from .workbench_evidence import KIND, resolve
    resolved = []
    for item in refs:
        row = found[item['source_id']]
        if row['kind'] == KIND:
            if child_id is not None and row['subject_id'] != child_id:
                return []
            row = resolve(connection, row)
            if row is None:
                return []
        resolved.append(row)
    return resolved


def valid_plan_sources(connection, family, child, refs, workbench_ref=None):
    rows = valid_sources(connection, family, refs, child_id=child)
    if len(rows) != len(refs):
        return False
    from .models import entities
    from .workbench_evidence import KIND, reference
    others = {row['subject_id'] for row in rows if row['subject_id'] not in (None, child)}
    if others and connection.scalar(select(entities.c.id).where(entities.c.family_id == family,
            entities.c.kind == 'CHILD', entities.c.id.in_(others)).limit(1)):
        return False
    project_refs = [reference(row) for row in rows if row['kind'] == KIND]
    return project_refs == ([workbench_ref] if workbench_ref else [])


def superseded_claims(connection, family):
    replacement = claims.alias('current_replacement')
    return set(connection.execute(select(links.c.to_id).join(replacement,replacement.c.id==links.c.from_id)
        .where(links.c.family_id==family,links.c.active.is_(True),links.c.relation=='SUPERSEDES',
               replacement.c.family_id==family,replacement.c.active.is_(True),
               replacement.c.valid_from<=now())).scalars())


def candidates(connection, family, child, candidate_id=None):
    if not child:
        return []
    project_scopes = select(literal('session:')+project_sessions.c.session_id).where(project_sessions.c.family_id==family)
    origin_scopes = select(literal('session:')+inquiry_projects.c.origin_session_id).where(
        inquiry_projects.c.family_id==family,inquiry_projects.c.child_id==child)
    query = select(claims, jobs.c.scope).join(jobs, claims.c.origin_job == jobs.c.id).where(
        claims.c.family_id == family, jobs.c.family_id == family, claims.c.subject_id == child,
        claims.c.kind.in_(INQUIRY_KINDS), claims.c.active.is_(True), claims.c.basis == 'INFERRED',
        jobs.c.scope.startswith('session:'),jobs.c.scope.not_in(project_scopes.union(origin_scopes)))
    if candidate_id:
        query = query.where(claims.c.id == candidate_id)
    options = []
    for row in connection.execute(query.order_by(claims.c.recorded_at.desc()).limit(32)).mappings():
        origin = row['scope'][len('session:'):]
        session = connection.execute(select(sessions.c.created_at).where(sessions.c.family_id == family,
            sessions.c.id == origin, sessions.c.child_id == child, sessions.c.status == 'ENDED')).scalar_one_or_none()
        if not session:
            continue
        evidence = valid_sources(connection, family, row['source_refs'])
        turns = [s for s in evidence if s['session_id'] == origin and s['subject_id'] == child and
                 s['kind'] == 'TRANSCRIPT' and s['data'].get('speaker') == 'CHILD' and reliable_source(s)]
        if not turns:
            continue
        turn_ids = {s['id'] for s in turns}
        options.append(dict(id=row['id'], prompt=row['text'], origin_session_id=origin,
                            child_led=row['kind']=='CHILD_LED_INQUIRY',
                            occurred_at=session, evidence=[dict(ref(s), text=s['text']) for s in
                            [*turns,*(row for row in evidence if row['id'] not in turn_ids)]]))
    if len(options)<2:
        return options
    interests = {kind:[] for kind in ('INTEREST_TOPIC','INTEREST_ACTIVITY')}
    superseded = superseded_claims(connection,family)
    for row in connection.execute(select(claims).where(claims.c.family_id==family,claims.c.subject_id==child,
            claims.c.active.is_(True),claims.c.kind.in_(tuple(interests)),
            (claims.c.valid_to.is_(None) | (claims.c.valid_to>now())))
            .order_by(claims.c.recorded_at.desc()).limit(24)).mappings():
        if row['id'] not in superseded and valid_sources(connection,family,row['source_refs']):
            interests[row['kind']].append(context_terms(row['text']))

    def priority(item):
        words = context_terms(item['prompt']+' '+item['evidence'][0]['text'])
        fit = sum(any(len(words & terms)>=2 for terms in axis) for axis in interests.values())
        return fit,item['occurred_at']

    return sorted(options,key=priority,reverse=True)


def latest_activation(connection, family, child):
    owns = (inquiry_projects.c.family_id == family, inquiry_projects.c.child_id == child)
    history = union_all(select(inquiry_projects.c.id.label('project_id'),
                               inquiry_projects.c.created_at.label('since')).where(*owns),
        select(project_notes.c.project_id, project_notes.c.recorded_at).join(inquiry_projects,
            inquiry_projects.c.id == project_notes.c.project_id).where(*owns,
                project_notes.c.family_id == family, project_notes.c.kind == 'RESUME')).subquery()
    return connection.scalar(select(history.c.project_id)
        .order_by(history.c.since.desc(), history.c.project_id.desc()).limit(1))


def latest_project(connection, family, child):
    latest = latest_activation(connection, family, child)
    return read_project(connection, family, latest, slot=latest) if latest else None


def active_project(connection, family, child):
    project = latest_project(connection, family, child)
    return project if project and project['status'] == 'ACTIVE' else None


def read_project(connection, family, project_id, *, slot=None):
    if not isinstance(project_id, str) or not re.fullmatch(r'[a-f0-9]{32}', project_id):
        raise ContextError('PROJECT_NOT_FOUND')
    row = connection.execute(select(inquiry_projects).where(inquiry_projects.c.family_id == family,
        inquiry_projects.c.id == project_id)).mappings().first()
    if row is None:
        raise ContextError('PROJECT_NOT_FOUND')
    project = dict(row)
    project['session_ids'] = list(connection.execute(select(project_sessions.c.session_id).join(sessions,
        sessions.c.id == project_sessions.c.session_id).where(project_sessions.c.family_id == family,
        project_sessions.c.project_id == project_id).order_by(sessions.c.created_at)).scalars())
    origins = valid_sources(connection, family, project['origin_refs'])
    project['origin_evidence'] = [dict(ref(source), text=source['text']) for source in origins
                                  if source['kind'] == 'TRANSCRIPT' and source['subject_id'] == project['child_id']
                                  and reliable_source(source)]
    project['origin_documents'] = [ref(source) for source in origins
                                   if source['subject_id'] == project['child_id'] and parent_document(source)]
    notes = [dict(note) for note in connection.execute(select(project_notes).where(
        project_notes.c.family_id == family, project_notes.c.project_id == project_id)
        .order_by(project_notes.c.recorded_at, project_notes.c.id)).mappings()]
    updates = {note['id']: note for note in notes if note['kind'] == 'UPDATE'}
    milestones = [note for note in notes if note['kind'] == 'MILESTONE']
    finish_changes = [note for note in notes if note['kind'] == 'FINISH_SCOPE']
    lifecycle = [note for note in notes if note['kind'] in ('PAUSE', 'RESUME')]
    if finish_changes:
        project['original_finish_when'] = project['finish_when']
        project['finish_changes'] = [dict(id=note['id'], text=note['text'], recorded_at=note['recorded_at'])
                                     for note in finish_changes]
        project['finish_when'] = finish_changes[-1]['text']
    feedback = {}
    saved_observations = {}
    directions = {}
    for note in notes:
        if note['kind'] in ('FEEDBACK', 'BLOCKER'):
            feedback.setdefault(note['reviewed_step_id'], []).append(note)
        elif note['kind'] == 'OBSERVATION':
            # Keep older version notes readable after retiring the input and coaching path.
            saved_observations.setdefault(note['reviewed_step_id'], []).append(note)
        elif note['kind'] == 'DIRECTION':
            directions[note['reviewed_step_id']] = note
    project['steps'] = []
    met_milestones = set()
    for step in connection.execute(select(project_steps).where(project_steps.c.family_id == family,
            project_steps.c.project_id == project_id).order_by(project_steps.c.ordinal)).mappings():
        note = updates.get(step['id'])
        if note is not None:
            project['steps'].append(dict(step, evidence=dict(text=note['text'], basis='PARENT_RECORD',
                occurred_at=note['recorded_at']), milestone_id=note['milestone_id'],
                feedback=feedback.get(step['id'], [])))
            if note['milestone_met']:
                project['steps'][-1]['milestone_met'] = True
                met_milestones.add(note['milestone_id'])
            continue
        evidence = valid_sources(connection, family, [step['source_ref']]) if step['source_ref'] else []
        if evidence:
            project['steps'].append(dict(step, evidence=dict(ref(evidence[0]), text=evidence[0]['text'],
                session_id=evidence[0]['session_id'], occurred_at=evidence[0]['occurred_at'],
                basis='TRANSCRIPT'), feedback=feedback.get(step['id'], [])))
    project['milestones'] = [dict(note, met=note['id'] in met_milestones) for note in milestones]
    last = project['steps'][-1] if project['steps'] else None
    slot = slot or latest_activation(connection, family, project['child_id'])
    paused = project_id != slot or bool(lifecycle and lifecycle[-1]['kind'] == 'PAUSE')
    project['status'] = 'COMPLETED' if last and last['kind'] == 'RESULT' else 'PAUSED' if paused else 'ACTIVE'
    attachments = artifacts.attach_metadata(connection, family, project_id)
    offer = connection.execute(select(project_offers.c.template).where(project_offers.c.family_id == family,
        project_offers.c.id == project['candidate_id'])).scalar_one_or_none()
    if offer:
        project['challenge'] = offer
        language = connection.scalar(select(family_preferences.c.language).where(family_preferences.c.family_id == family)) or 'en'
        project['challenge_brief'] = describe_offer(dict(id=project['candidate_id'], child_id=project['child_id'],
            template=offer), language)
    for step in project['steps']:
        if observations := saved_observations.get(step['id']):
            step['observations'] = observations
        if step['id'] in attachments:
            step['artifact'] = attachments[step['id']]
        direction = directions.get(step['id'])
        if direction:
            step['chosen_direction'] = direction['text']
    project['next_step'] = (last.get('chosen_direction') or last['next_step']) if last else None
    if last:
        blocker = next((note for note in reversed(last['feedback']) if note['kind'] == 'BLOCKER'), None)
        if blocker:
            project['blocker'] = blocker
    return project


def bounded_text(value, limit):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise ContextError('INVALID_PROJECT_TEXT')
    return value.strip()


def request_id(payload):
    return bounded_text(payload.get('request_id'), 80)


def project_markdown_lines(project, source_link, escape=lambda text: text):
    """Render the same family-authored history in a Vault and in a download."""
    lines = [f'# {escape(project["goal"])}', f'\n**Done when** {escape(project["finish_when"])}',
             f'\n**Status** {project["status"].title()}']
    if project['origin_evidence'] or project['origin_documents']:
        lines.append('\n## Where it started')
        for origin in project['origin_evidence']:
            lines.append(f'- {escape(origin["text"])} · {source_link(origin)}')
        for origin in project['origin_documents']:
            lines.append(f'- {source_link(origin)}')
    if project['milestones']:
        lines.append('\n## Milestones')
        for item in project['milestones']:
            due = f' ({item["due_date"]})' if item['due_date'] else ''
            lines.append(f'- [{"x" if item["met"] else " "}] {escape(item["text"])}{due}')
    lines.append('\n## Attempts and results')
    for step in project['steps']:
        evidence = step['evidence']
        provenance = (source_link(evidence) if evidence['basis'] == 'TRANSCRIPT' else
                      'Parent record · ' + evidence['occurred_at'][:10])
        lines.append(f'- **Version {step["ordinal"]} · {step["kind"].title()}** {escape(evidence["text"])} · {provenance}')
        for note in step.get('observations', ()):
            lines.append(f'  - **Recorded by a parent · {note["recorded_at"][:10]}** {escape(note["text"])}')
        for advice in step['feedback']:
            lines.append(f'  - **Parent feedback · {advice["recorded_at"][:10]}** {escape(advice["text"])}')
        if step.get('chosen_direction'):
            lines.append(f'  - **Child’s next choice** {escape(step["chosen_direction"])}')
    if project['next_step']:
        lines.extend(['\n## Next step', escape(project['next_step'])])
    if project.get('finish_changes'):
        lines.extend(['\n## Changes to the finish condition', escape(project['original_finish_when'])])
        lines.extend(f'- {item["recorded_at"][:10]} · {escape(item["text"])}' for item in project['finish_changes'])
    return lines


class InquiryProjects:
    def __init__(self, repo, family, provider=None, *, share_artifact_text=False):
        self.repo, self.family = repo, family
        self.provider = provider
        self.share_artifact_text = share_artifact_text
        self._directions = {}
        self._direction_lock = Lock()

    def _conversation(self, c, session_id):
        row = c.execute(select(sessions.c.child_id, project_sessions.c.project_id)
            .outerjoin(project_sessions, (project_sessions.c.session_id == sessions.c.id) &
                       (project_sessions.c.family_id == self.family)).where(
            sessions.c.family_id == self.family, sessions.c.id == session_id, sessions.c.child_id.is_not(None),
            sessions.c.status.in_(('LIVE', 'ENDED')))).mappings().first()
        if not row:
            raise ContextError('PROJECT_CONVERSATION_UNAVAILABLE')
        return row

    @staticmethod
    def _child_turn(source, session_id, child):
        return (source['kind'] == 'TRANSCRIPT' and source['session_id'] == session_id
                and source['subject_id'] == child and source['data'].get('speaker') == 'CHILD'
                and reliable_source(source))

    def conversation_ideas(self, payload):
        session_id = bounded_text(payload.get('session_id'), 100)
        with self.repo.transaction() as c:
            self.repo._family(c, self.family)
            session = self._conversation(c, session_id)
            if session['project_id']:
                return dict(project_id=session['project_id'], turns=[])
            active = active_project(c, self.family, session['child_id'])
            if active:
                return dict(project_id=None, active_project_id=active['id'], turns=[])
            rows = c.execute(select(sources).where(sources.c.family_id == self.family,
                sources.c.session_id == session_id, sources.c.subject_id == session['child_id'],
                sources.c.kind == 'TRANSCRIPT', sources.c.deleted.is_(False))
                .order_by(sources.c.occurred_at.desc()).limit(24)).mappings()
            return dict(project_id=None, turns=[dict(ref(row), text=row['text']) for row in rows
                if self._child_turn(row, session_id, session['child_id'])][:8])

    def start_from_conversation(self, payload):
        session_id = bounded_text(payload.get('session_id'), 100)
        source_id = bounded_text(payload.get('source_id'), 100)
        revision = payload.get('revision')
        goal = bounded_text(payload.get('goal'), 500)
        finish = bounded_text(payload.get('finish_when'), 500)
        reference = dict(source_id=source_id, revision=revision)
        with self.repo.transaction(write=True) as c:
            self.repo._family(c, self.family)
            session = self._conversation(c, session_id)
            child = session['child_id']
            evidence = valid_sources(c, self.family, [reference]) if type(revision) is int else []
            if not evidence or not self._child_turn(evidence[0], session_id, child):
                raise ContextError('PROJECT_IDEA_CHANGED')
            candidate = stable(self.family, 'conversation-project', session_id, source_id, revision)
            identifier = stable(self.family, 'project', candidate)
            if session['project_id']:
                project = read_project(c, self.family, session['project_id'])
                if (project['id'], project['goal'], project.get('original_finish_when', project['finish_when'])) == (identifier, goal, finish):
                    return project
                raise ContextError('PROJECT_ALREADY_STARTED')
            self._require_project_slot(c, child)
            c.execute(inquiry_projects.insert().values(id=identifier, family_id=self.family, child_id=child,
                origin_session_id=session_id, candidate_id=candidate, origin_refs=[reference],
                goal=goal, finish_when=finish, created_at=now()))
            c.execute(project_sessions.insert().values(session_id=session_id, family_id=self.family, project_id=identifier))
            self.repo._bump(c, self.family)
            return read_project(c, self.family, identifier)

    def _direction_packet(self, c, project_id, language):
        from .project_directions import project_packet
        self.repo._family(c, self.family)
        project = read_project(c, self.family, project_id)
        if project['status'] != 'ACTIVE' or not project['steps']:
            raise ContextError('PROJECT_TRY_REQUIRED')
        changes = (artifacts.excerpts(c, self.family, project_id, project['steps'][-3:])
                   if self.share_artifact_text else {})
        context = []
        if self.share_artifact_text:
            focus = project.get('blocker', project['steps'][-1]['evidence'])['text']
            terms = specific_terms(focus)
            if terms:
                for record, _ in vault_records(c, self.family, project['child_id'], now(),
                        kinds=OBSERVATION_KINDS, terms=terms, raw_fallback=True):
                    context.append(dict(id=record['record_id'], text=record['text'], basis=record['basis'],
                                        source_refs=record['source_refs'], occurred_at=record['occurred_at']))
        return project, project_packet(project, language, changes=changes, family_context=context)

    @staticmethod
    def _direction_revision(packet):
        return sha256(json.dumps(packet, sort_keys=True, ensure_ascii=False).encode()).digest()

    def directions(self, payload):
        from .project_directions import generate
        if self.provider is None:
            raise ContextError('PROJECT_DIRECTIONS_UNAVAILABLE')
        project_id = bounded_text(payload.get('project_id'), 100)
        with self._direction_lock:
            language = self.repo.language(self.family)
            with self.repo.transaction() as c:
                _, packet = self._direction_packet(c, project_id, language)
            revision = self._direction_revision(packet)
            existing = self._directions.get(project_id)
            if existing and existing['revision'] == revision:
                return dict(options=existing['options'])
            self._directions.pop(project_id, None)
            try:
                options = [dict(row, id=uuid4().hex) for row in generate(self.provider, packet)]
            except (ProviderError, ValueError):
                raise ContextError('PROJECT_DIRECTIONS_UNAVAILABLE') from None
            language = self.repo.language(self.family)
            with self.repo.transaction() as c:
                _, current = self._direction_packet(c, project_id, language)
            if current != packet:
                raise ContextError('PROJECT_DIRECTION_CHANGED')
            if len(self._directions) >= 8:
                self._directions.pop(next(iter(self._directions)))
            self._directions[project_id] = dict(revision=revision, options=options)
            return dict(options=options)

    def choose_direction(self, payload):
        project_id = bounded_text(payload.get('project_id'), 100)
        writing_own = 'own_action' in payload
        choice_id = request_id(payload) if writing_own else bounded_text(payload.get('option_id'), 100)
        own_action = bounded_text(payload.get('own_action'), 500) if writing_own else None
        with self._direction_lock:
            language = self.repo.language(self.family)
            with self.repo.transaction(write=True) as c:
                project, packet = self._direction_packet(c, project_id, language)
                step_id = project['steps'][-1]['id']
                note_id = stable(self.family, 'written-project-direction' if writing_own else 'chosen-project-direction',
                                 project_id, choice_id)
                existing = c.execute(select(project_notes.c.reviewed_step_id, project_notes.c.text).where(
                    project_notes.c.family_id == self.family, project_notes.c.id == note_id)).first()
                if existing:
                    if existing.reviewed_step_id != step_id or (writing_own and existing.text != own_action):
                        raise ContextError('PROJECT_DIRECTION_CHANGED')
                    return project
                if writing_own:
                    if payload.get('step_id') != step_id:
                        raise ContextError('PROJECT_DIRECTION_CHANGED')
                    action = own_action
                else:
                    batch = self._directions.get(project_id)
                    choice = next((row for row in batch['options'] if row['id'] == choice_id), None) if batch else None
                    if not choice or batch['revision'] != self._direction_revision(packet):
                        raise ContextError('PROJECT_DIRECTION_CHANGED')
                    action = choice['action']
                    refs = [r for item in packet.get('family_context', []) if item['id'] in choice['evidence_ids']
                            for r in item['source_refs']]
                    if refs:
                        c.execute(links.insert().values(id=stable(self.family,'direction-context',note_id),
                            family_id=self.family,from_id=note_id,to_id=refs[0]['source_id'],
                            relation='PROJECT_DIRECTION_CONTEXT',basis='INFERRED',source_refs=refs,
                            active=True,origin_job='PROJECT_DIRECTION'))
                c.execute(project_notes.insert().values(id=note_id, family_id=self.family, project_id=project_id,
                    kind='DIRECTION', text=action, recorded_at=now(), reviewed_step_id=step_id,
                    milestone_met=False))
                self.repo._bump(c, self.family)
                return read_project(c, self.family, project_id)

    def clear_directions(self):
        self._directions = {}

    def _require_project_slot(self, c, child):
        project = latest_project(c, self.family, child)
        if project and project['status'] == 'ACTIVE':
            raise ContextError('PROJECT_ALREADY_ACTIVE')
        return project

    def invitation(self, payload):
        child = bounded_text(payload.get('child_id'), 100)
        language = self.repo.language(self.family)
        with self.repo.transaction(write=True) as c:
            self.repo._family(c, self.family)
            self.repo._person(c, self.family, child, 'CHILD')
            project = latest_project(c, self.family, child)
            if project and project['status'] == 'ACTIVE':
                return dict(offer=None, active=dict(id=project['id'], goal=project['goal'],
                                                  blocked=bool(project.get('blocker'))))
            return dict(offer=next_offer(c, self.family, child, language, now(),
                                         completion=completion_evidence(project)), active=None)

    def dismiss_offer(self, payload):
        identifier = bounded_text(payload.get('offer_id'), 100)
        with self.repo.transaction(write=True) as c:
            self.repo._family(c, self.family)
            c.execute(project_offers.update().where(project_offers.c.family_id == self.family,
                project_offers.c.id == identifier).values(closed=True))
        return dict(dismissed=True)

    def artifact(self, payload):
        with self.repo.transaction() as c:
            self.repo._family(c, self.family)
            return artifacts.read_attachment(c, self.family, bounded_text(payload.get('project_id'), 100),
                                             bounded_text(payload.get('step_id'), 100))

    def overview(self, child):
        if not child:
            return dict(suggestion=None, projects=[])
        with self.repo.transaction() as c:
            self.repo._family(c, self.family)
            self.repo._person(c, self.family, child, 'CHILD')
            slot = latest_activation(c, self.family, child)
            ids = c.execute(select(inquiry_projects.c.id).where(inquiry_projects.c.family_id == self.family,
                inquiry_projects.c.child_id == child).order_by(inquiry_projects.c.created_at.desc())).scalars().all()
            projects = []
            for identifier in ids:
                project = read_project(c, self.family, identifier, slot=slot)
                evidence = c.execute(select(sources).join(sessions,sessions.c.id==sources.c.session_id)
                    .join(project_sessions,project_sessions.c.session_id==sessions.c.id).where(
                    sources.c.family_id==self.family,sessions.c.family_id==self.family,
                    project_sessions.c.family_id==self.family,project_sessions.c.project_id==identifier,
                    sessions.c.status=='ENDED',sources.c.kind=='TRANSCRIPT',sources.c.deleted.is_(False))
                    .order_by(sources.c.occurred_at.desc()).limit(40)).mappings()
                project['recordable'] = [dict(ref(row),text=row['text']) for row in evidence if
                    row['subject_id'] is not None and reliable_source(row)]
                projects.append(project)
            suggestions = [] if any(row['status'] == 'ACTIVE' for row in projects) else candidates(c, self.family, child)
            return dict(suggestion=suggestions[0] if suggestions else None,projects=projects)

    def start(self, payload):
        child = payload.get('child_id')
        offer_id = payload.get('offer_id')
        candidate_id = offer_id or payload.get('candidate_id')
        manual = candidate_id is None
        if manual:
            candidate_id = stable(self.family, 'parent-started-project', child, request_id(payload))
        if not child or not isinstance(candidate_id, str) or not re.fullmatch(r'[a-f0-9]{32}', candidate_id):
            raise ContextError('INQUIRY_NO_LONGER_AVAILABLE')
        language = self.repo.language(self.family) if offer_id else None
        goal = bounded_text(payload.get('goal'), 500) if not offer_id else None
        finish = bounded_text(payload.get('finish_when'), 500) if not offer_id else None
        with self.repo.transaction(write=True) as c:
            self.repo._family(c, self.family)
            self.repo._person(c, self.family, child, 'CHILD')
            identifier = stable(self.family, 'project', candidate_id)
            existing = c.execute(select(inquiry_projects.c.id).where(inquiry_projects.c.id == identifier,
                inquiry_projects.c.family_id == self.family,inquiry_projects.c.child_id == child)).first()
            if existing:
                project = read_project(c, self.family, identifier)
                if not offer_id and (project['goal'], project.get('original_finish_when', project['finish_when'])) != (goal,finish):
                    raise ContextError('PROJECT_ALREADY_STARTED')
                return project
            previous = self._require_project_slot(c, child)
            if offer_id:
                brief = next_offer(c, self.family, child, language, now(),
                                   completion=completion_evidence(previous), issue=False)
                if not brief or brief['id'] != offer_id:
                    raise ContextError('PROJECT_OFFER_EXPIRED')
                goal, finish = brief['title'], brief['finish_when']
                c.execute(project_offers.update().where(project_offers.c.id == offer_id).values(closed=True))
            options = candidates(c, self.family, child, candidate_id) if not manual and not offer_id else []
            if not manual and not offer_id and not options:
                raise ContextError('INQUIRY_NO_LONGER_AVAILABLE')
            origin = options[0] if options else dict(origin_session_id='', evidence=brief.get('source_refs', []) if offer_id else [])
            c.execute(inquiry_projects.insert().values(id=identifier, family_id=self.family, child_id=child,
                origin_session_id=origin['origin_session_id'], candidate_id=candidate_id,
                origin_refs=[{k:row[k] for k in ('source_id','revision')} for row in origin['evidence']],
                goal=goal, finish_when=finish, created_at=now()))
            self.repo._bump(c, self.family)
            return read_project(c, self.family, identifier)

    def record(self, payload):
        project_id = payload.get('project_id')
        source_id = payload.get('source_id')
        revision = payload.get('revision')
        kind = payload.get('kind')
        if not isinstance(source_id, str) or type(revision) is not int or kind not in PROGRESS_KINDS:
            raise ContextError('INVALID_PROJECT_STEP')
        next_step = None if kind == 'RESULT' else bounded_text(payload.get('next_step'), 500)
        with self.repo.transaction(write=True) as c:
            self.repo._family(c, self.family)
            project = read_project(c, self.family, project_id)
            source_ref = dict(source_id=source_id, revision=revision)
            if any(step['kind'] == kind and step['source_ref'] == source_ref and step['next_step'] == next_step
                   for step in project['steps']):
                return project
            if project['status'] != 'ACTIVE':
                raise ContextError('PROJECT_ALREADY_COMPLETED' if project['status']=='COMPLETED' else 'PROJECT_PAUSED')
            evidence = valid_sources(c, self.family, [source_ref])
            if not evidence or evidence[0]['kind'] != 'TRANSCRIPT' or evidence[0]['session_id'] not in project['session_ids']:
                raise ContextError('PROJECT_EVIDENCE_REQUIRED')
            source = evidence[0]
            session_status = c.execute(select(sessions.c.status).where(sessions.c.family_id == self.family,
                sessions.c.id == source['session_id'])).scalar_one()
            if (session_status != 'ENDED' or source['subject_id'] is None or
                    source['data'].get('speaker') not in ('PARENT','CHILD') or not reliable_source(source)):
                raise ContextError('PROJECT_EVIDENCE_REQUIRED')
            if kind == 'RESULT' and (payload.get('confirmed') is not True or not project['steps']):
                raise ContextError('CONFIRM_PROJECT_RESULT')
            self._insert_step(c, project_id, uuid4().hex, kind, source_ref, next_step)
            self.repo._bump(c, self.family)
            return read_project(c, self.family, project_id)

    def _insert_step(self, connection, project_id, step_id, kind, reference, next_step):
        ordinal = connection.execute(select(func.max(project_steps.c.ordinal)).where(
            project_steps.c.family_id == self.family, project_steps.c.project_id == project_id)).scalar_one() or 0
        connection.execute(project_steps.insert().values(id=step_id, family_id=self.family,
            project_id=project_id, ordinal=ordinal + 1, kind=kind, source_ref=reference, next_step=next_step))

    def add_note(self, payload):
        project_id = payload.get('project_id')
        kind = payload.get('kind')
        if kind not in (*PROGRESS_KINDS, 'MILESTONE', 'FEEDBACK', 'BLOCKER', 'FINISH_SCOPE', 'PAUSE', 'RESUME'):
            raise ContextError('INVALID_PROJECT_STEP')
        text = '' if kind in ('PAUSE', 'RESUME') else bounded_text(payload.get('text'), 500 if kind == 'FINISH_SCOPE' else 2000)
        raw_attachment = payload.get('artifact')
        if raw_attachment is not None and kind not in PROGRESS_KINDS:
            raise ContextError('INVALID_PROJECT_ARTIFACT')
        artifact = artifacts.attachment(raw_attachment) if raw_attachment is not None else None
        next_step = bounded_text(payload['next_step'], 500) if kind in ('ATTEMPT', 'REVISION') and payload.get('next_step') else None
        milestone_id = payload.get('milestone_id')
        reviewed_step_id = payload.get('reviewed_step_id')
        due = payload.get('due_date') or None
        focus = payload.get('focus') or None
        met = payload.get('milestone_met') is True
        if kind == 'MILESTONE':
            if focus is not None and focus not in PROJECT_FOCI:
                raise ContextError('INVALID_PROJECT_FOCUS')
            if due is not None:
                try:
                    if date.fromisoformat(due).isoformat() != due:
                        raise ValueError()
                except (ValueError, TypeError):
                    raise ContextError('INVALID_PROJECT_DATE') from None
        elif due or focus:
            raise ContextError('INVALID_PROJECT_STEP')
        if (kind not in PROGRESS_KINDS and (milestone_id or met)) or (met and not milestone_id):
            raise ContextError('PROJECT_MILESTONE_NOT_FOUND')
        note_id = stable(self.family, 'project-note', project_id, request_id(payload))
        note_kind = 'UPDATE' if kind in PROGRESS_KINDS else kind
        note = dict(id=note_id, family_id=self.family, project_id=project_id, kind=note_kind, text=text,
                    reviewed_step_id=reviewed_step_id, milestone_id=milestone_id, due_date=due,
                    focus=focus, milestone_met=met)
        with self.repo.transaction(write=True) as c:
            self.repo._family(c, self.family)
            project = read_project(c, self.family, project_id)
            prior = c.execute(select(project_notes).where(project_notes.c.id==note_id,
                project_notes.c.family_id==self.family)).mappings().first()
            if prior:
                old_step = next((step for step in project['steps'] if step['id'] == note_id), None)
                old_artifact = (old_step or {}).get('artifact', {})
                if (any(prior[key] != value for key, value in note.items()) or
                        (note_kind == 'UPDATE' and (not old_step or
                         (old_step['kind'], old_step['next_step']) != (kind, next_step) or
                         any(old_artifact.get(key) != (artifact or {}).get(key) for key in ('digest','filename'))))):
                    raise ContextError('PROJECT_REQUEST_ALREADY_USED')
                return project
            if kind in ('FEEDBACK', 'BLOCKER'):
                if not any(step['id'] == reviewed_step_id for step in project['steps']):
                    raise ContextError('INVALID_PROJECT_STEP')
                if kind == 'BLOCKER' and (project['status'] != 'ACTIVE' or reviewed_step_id != project['steps'][-1]['id']):
                    raise ContextError('PROJECT_DIRECTION_CHANGED')
            elif reviewed_step_id:
                raise ContextError('INVALID_PROJECT_STEP')
            elif project['status'] == 'COMPLETED':
                raise ContextError('PROJECT_ALREADY_COMPLETED')
            elif kind == 'RESUME':
                if project['status'] == 'ACTIVE':
                    return project
                self._require_project_slot(c, project['child_id'])
            elif project['status'] == 'PAUSED':
                if kind == 'PAUSE':
                    return project
                raise ContextError('PROJECT_PAUSED')
            if milestone_id and not any(item['id'] == milestone_id for item in project['milestones']):
                raise ContextError('PROJECT_MILESTONE_NOT_FOUND')
            if kind == 'RESULT' and (payload.get('confirmed') is not True or not project['steps']):
                raise ContextError('CONFIRM_PROJECT_RESULT')
            c.execute(project_notes.insert().values(**note, recorded_at=now()))
            if note_kind == 'UPDATE':
                self._insert_step(c, project_id, note_id, kind, {}, next_step)
                if artifact:
                    c.execute(project_artifacts.insert().values(step_id=note_id, family_id=self.family,
                        project_id=project_id, **artifact))
            self.repo._bump(c, self.family)
            return read_project(c, self.family, project_id)

    def remove_step(self, payload):
        project_id, step_id = payload.get('project_id'), payload.get('step_id')
        if not isinstance(step_id,str) or not re.fullmatch(r'[a-f0-9]{32}',step_id):
            raise ContextError('INVALID_PROJECT_STEP')
        with self.repo.transaction(write=True) as c:
            self.repo._family(c,self.family)
            project = read_project(c,self.family,project_id)
            removed = c.execute(delete(project_steps).where(project_steps.c.family_id==self.family,
                project_steps.c.project_id==project_id,project_steps.c.id==step_id))
            if not removed.rowcount:
                return project
            c.execute(delete(project_artifacts).where(project_artifacts.c.family_id==self.family,
                project_artifacts.c.project_id==project_id, project_artifacts.c.step_id==step_id))
            c.execute(delete(project_notes).where(project_notes.c.family_id==self.family,
                project_notes.c.project_id==project_id,
                (project_notes.c.id==step_id) | (project_notes.c.reviewed_step_id==step_id)))
            self.repo._bump(c,self.family)
            return read_project(c,self.family,project_id)


def project_conversation_context(project):
    latest = project['steps'][-1] if project['steps'] else None
    return dict(goal=project['goal'], finish_when=project['finish_when'],
        child_selected_next_try=project['next_step'],
        last_attempt=(dict(text=latest['evidence']['text'][:1200], basis=latest['evidence']['basis'])
                      if latest else None))


def live_context(repo, family, session, latest, *, soniox_trial=False, preferred_source_refs=(), inquiry_topic=None):
    """Use explicit continuity, with an extra relevance check once speech exists."""
    records, manifest, evidence = [], [], {}
    project_context = None
    reliable_latest = latest and reliable_turn(latest,soniox_trial=soniox_trial)
    latest_terms = context_terms(latest['text']) if reliable_latest else set()
    vault_terms = specific_terms(inquiry_topic if inquiry_topic is not None else session['topic'])
    if session.get('project_id') and reliable_latest:
        current_terms = specific_terms(latest['text'])
        if len(current_terms) >= 2:
            vault_terms = current_terms
    planned_documents = {entry['source_id'] for entry in preferred_source_refs}

    def include(record, rows):
        records.append(record)
        manifest.append(dict(context_source_id=record['record_id'], source_refs=record['source_refs']))
        for row in rows:
            original = row['text']
            if parent_document(row):
                terms = vault_terms if row['kind'] != 'PHILOSOPHY' else set()
                original = vault_excerpt(original, terms) or vault_excerpt(original, set())
            evidence[row['id']] = dict(id=row['id'], revision=row['revision'], text=original,
                occurred_at=observed_at(row), subject_id=row['subject_id'], kind=row['kind'])

    def add(row, kind, basis, **metadata):
        include(dict(record_id='src:'+row['id'], record_kind=kind, text=row['text'], basis=basis,
                     source_refs=[ref(row)], **metadata), [row])

    def eligible(row):
        return (row['subject_id'] in (session['child_id'],session['parent_id']) and len(row['text']) <= 1600
                and reliable_source(row))

    with repo.transaction() as c:
        repo._family(c, family)
        linked = []
        project_id = session.get('project_id')
        if project_id:
            project = read_project(c, family, project_id)
            if project['child_id'] == session['child_id'] and project['status'] == 'ACTIVE':
                project_context = project_conversation_context(project)
            recent = c.execute(select(project_steps.c.source_ref,project_steps.c.kind,project_steps.c.next_step).where(
                project_steps.c.family_id==family,project_steps.c.project_id==project_id)
                .order_by(project_steps.c.ordinal.desc()).limit(4)).mappings()
            steps = {}
            for step in recent:
                rows = valid_sources(c,family,[step['source_ref']]) if step['source_ref'] else []
                if rows and rows[0]['session_id'] != session['id'] and eligible(rows[0]):
                    steps.setdefault(rows[0]['id'],(rows[0],step))
                if len(steps)==2:
                    break
            # A current turn can refer to parts of the same experiment across two days.
            step_terms = set().union(*(context_terms(row['text']) for row,_ in steps.values()))
            if latest is None or len(latest_terms & step_terms)>=2:
                for row,step in reversed(steps.values()):
                    add(row,row['kind'],'SOURCE_STATEMENT',project_step=dict(kind=step['kind'],next_step=step['next_step']))
            if not steps:
                origin = c.execute(select(inquiry_projects.c.origin_refs).where(inquiry_projects.c.family_id==family,
                    inquiry_projects.c.id==project_id)).scalar_one()
                linked.extend(valid_sources(c,family,origin[:2]))
        if preferred_source_refs:
            linked.extend(valid_sources(c, family, preferred_source_refs))
        for link in c.execute(select(links).where(links.c.family_id == family, links.c.from_id == session['id'],
                links.c.active.is_(True), links.c.relation == 'CONTINUES',links.c.basis == 'EXPLICIT')).mappings():
            linked.extend(valid_sources(c,family,link['source_refs']))
        for row in linked:
            if len(records) >= 2:
                break
            if row['id'] in evidence or not eligible(row):
                continue
            if parent_document(row):
                if row['subject_id']==session['child_id'] and (observed_at(row) or '')<=now():
                    text = vault_excerpt(row['text'],vault_terms) if vault_terms else ''
                    if not text and row['id'] in planned_documents:
                        text = vault_excerpt(row['text'],set())
                    if text:
                        include(dict(record_id='src:'+row['id'],record_kind=row['kind'],text=text,
                            basis='PARENT_REPORTED',source_refs=[ref(row)]),[row])
                continue
            if latest is not None and len(latest_terms & context_terms(row['text']))<2:
                continue
            add(row,row['kind'],'SOURCE_STATEMENT')
        if vault_terms:
            for record, rows in vault_records(c, family, session['child_id'], now(),
                    kinds=OBSERVATION_KINDS, terms=vault_terms, raw_fallback=True):
                if not any(row['id'] in evidence for row in rows):
                    include(record, rows)
        # An explicit parent philosophy is a facilitation preference, not a historical child claim.
        for row in c.execute(select(sources).where(sources.c.family_id == family,
                sources.c.subject_id == session['parent_id'], sources.c.kind == 'PHILOSOPHY',
                sources.c.deleted.is_(False)).order_by(sources.c.occurred_at.desc()).limit(3)).mappings():
            if not row['data'].get('asr_quality') and (observed_at(row) or '') <= now():
                value = vault_excerpt(row['text'],set()) if parent_document(row) else row['text']
                if not 1 <= len(value) <= 1600:
                    continue
                include(dict(record_id='src:'+row['id'], record_kind='PARENT_PHILOSOPHY',
                    text=value, basis='EXPLICIT', source_refs=[ref(row)]), [row])
                break
    result = dict(records=records, source_manifest=manifest, evidence=list(evidence.values()))
    if project_context:
        result['project_context'] = project_context
    return dict(result,version=sha256(json.dumps(result,sort_keys=True).encode()).hexdigest())
