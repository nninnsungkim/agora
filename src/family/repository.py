"""Consent-scoped evidence and derived context, with transactional invalidation."""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from hashlib import sha256
from uuid import uuid4, uuid5, NAMESPACE_URL
import json
import re
from threading import RLock, local
from sqlalchemy import create_engine, select, update, delete, and_, or_, func, text
from sqlalchemy.pool import StaticPool
from .models import metadata, families, entities, sessions, sources, revisions, claims, links, jobs, receipts
from .models import (inquiry_projects, project_notes, project_sessions, project_steps, vault_connections,
                     saved_plans, planning_drafts, family_preferences, recording_preferences)
from .models import child_profiles, project_artifacts, project_offers, session_digests, retention_runs
from .models import (claim_topics, memory_documents, workbench_chats, workbench_checkins, workbench_gallery, workbench_onboarding,
                     workbench_outputs, workbench_projects, workbench_reminders, workbench_turns)
from .sqlite_erasure import SQLiteErasure


def now():
    return datetime.now(timezone.utc).isoformat()


def _effective_time(value):
    stamp = datetime.fromisoformat(value)
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)


def supersession_replacement(old, candidates):
    earliest = _effective_time(old['valid_from']) if old.get('valid_from') else None
    eligible = (row for row in candidates if row['subject_id'] == old['subject_id']
        and row['kind'] == old['kind'] and row['basis'] == 'EXPLICIT' and row.get('valid_from')
        and (earliest is None or _effective_time(row['valid_from']) >= earliest))
    return min(eligible, key=lambda row: _effective_time(row['valid_from']), default=None)


def stable(*parts):
    return uuid5(NAMESPACE_URL, json.dumps(parts, ensure_ascii=False)).hex


def ref(row):
    return dict(source_id=row['id'], revision=row['revision'])


class ContextError(ValueError):
    pass


def _compiler_input_digest(inputs):
    evidence = {key: value for key, value in inputs.items() if key != 'family_version'}
    return sha256(json.dumps(evidence, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Repository:
    def __init__(self, url, *, initialize=False):
        kwargs = dict(hide_parameters=True, pool_pre_ping=True)
        if url.startswith('sqlite'):
            kwargs['connect_args'] = {'check_same_thread': False}
            if ':memory:' in url: kwargs['poolclass'] = StaticPool
        self.engine = create_engine(url, **kwargs)
        self._sqlite_erasure = SQLiteErasure(self.engine) if self.engine.dialect.name == 'sqlite' else None
        self.lock = RLock()
        self._atomic = local()
        if initialize: metadata.create_all(self.engine)

    @contextmanager
    def transaction(self, *, write=False):
        # One application process; DB row locks protect other worker processes on PostgreSQL.
        existing = getattr(self._atomic, 'connection', None)
        if existing is not None:
            yield existing
            return
        with self.lock:
            with self.engine.begin() as c:
                if write and self.engine.dialect.name == 'sqlite':
                    c.exec_driver_sql('BEGIN IMMEDIATE')
                yield c
            if self._sqlite_erasure:
                self._sqlite_erasure.after_commit()

    def schedule_file_erasure(self, connection, *, compact=False):
        if self._sqlite_erasure:
            self._sqlite_erasure.request(connection, compact=compact)

    @contextmanager
    def plan_transaction(self):
        """Start, checkpoint and consume a saved plan in one commit, including nested repository calls."""
        if getattr(self._atomic, 'connection', None) is not None:
            raise RuntimeError('A plan operation is already active.')
        with self.transaction(write=True) as connection:
            self._atomic.connection = connection
            try:
                yield connection
            finally:
                del self._atomic.connection

    def _family(self, c, family, *, consent=True):
        row = c.execute(select(families).where(families.c.id == family).with_for_update()).mappings().first()
        if not row or (consent and not row['consent']): raise ContextError('CONTEXT_CONSENT_REQUIRED')
        return dict(row)

    def _bump(self, c, family):
        c.execute(update(families).where(families.c.id == family).values(version=families.c.version + 1))

    def configure(self, family, consent, *, policy_version=1):
        if type(consent) is not bool or type(policy_version) is not int or policy_version < 1:
            raise ContextError('INVALID_CONSENT')
        with self.transaction(write=True) as c:
            row = c.execute(select(families).where(families.c.id == family).with_for_update()).mappings().first()
            if not consent:
                for cache in (claim_topics,memory_documents):
                    c.execute(delete(cache).where(cache.c.family_id==family))
                c.execute(delete(family_preferences).where(family_preferences.c.family_id == family))
                c.execute(delete(recording_preferences).where(recording_preferences.c.family_id == family))
                c.execute(delete(child_profiles).where(child_profiles.c.family_id == family))
            if not row:
                c.execute(families.insert().values(id=family, consent=consent, consent_version=policy_version, version=1))
            elif row['consent'] != consent or row['consent_version'] != policy_version:
                c.execute(update(families).where(families.c.id == family).values(consent=consent,
                    consent_version=policy_version, version=row['version']+1))
                if not consent:
                    # Revoke also erases owned evidence/derivatives/checkpoints; external downloads are outside this store.
                    c.execute(update(vault_connections).where(vault_connections.c.family_id==family).values(enabled=False))
                    for table in (workbench_onboarding, workbench_checkins, workbench_reminders, workbench_gallery, workbench_projects, workbench_chats, workbench_outputs,
                                  workbench_turns, session_digests, retention_runs, saved_plans, planning_drafts, project_artifacts, project_offers, project_notes, project_steps, project_sessions, inquiry_projects, links, claims,
                                  revisions, sources, jobs, receipts, sessions, entities):
                        c.execute(delete(table).where(table.c.family_id == family))
            if row and not consent:
                self.schedule_file_erasure(c, compact=True)
        return self.status(family)

    def language(self, family):
        with self.transaction() as c:
            return c.scalar(select(family_preferences.c.language).where(
                family_preferences.c.family_id == family)) or 'en'

    def set_language(self, family, language):
        if language not in ('en', 'ko'):
            raise ContextError('Choose English or Korean.')
        # The app can be localized before a family consents to storing conversations.
        if self.engine.dialect.name == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        with self.transaction() as c:
            stmt = insert(family_preferences).values(family_id=family, language=language)
            c.execute(stmt.on_conflict_do_update(index_elements=['family_id'], set_={'language':language}))
        return language

    def status(self, family):
        with self.transaction() as c:
            row = c.execute(select(families).where(families.c.id == family)).mappings().first()
            return dict(row) if row else dict(id=family, consent=False, consent_version=0, version=0)

    def recording_choices(self, family):
        with self.transaction() as c:
            self._family(c, family)
            row = c.execute(select(recording_preferences.c.coaching, recording_preferences.c.review)
                            .where(recording_preferences.c.family_id == family)).mappings().first()
            return dict(row) if row is not None else None

    def set_recording_choices(self, family, choices):
        if self.engine.dialect.name == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        with self.transaction() as c:
            self._family(c, family)
            statement = insert(recording_preferences).values(family_id=family, **choices)
            c.execute(statement.on_conflict_do_update(index_elements=['family_id'], set_=choices))
        return dict(choices)

    def add_person(self, family, kind, name, entity_id=None):
        if kind not in ('PARENT','CHILD') or not isinstance(name,str) or not 1 <= len(name.strip()) <= 100:
            raise ContextError('INVALID_PERSON')
        eid = entity_id or uuid4().hex
        if not isinstance(eid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',eid):
            raise ContextError('INVALID_PERSON_ID')
        with self.transaction() as c:
            self._family(c, family)
            prior = c.execute(select(entities).where(entities.c.id == eid)).mappings().first()
            if prior:
                if prior['family_id'] != family or prior['kind'] != kind or prior['name'] != name.strip():
                    raise ContextError('PERSON_ID_CONFLICT')
                return dict(prior)
            row = dict(id=eid,family_id=family,kind=kind,name=name.strip(),subject_id=eid,
                       origin_job=None,active=True,source_refs=[])
            c.execute(entities.insert().values(**row));self._bump(c,family)
            return row

    def _person(self,c,family,eid,kind=None):
        row = c.execute(select(entities).where(entities.c.id==eid,entities.c.family_id==family,
            entities.c.active.is_(True))).mappings().first()
        if not row or (kind and row['kind']!=kind): raise ContextError('PERSON_NOT_IN_FAMILY')
        return dict(row)

    def person(self, family, person_id, kind=None):
        with self.transaction() as connection:
            self._family(connection, family)
            return self._person(connection, family, person_id, kind)

    def child_age(self, family, child):
        if child is None:
            return None
        with self.transaction() as connection:
            self._family(connection, family)
            self._person(connection, family, child, 'CHILD')
            return connection.scalar(select(child_profiles.c.age).where(
                child_profiles.c.family_id == family, child_profiles.c.child_id == child))

    def set_child_age(self, family, child, age):
        if age is not None and (type(age) is not int or not 3 <= age <= 18):
            raise ContextError('Enter an age from 3 to 18, or leave it blank.')
        with self.transaction() as connection:
            self._family(connection, family)
            self._person(connection, family, child, 'CHILD')
            scope = (child_profiles.c.family_id == family, child_profiles.c.child_id == child)
            current = connection.scalar(select(child_profiles.c.age).where(*scope))
            if age == current:
                return
            if age is None:
                connection.execute(delete(child_profiles).where(*scope))
            elif current is None:
                connection.execute(child_profiles.insert().values(family_id=family, child_id=child, age=age))
            else:
                connection.execute(update(child_profiles).where(*scope).values(age=age))

    def begin(self, family, session_id, parent_id, child_id, topic, from_source_id=None, project_id=None):
        with self.transaction() as c:
            self._family(c,family);self._person(c,family,parent_id,'PARENT')
            if child_id: self._person(c,family,child_id,'CHILD')
            continuation=[]
            if from_source_id:
                old=c.execute(select(sources).where(sources.c.family_id==family,sources.c.id==from_source_id,
                    sources.c.deleted.is_(False))).mappings().first()
                if not old or (old['subject_id'] and old['subject_id'] not in (parent_id,child_id)):
                    raise ContextError('SOURCE_NOT_FOUND')
                if old['session_id'] and not c.execute(select(sessions.c.id).where(
                        sessions.c.family_id==family,sessions.c.id==old['session_id'],
                        sessions.c.child_id==child_id,sessions.c.parent_id==parent_id)).first():
                    raise ContextError('SOURCE_NOT_FOUND')
                continuation=[ref(old)]
            if project_id:
                from .inquiry import read_project
                project=read_project(c,family,project_id)
                if project['child_id']!=child_id or project['status']!='ACTIVE':
                    raise ContextError('PROJECT_NOT_RESUMABLE')
                c.execute(project_sessions.insert().values(session_id=session_id,family_id=family,project_id=project_id))
            c.execute(sessions.insert().values(id=session_id,family_id=family,parent_id=parent_id,
                child_id=child_id,topic=topic,status='LIVE',created_at=now(),checkpoint={}))
            c.execute(entities.insert().values(id=session_id,family_id=family,kind='SESSION',name=topic,
                subject_id=child_id,origin_job=None,active=True,source_refs=continuation))
            if continuation:
                c.execute(links.insert().values(id=stable(family,'continuation',session_id),family_id=family,
                    from_id=session_id,to_id=from_source_id,relation='CONTINUES',basis='EXPLICIT',source_refs=continuation,
                    active=True,origin_job='SERVICE_CONTINUATION'))
            self._bump(c,family)

    def session(self,family,sid):
        with self.transaction() as c:
            self._family(c,family)
            row=c.execute(select(sessions,project_sessions.c.project_id,entities.c.source_refs.label('starting_source_refs'))
                .outerjoin(entities,and_(entities.c.id==sessions.c.id,entities.c.family_id==family,entities.c.kind=='SESSION'))
                .outerjoin(project_sessions,
                and_(project_sessions.c.session_id==sessions.c.id,project_sessions.c.family_id==family))
                .where(sessions.c.id==sid,sessions.c.family_id==family)).mappings().first()
            if not row: raise ContextError('SESSION_NOT_FOUND')
            return dict(row)

    def checkpoint(self,family,sid,payload,status='LIVE'):
        with self.transaction() as c:
            self._family(c,family)
            if status=='ENDED':
                payload={k:v for k,v in payload.items() if k!='pinned_pack'}
                first=c.execute(update(sessions).where(sessions.c.id==sid,sessions.c.family_id==family,
                    sessions.c.status=='LIVE').values(checkpoint=payload,status=status))
                if first.rowcount:
                    self._bump(c,family)
                    self._queue(c,family,'session:'+sid)
                    return
            scope=(sessions.c.id==sid,sessions.c.family_id==family)
            result=c.execute(update(sessions).where(*scope,sessions.c.status==status)
                .values(checkpoint=payload))
            if result.rowcount!=1 and not c.scalar(select(sessions.c.id).where(*scope)):
                raise ContextError('SESSION_NOT_FOUND')

    def bind_session_sources(self,family,sid,refs):
        """Retain lineage for a starting brief without copying historical text."""
        with self.transaction() as c:
            self._family(c,family)
            from .inquiry import valid_sources
            if not valid_sources(c,family,refs): raise ContextError('STARTING_SOURCES_CHANGED')
            row=c.execute(select(entities.c.source_refs).where(entities.c.family_id==family,
                entities.c.id==sid,entities.c.kind=='SESSION')).scalar_one()
            merged={r['source_id']:r for r in [*row,*refs]}
            c.execute(update(entities).where(entities.c.family_id==family,entities.c.id==sid)
                      .values(source_refs=list(merged.values())))

    def _queue(self,c,family,scope):
        # Coalesce pending jobs, but never reuse the lease of an in-flight model call.
        if scope.startswith('session:') and c.scalar(select(sources.c.id).where(
                sources.c.family_id==family,sources.c.session_id==scope[8:],
                sources.c.data['retention'].as_string()=='EXPIRED').limit(1)):
            return None
        row=c.execute(select(jobs).where(jobs.c.family_id==family,jobs.c.scope==scope,
            jobs.c.status.in_(['PENDING','RETRY','NOT_CONFIGURED']))).mappings().first()
        if row:
            c.execute(update(jobs).where(jobs.c.id==row['id']).values(status='PENDING',available_at=now()))
            return row['id']
        jid=uuid4().hex
        c.execute(jobs.insert().values(id=jid,family_id=family,scope=scope,status='PENDING',attempts=0,
            available_at=now(),lease_until=None,lease_token=None,input_version=None,error=None,mode=None))
        return jid

    def enqueue(self,family,scope):
        with self.transaction() as c:
            self._family(c,family);return self._queue(c,family,scope)

    def _invalidate(self,c,family,source_id,*,preserve_idle_checkpoint=False):
        c.execute(update(workbench_onboarding).where(workbench_onboarding.c.family_id==family,
            workbench_onboarding.c.source_id==source_id).values(shared_idea='', version=workbench_onboarding.c.version+1))
        c.execute(delete(memory_documents).where(memory_documents.c.family_id==family))
        # Parent confirmations/bookmarks may quote the line that is being changed.
        # Follow those dependencies before clearing derived claims and checkpoints.
        notes=c.execute(select(sources.c.id,sources.c.data).where(sources.c.family_id==family,
            sources.c.deleted.is_(False),sources.c.kind=='PARENT_NOTE',
            sources.c.data['origin'].as_string()=='FAMILY_NOTEBOOK')).mappings().all()
        affected={source_id}
        for note in notes:
            nid=note['id']
            deps=[*note['data'].get('source_refs',()),*note['data'].get('retained_originals',())]
            if nid==source_id or not any(r['source_id']==source_id for r in deps):
                continue
            c.execute(update(sources).where(sources.c.family_id==family,sources.c.id==nid).values(
                deleted=True,text='',data={},revision=sources.c.revision+1))
            c.execute(delete(revisions).where(revisions.c.family_id==family,revisions.c.source_id==nid))
            derived=self._invalidate(c,family,nid,preserve_idle_checkpoint=preserve_idle_checkpoint)
            affected.update(derived)
            for table in (claims,links,entities):
                c.execute(delete(table).where(table.c.family_id==family,table.c.id.in_(derived)))
        for table in (saved_plans, planning_drafts):
            for plan in c.execute(select(table.c.id, table.c.source_refs).where(table.c.family_id==family)).mappings():
                if any(item['source_id']==source_id for item in plan['source_refs']):
                    c.execute(delete(table).where(table.c.id==plan['id']))
        rows=[(table,dict(row)) for table in (entities,claims,links)
              for row in c.execute(select(table).where(table.c.family_id==family)).mappings()]
        changed=True
        while changed:
            before=len(affected)
            for _,row in rows:
                if (any(r['source_id']==source_id for r in row['source_refs']) or
                        any(row.get(k) in affected for k in ('entity_id','from_id','to_id'))):
                    affected.add(row['id'])
            changed=len(affected)!=before
        for table in (entities,claims,links):
            c.execute(update(table).where(table.c.family_id==family,table.c.id.in_(affected)).values(active=False))
        c.execute(delete(claim_topics).where(claim_topics.c.family_id==family,claim_topics.c.claim_id.in_(affected)))
        stale_directions = [row['from_id'] for table,row in rows if table is links
                            and row['relation']=='PROJECT_DIRECTION_CONTEXT' and row['id'] in affected]
        if stale_directions:
            c.execute(delete(project_notes).where(project_notes.c.family_id==family,
                project_notes.c.kind=='DIRECTION',project_notes.c.id.in_(stale_directions)))
        # Session titles/openings created from old evidence are derived too.
        impacted_sessions=update(sessions).where(sessions.c.family_id==family,sessions.c.id.in_(affected))
        if preserve_idle_checkpoint:
            impacted_sessions=impacted_sessions.where(sessions.c.status=='ENDED')
        c.execute(impacted_sessions
                  .values(topic='Conversation',checkpoint={}))
        c.execute(update(entities).where(entities.c.family_id==family,entities.c.id.in_(affected),entities.c.kind=='SESSION')
                  .values(name='Conversation'))
        # Remove derived project text when its exact supporting source changes.
        for step in c.execute(select(project_steps.c.id,project_steps.c.source_ref).where(
                project_steps.c.family_id==family)).mappings():
            if step['source_ref'].get('source_id')==source_id:
                c.execute(delete(project_artifacts).where(project_artifacts.c.family_id==family,
                    project_artifacts.c.step_id==step['id']))
                c.execute(delete(project_notes).where(project_notes.c.family_id==family,
                    project_notes.c.reviewed_step_id==step['id']))
                c.execute(delete(project_steps).where(project_steps.c.id==step['id']))
        return affected

    def put_source(self,family,*,external_key,text_value,kind,subject_id=None,session_id=None,
                   occurred_at=None,data=None,event_id=None,expected_revision=None,queue=True,invalidated=None):
        if not isinstance(text_value,str) or not 1<=len(text_value.strip())<=24000:
            raise ContextError('INVALID_SOURCE_TEXT')
        if not isinstance(external_key,str) or not 1<=len(external_key)<=240:
            raise ContextError('INVALID_SOURCE_KEY')
        if event_id is not None and (not isinstance(event_id,str) or not 1<=len(event_id)<=240):
            raise ContextError('INVALID_EVENT_ID')
        if kind not in ('TRANSCRIPT','PARENT_NOTE','PHILOSOPHY','GROWTH_OBSERVATION','SAVED_INQUIRY','VOICE_NOTE'):
            raise ContextError('INVALID_SOURCE_KIND')
        payload=dict(text=text_value.strip(),kind=kind,subject_id=subject_id,session_id=session_id,data=data or {})
        digest=sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        sid=stable(family,external_key)
        timestamp=occurred_at or now()
        try:
            parsed=datetime.fromisoformat(timestamp)
            if parsed.tzinfo is None: raise ValueError('Timezone required.')
            timestamp=parsed.astimezone(timezone.utc).isoformat()
        except (ValueError,TypeError): raise ContextError('INVALID_EVENT_TIME') from None
        with self.transaction() as c:
            self._family(c,family)
            if subject_id: self._person(c,family,subject_id)
            session_status=None
            if session_id:
                session_status=c.execute(select(sessions.c.status).where(
                    sessions.c.id==session_id,sessions.c.family_id==family)).scalar_one_or_none()
                if session_status is None:
                    raise ContextError('SESSION_NOT_FOUND')
            prior=c.execute(select(sources).where(sources.c.id==sid,sources.c.family_id==family)).mappings().first()
            if event_id:
                receipt=c.execute(select(receipts).where(receipts.c.family_id==family,receipts.c.event_id==event_id)).mappings().first()
                if receipt:
                    if receipt['digest']!=digest: raise ContextError('EVENT_ID_CONFLICT')
                    return dict(prior) if prior else dict(id=sid,duplicate=True,deleted=True)
            if expected_revision is not None and (not prior or prior['revision']!=expected_revision):
                raise ContextError('SOURCE_REVISION_CONFLICT')
            if prior and prior['deleted']: raise ContextError('SOURCE_DELETED')
            if prior and not prior['deleted'] and all(prior[k]==v for k,v in payload.items()):
                if event_id: c.execute(receipts.insert().values(family_id=family,event_id=event_id,digest=digest))
                return dict(prior)
            row=dict(id=sid,family_id=family,external_key=external_key,**payload,
                revision=prior['revision']+1 if prior else 1,occurred_at=timestamp,recorded_at=now(),deleted=False)
            if prior:
                from .retention import redact
                changed=redact(c,self,family,prior) | self._invalidate(c,family,sid)
                if invalidated is not None:
                    invalidated.update(changed)
                if prior['session_id']:
                    c.execute(update(sessions).where(sessions.c.family_id==family,sessions.c.id==prior['session_id']).values(checkpoint={}))
                c.execute(update(sources).where(sources.c.id==sid).values(**row))
            else: c.execute(sources.insert().values(**row))
            c.execute(revisions.insert().values(source_id=sid,revision=row['revision'],family_id=family,record=row))
            if kind=='PARENT_NOTE' and row['data'].get('memory_kind')=='CHILD_REFLECTION' and row['data'].get('from_session'):
                from .retention import stage_digest
                stage_digest(c,family,row['data']['from_session'])
            if event_id: c.execute(receipts.insert().values(family_id=family,event_id=event_id,digest=digest))
            # The session checkpoint tracks live transcript changes. Publish that
            # conversation to family memory once, when its status becomes ENDED.
            live_turn=kind=='TRANSCRIPT' and session_status=='LIVE'
            if not live_turn:
                self._bump(c,family)
            if queue and not live_turn:
                self._queue(c,family,'session:'+session_id if session_id else 'source:'+sid)
            return row

    def erase_source(self,family,source_id,expected_revision):
        with self.transaction() as c:
            self._family(c,family)
            row=c.execute(select(sources).where(sources.c.id==source_id,sources.c.family_id==family)).mappings().first()
            if not row or (row['revision']!=expected_revision and not (
                    row['data'].get('retention')=='EXPIRED' and expected_revision==row['revision']-1)):
                raise ContextError('SOURCE_REVISION_CONFLICT')
            from .workbench_evidence import KIND, erase_message
            if row['kind'] == KIND:
                erase_message(c, row)
            from .retention import redact
            digest_changes=redact(c,self,family,row)
            affected=self._invalidate(c,family,source_id)
            # Actual erasure, including old revisions and any checkpoint containing the source text.
            c.execute(delete(revisions).where(revisions.c.source_id==source_id,revisions.c.family_id==family))
            c.execute(update(sources).where(sources.c.id==source_id).values(text='',data={},deleted=True,revision=row['revision']+1))
            for table in (claims,links,entities):
                c.execute(delete(table).where(table.c.family_id==family,table.c.id.in_(affected)))
            # Historical context/issued guidance can occur in later session checkpoints too.
            c.execute(update(sessions).where(sessions.c.family_id==family).values(checkpoint={}))
            c.execute(update(sessions).where(sessions.c.family_id==family,sessions.c.id.in_(affected)).values(topic='Conversation'))
            self._bump(c,family)
            if row['data'].get('retention')!='EXPIRED' and row['kind'] not in ('SESSION_DIGEST', KIND):
                self._queue(c,family,'session:'+row['session_id'] if row['session_id'] else 'source:'+source_id)
            self.schedule_file_erasure(c)
            return affected | digest_changes

    def listing(self,family,*,subject_id=None,limit=100):
        with self.transaction() as c:
            state=self._family(c,family)
            def rows(table,extra=()):
                query=select(table).where(table.c.family_id==family,*extra)
                if subject_id and 'subject_id' in table.c: query=query.where(table.c.subject_id==subject_id)
                if table is sources: query=query.order_by(sources.c.occurred_at.desc(),sources.c.id.desc())
                elif table is claims: query=query.order_by(claims.c.recorded_at.desc())
                elif table is jobs: query=query.order_by(jobs.c.available_at.desc())
                return [dict(r) for r in c.execute(query.limit(limit)).mappings()]
            claim_rows=rows(claims,(claims.c.active.is_(True),))
            from .context_evidence import attach_tags
            attach_tags(c,family,claim_rows)
            relation_rows=rows(links,(links.c.active.is_(True),))
            by_claim={r['id']:r for r in claim_rows}
            for relation in relation_rows:
                if relation['relation']!='SUPERSEDES': continue
                replacement=by_claim.get(relation['from_id']);previous=by_claim.get(relation['to_id'])
                if previous and replacement and replacement['valid_from']:
                    previous['valid_to']=min(x for x in (previous['valid_to'],replacement['valid_from']) if x)
            return dict(version=state['version'],consent=True,
                people=rows(entities,(entities.c.kind.in_(['PARENT','CHILD']),entities.c.active.is_(True))),
                sources=sorted(rows(sources,(sources.c.deleted.is_(False), sources.c.kind!='WORKBENCH_MESSAGE')),
                               key=lambda r:r['occurred_at'],reverse=True),
                claims=claim_rows,
                entities=rows(entities,(entities.c.active.is_(True),)),links=relation_rows,
                jobs=rows(jobs))

    def page_sources(self,family,*,subject_id=None,cursor=None,limit=100):
        if type(limit) is not int or not 1<=limit<=200: raise ContextError('INVALID_PAGE_LIMIT')
        with self.transaction() as c:
            self._family(c,family)
            query=select(sources).where(sources.c.family_id==family,sources.c.deleted.is_(False),
                                        sources.c.kind!='WORKBENCH_MESSAGE')
            if subject_id: query=query.where(sources.c.subject_id==subject_id)
            if cursor:
                if not isinstance(cursor,dict) or set(cursor)!={'occurred_at','id'}: raise ContextError('INVALID_CURSOR')
                query=query.where(or_(sources.c.occurred_at<cursor['occurred_at'],
                    and_(sources.c.occurred_at==cursor['occurred_at'],sources.c.id<cursor['id'])))
            rows=[dict(r) for r in c.execute(query.order_by(sources.c.occurred_at.desc(),sources.c.id.desc()).limit(limit+1)).mappings()]
            more=len(rows)>limit;rows=rows[:limit]
            return dict(sources=rows,next_cursor=dict(occurred_at=rows[-1]['occurred_at'],id=rows[-1]['id']) if more else None)

    def search(self,family,query,*,subject_id=None,since=None,until=None,limit=12):
        if not isinstance(query,str) or not 1<=len(query)<=500: raise ContextError('INVALID_QUERY')
        terms=list(dict.fromkeys(re.findall(r'[\w]+',query.lower())))[:24]
        stop={'what','when','where','did','does','the','a','an','of','to','my','our','about','has','have','how','is','was','and','can','we','i','you','she','he','it','in'}
        terms=[v for v in terms if v not in stop and len(v)>1]
        with self.transaction() as c:
            self._family(c,family)
            results=[]
            from .context_evidence import specific_terms, tag_terms
            wanted={'@'+term for term in specific_terms(query)}
            tagged={}
            if wanted:
                index=select(claim_topics,claims.c.subject_id).join(claims,
                    and_(claims.c.id==claim_topics.c.claim_id,claims.c.family_id==claim_topics.c.family_id)).where(
                    claim_topics.c.family_id==family,claims.c.active.is_(True))
                if subject_id:
                    index=index.where(claims.c.subject_id==subject_id)
                for entry in c.execute(index).mappings():
                    matches=wanted & tag_terms(entry)
                    if matches:
                        tagged[entry['claim_id']]=len(matches)
            for table,kind in ((sources,'source'),(claims,'claim')):
                base=select(table).where(table.c.family_id==family,
                    table.c.deleted.is_(False) if table is sources else table.c.active.is_(True))
                if subject_id: base=base.where(table.c.subject_id==subject_id)
                column=table.c.occurred_at if table is sources else table.c.valid_from
                if table is sources and (since or until):
                    base=base.where(sources.c.data['date_unknown'].as_boolean().is_not(True))
                if since: base=base.where(column>=since)
                if until: base=base.where(column<=until)
                if terms:
                    if c.dialect.name=='postgresql':
                        ts=func.to_tsvector('english',table.c.text)
                        predicate=ts.op('@@')(func.to_tsquery('english',' | '.join(terms)))
                    else:
                        predicate=or_(*(table.c.text.ilike('%'+term.replace('%','').replace('_','')+'%') for term in terms))
                    base=base.where(or_(predicate,table.c.id.in_(tagged)) if table is claims and tagged else predicate)
                else: continue
                if terms and c.dialect.name=='postgresql':
                    base=base.order_by(func.ts_rank(ts,func.to_tsquery('english',' | '.join(terms))).desc())
                for row in c.execute(base.limit(200)).mappings():
                    record=dict(row)
                    score=sum(t in record['text'].lower() for t in terms)
                    if table is claims:
                        score+=2*tagged.get(record['id'],0)
                    results.append(dict(kind=kind,record=record,score=score))
            return sorted(results,key=lambda r:(r['score'],r['record'].get('recorded_at','')),reverse=True)[:limit]

    def source(self,family,source_id,*,for_erasure=False):
        with self.transaction() as c:
            self._family(c,family)
            row=c.execute(select(sources).where(sources.c.family_id==family,sources.c.id==source_id)).mappings().first()
            if not row or row['deleted'] and not (for_erasure and row['data'].get('retention')=='EXPIRED'):
                raise ContextError('SOURCE_NOT_FOUND')
            from .workbench_evidence import KIND, resolve
            if row['kind'] == KIND:
                record = resolve(c, row, usable=False)
                if not record:
                    raise ContextError('SOURCE_NOT_FOUND')
                return record
            return dict(row)

    def correct_workbench_source(self, family, source_id, revision, text_value, invalidated):
        if not isinstance(text_value, str) or not 1 <= len(text_value.strip()) <= 12000:
            raise ContextError('INVALID_SOURCE_TEXT')
        from .workbench_evidence import KIND, resolve
        with self.plan_transaction() as c:
            self._family(c, family)
            row = c.execute(select(sources).where(sources.c.family_id == family, sources.c.id == source_id,
                sources.c.kind == KIND, sources.c.deleted.is_(False), sources.c.revision == revision)).mappings().first()
            if not row or not resolve(c, row, usable=False):
                raise ContextError('SOURCE_REVISION_CONFLICT')
            invalidated.update(self._invalidate(c, family, source_id))
            changed = dict(row, data=dict(row['data'], corrected_text=text_value), revision=revision+1, recorded_at=now())
            c.execute(update(sources).where(sources.c.id == source_id).values(**changed))
            self._bump(c, family)
            return resolve(c, changed, usable=False)

    def claim_job(self,family=None):
        with self.transaction(write=True) as c:
            timestamp=now()
            running = jobs.alias('running_compile')
            same_scope = select(running.c.id).where(running.c.family_id == jobs.c.family_id,
                running.c.scope == jobs.c.scope, running.c.id != jobs.c.id, running.c.status == 'RUNNING')
            eligible = or_(
                and_(jobs.c.status.in_(('PENDING', 'RETRY')), jobs.c.available_at <= timestamp,
                     ~same_scope.exists()),
                and_(jobs.c.status == 'RUNNING', jobs.c.lease_until < timestamp,
                     ~same_scope.where(running.c.lease_until >= timestamp).exists()))
            query=select(jobs).where(eligible)
            if family is not None:query=query.where(jobs.c.family_id==family)
            candidate = c.execute(query.order_by(jobs.c.available_at, jobs.c.id).limit(1)).mappings().first()
            if not candidate: return None
            # Enqueue, publication and lease acquisition all lock the family first.
            state = self._family(c, candidate['family_id'], consent=False)
            if not state['consent']: return None
            row = c.execute(query.where(jobs.c.id == candidate['id']).with_for_update()).mappings().first()
            if not row: return None
            token=uuid4().hex
            c.execute(update(jobs).where(jobs.c.id==row['id']).values(status='RUNNING',attempts=row['attempts']+1,
                lease_token=token,lease_until=(datetime.now(timezone.utc)+timedelta(seconds=90)).isoformat(),input_version=state['version']))
            return dict(row,lease_token=token,input_version=state['version'],attempts=row['attempts']+1)

    @staticmethod
    def _compiler_lease(c, job):
        return c.execute(select(jobs.c.id).where(jobs.c.id == job['id'],
            jobs.c.family_id == job['family_id'], jobs.c.lease_token == job['lease_token'],
            jobs.c.status == 'RUNNING')).scalar_one_or_none()

    def compiler_input(self, job):
        with self.plan_transaction() as c:
            state = self._family(c, job['family_id'])
            if not self._compiler_lease(c, job):
                raise ContextError('COMPILER_LEASE_CHANGED')
            inputs = self.job_input(job)
            # A diagnostic can explicitly queue a live session. Its incoming
            # turns intentionally do not advance the family version.
            live = job['scope'].startswith('session:') and c.scalar(select(sessions.c.status).where(
                sessions.c.family_id == job['family_id'], sessions.c.id == job['scope'][8:])) == 'LIVE'
            basis = dict(version=state['version'], consent_version=state['consent_version'],
                         digest=_compiler_input_digest(inputs), live=live)
            return inputs, basis

    def resume_jobs(self,family):
        with self.transaction() as c:
            query=update(jobs).where(jobs.c.status=='NOT_CONFIGURED')
            if family is not None:query=query.where(jobs.c.family_id==family)
            c.execute(query.values(status='PENDING',attempts=0,available_at=now(),error=None))

    def job_input(self,job):
        from ..guided_events import parent_memory_command
        from .child_memory import PROFILE, normalized
        from .context_evidence import observed_at, relevance, specific_terms, surrounding_source_ids
        from .evidence import reliable_source
        from .vault_context import parent_document, vault_excerpt
        family=job['family_id']
        data=self.listing(family,limit=1000)
        scope=job['scope']
        session_scope=scope.startswith('session:')
        with self.transaction() as c:
            self._family(c,family)
            current=(c.execute(select(sessions).where(sessions.c.family_id==family,
                sessions.c.id==scope[8:])).mappings().one() if session_scope else None)
            query=select(sources).where(sources.c.family_id==family,sources.c.deleted.is_(False),
                                        sources.c.kind!='WORKBENCH_MESSAGE')
            query=query.where(sources.c.session_id==scope[8:] if session_scope else sources.c.id==scope[7:])
            selected=[dict(r) for r in c.execute(query.order_by(sources.c.occurred_at)).mappings()]
            selected=[r for r in selected if not parent_memory_command(r['data'])
                      and not r['data'].get('review_section') and r['data'].get('decision')!='DISMISS']
            highlighted=set()
            if current:
                marks=c.execute(select(sources.c.data).where(sources.c.family_id==family,
                    sources.c.subject_id==current['child_id'],sources.c.kind=='PARENT_NOTE',
                    sources.c.deleted.is_(False),sources.c.data['from_session'].as_string()==current['id'],
                    sources.c.data['memory_kind'].as_string()=='HIGHLIGHT')).scalars()
                for mark in marks:
                    target=(mark.get('source_refs') or [None])[0]
                    if target:
                        highlighted.add((target['source_id'],target['revision']))
            parents={p['id'] for p in data['people'] if p['kind']=='PARENT'}
            scope_ids=({current['parent_id'],current['child_id']} if current else
                       parents | {s['subject_id'] for s in selected})
            child_ids=scope_ids - parents - {None}
            history=select(sessions).where(sessions.c.family_id==family,sessions.c.status=='ENDED')
            if current:
                history=history.where(sessions.c.child_id==current['child_id'],
                    sessions.c.parent_id==current['parent_id'],sessions.c.created_at<current['created_at'])
            else:
                history=history.where(sessions.c.child_id.in_(scope_ids - parents - {None}))
            prior_sessions={row['id']:row for row in c.execute(history).mappings()}
        scope_ids.discard(None)
        current_ids={s['id'] for s in selected}
        def in_scope(source):
            if (source['data'].get('memory_kind')=='HIGHLIGHT' or source['data'].get('review_section') or parent_memory_command(source['data'])
                    or source['data'].get('decision')=='DISMISS'):
                return False
            if source['id'] in current_ids:
                return True
            if source['subject_id'] not in scope_ids:
                return False
            sid=source['session_id']
            if not sid:
                return source['kind']!='TRANSCRIPT'
            prior=prior_sessions.get(sid)
            if not prior:
                return False
            if source['kind']!='TRANSCRIPT':
                return True
            role=source['data'].get('speaker')
            return ((role=='PARENT' and source['subject_id']==prior['parent_id']) or
                    (role=='CHILD' and source['subject_id']==prior['child_id']))

        scoped={s['id']:s for s in data['sources'] if in_scope(s)}
        scoped.update((s['id'],s) for s in selected)
        # Check exclusions before filling the 36 available slots. Read immutable batches so
        # stale revisions and hidden notebook entries cannot crowd out eligible older rows.
        as_of = datetime.now(timezone.utc)
        profiles = []
        with self.transaction() as c:
            edits = c.execute(select(sources.c.subject_id, sources.c.data).where(
                sources.c.family_id == family, sources.c.subject_id.in_(child_ids),
                sources.c.deleted.is_(False), sources.c.data['origin'].as_string() == 'FAMILY_NOTEBOOK',
                sources.c.data['replaces'].as_string().is_not(None)))
            hidden = {(child, *meta['replaces']) for child, meta in edits if meta.get('replaces')}
            query = select(claims).where(claims.c.family_id == family, claims.c.subject_id.in_(child_ids),
                claims.c.kind.in_(PROFILE), claims.c.active.is_(True)).order_by(claims.c.recorded_at.desc(), claims.c.id)
            with c.execute(query.execution_options(yield_per=36)) as cursor:
                for rows in cursor.mappings().partitions(36):
                    batch = [dict(row) for row in rows if row['source_refs']
                        and (not row['valid_from'] or _effective_time(row['valid_from']) <= as_of)
                        and (not row['valid_to'] or _effective_time(row['valid_to']) > as_of)
                        and (row['subject_id'], row['kind'], normalized(row['text'])) not in hidden]
                    if not batch:
                        continue
                    replacements = select(links.c.to_id, claims.c.valid_from).join(
                        claims, claims.c.id == links.c.from_id).where(links.c.family_id == family,
                        claims.c.family_id == family, claims.c.active.is_(True), links.c.active.is_(True),
                        links.c.relation == 'SUPERSEDES', links.c.to_id.in_([r['id'] for r in batch]))
                    superseded = {old for old, start in c.execute(replacements) if start and _effective_time(start) <= as_of}
                    batch = [row for row in batch if row['id'] not in superseded]
                    missing = {r['source_id'] for row in batch for r in row['source_refs']} - scoped.keys()
                    fetched = {}
                    if missing:
                        for row in c.execute(select(sources).where(sources.c.family_id == family,
                                sources.c.deleted.is_(False), sources.c.id.in_(missing))).mappings():
                            if in_scope(row):
                                fetched[row['id']] = dict(row)
                    evidence = scoped | fetched
                    for row in batch:
                        refs = row['source_refs']
                        if not all((source := evidence.get(r['source_id'])) and source['revision'] == r['revision']
                                   and reliable_source(source) for r in refs):
                            continue
                        profiles.append(row)
                        for r in refs:
                            sid = r['source_id']
                            if sid in fetched and sid not in scoped:
                                scoped[sid] = fetched[sid]
                                data['sources'].append(fetched[sid])
                        if len(profiles) == 36:
                            break
                    if len(profiles) == 36:
                        break
        profile_sources={r['source_id'] for claim in profiles for r in claim['source_refs']}
        terms=specific_terms(' '.join(s['text'] for s in selected))
        if current:
            terms.update(specific_terms(current['topic']))
        scores={sid:relevance(terms,specific_terms(row['text'])) for sid,row in scoped.items()}
        bound={r['source_id'] for e in data['entities'] if current and e['id']==current['id']
               for r in e['source_refs'] if r['source_id'] in scoped
               and scoped[r['source_id']]['revision']==r['revision']}
        matched=bound | {sid for sid,score in scores.items() if score and sid not in current_ids}
        related=matched | surrounding_source_ids(data['sources'],matched,set(scoped)-current_ids)
        related.update(profile_sources)
        related.update(sid for sid,row in scoped.items() if row['kind']=='PHILOSOPHY' or
                       (not current and not row['session_id'] and not parent_document(row)))
        scoped={sid:row for sid,row in scoped.items() if sid in related or sid in current_ids}
        def scoped_refs(row):
            return all(r['source_id'] in scoped and scoped[r['source_id']]['revision']==r['revision']
                       for r in row['source_refs'])

        context=(profiles+[r for r in data['claims'] if r['subject_id'] in scope_ids and r['active']
            and not (r['subject_id'] in child_ids and r['kind'] in PROFILE) and scoped_refs(r)])[:36]
        required={r['source_id'] for claim in context for r in claim['source_refs']}
        candidates=[s for s in scoped.values() if s['id'] not in current_ids]
        candidates.sort(key=lambda s:(s['id'] in profile_sources,s['id'] in bound,s['id'] in required,scores[s['id']],observed_at(s) or ''),
                        reverse=True)
        def compact(s):
            keep=('speaker','transcript_status','transcript_version','input_kind','asr_confidence','source','asr_quality','origin','basis','date_unknown',
                  'role_source','evidence_policy','word_timings','capture','memory_kind')
            return {**{k:s[k] for k in ('id','kind','text','subject_id','session_id','revision','recorded_at')},
                    'occurred_at':observed_at(s),
                    'data':{**{k:s['data'][k] for k in keep if k in s['data']},
                            **({'parent_highlighted':True} if (s['id'],s['revision']) in highlighted else {})}}
        reference=[];remaining=14000
        for source in candidates[:40]:
            item = compact(source)
            if parent_document(source) and source['kind']!='PHILOSOPHY' and source['id'] not in bound:
                item['text'] = vault_excerpt(source['text'],terms) if terms else ''
            if item['text'] and len(item['text'])<=remaining:
                reference.append(item)
                remaining-=len(item['text'])
        people=[p for p in data['people'] if p['id'] in scope_ids]
        related_sessions={s['session_id'] for s in reference}
        selected_entities=[e for e in data['entities'] if e['subject_id'] in scope_ids and scoped_refs(e)
                           and (e['kind']!='SESSION' or e['id'] in related_sessions or
                                (current and e['id']==current['id']))][:120]
        selected_entities.extend(p for p in people if p not in selected_entities)
        allowed_ids=current_ids|{s['id'] for s in reference}|{e['id'] for e in selected_entities}
        active_ids=current_ids | ({current['id']} if current else set())
        return dict(family_version=data['version'],sources=[compact(s) for s in selected],reference_sources=reference,
            people=people,entities=selected_entities,existing_claims=[claim for claim in context
                if all(r['source_id'] in allowed_ids for r in claim['source_refs'])],
            existing_links=[r for r in data['links'] if scoped_refs(r) and
                            {r['from_id'],r['to_id']}.issubset(allowed_ids) and
                            {r['from_id'],r['to_id']} & active_ids][:60])

    @staticmethod
    def _waiting_compiles(job):
        return (jobs.c.family_id == job['family_id'], jobs.c.scope == job['scope'], jobs.c.id != job['id'],
                jobs.c.status.in_(('PENDING', 'RETRY', 'NOT_CONFIGURED')))

    def fail_job(self,job,code,mode):
        with self.transaction(write=True) as c:
            self._family(c, job['family_id'], consent=False)
            if not self._compiler_lease(c, job):
                return
            if code=='COMPILER_INPUT_CHANGED':
                if c.scalar(select(jobs.c.id).where(*self._waiting_compiles(job)).limit(1)):
                    c.execute(update(jobs).where(jobs.c.id==job['id']).values(
                        status='MERGED', error=code, mode=mode, lease_until=None, lease_token=None))
                    return
                c.execute(update(jobs).where(jobs.c.id==job['id'],jobs.c.lease_token==job['lease_token']).values(
                    status='PENDING',attempts=0,error=code,mode=mode,available_at=now(),lease_until=None,lease_token=None))
                return
            status='NOT_CONFIGURED' if code=='COMPILER_NOT_CONFIGURED' else 'FAILED' if job['attempts']>=3 else 'RETRY'
            c.execute(update(jobs).where(jobs.c.id==job['id'],jobs.c.lease_token==job['lease_token']).values(
                status=status,error=code,mode=mode,available_at=(datetime.now(timezone.utc)+timedelta(seconds=2**job['attempts'])).isoformat(),
                lease_until=None,lease_token=None))

    def publish(self,job,output,mode,*,basis=None):
        with self.plan_transaction() as c:
            state=self._family(c,job['family_id'])
            if not self._compiler_lease(c, job): raise ContextError('COMPILER_LEASE_CHANGED')
            revalidated = False
            if basis is None:
                if state['version'] != job['input_version']: raise ContextError('COMPILER_INPUT_CHANGED')
            else:
                if state['consent_version'] != basis['consent_version']:
                    raise ContextError('COMPILER_INPUT_CHANGED')
                revalidated = basis['live'] or state['version'] != basis['version']
                if revalidated and _compiler_input_digest(self.job_input(job)) != basis['digest']:
                    raise ContextError('COMPILER_INPUT_CHANGED')
                c.execute(update(jobs).where(*self._waiting_compiles(job)).values(
                    status='MERGED', mode=mode, error=None, lease_until=None, lease_token=None))
            family=job['family_id']
            if output.get('preserve_previous'):
                c.execute(update(jobs).where(jobs.c.id == job['id']).values(status='NO_CHANGE',
                    mode=mode, error='UNKNOWN_SUPERSESSION_ONLY', lease_token=None, lease_until=None))
                return 'NO_CHANGE'
            prior_ids=select(jobs.c.id).where(jobs.c.family_id==family,jobs.c.scope==job['scope'])
            old_claims=select(claims.c.id).where(claims.c.family_id==family,claims.c.origin_job.in_(prior_ids))
            c.execute(delete(claim_topics).where(claim_topics.c.family_id==family,claim_topics.c.claim_id.in_(old_claims)))
            for table in (claims,links,entities):
                c.execute(update(table).where(table.c.family_id==family,table.c.origin_job.in_(prior_ids)).values(active=False))
            published_claims=[]
            for table,key in ((entities,'entities'),(claims,'claims'),(links,'links')):
                for idx,item in enumerate(output[key]):
                    values=dict(item,family_id=family,origin_job=job['id'],active=True)
                    values.setdefault('id',stable(job['id'],key,str(idx)))
                    if table is claims:
                        tags={k:values.pop(k,[]) for k in ('topics','aliases')}
                        c.execute(delete(claim_topics).where(claim_topics.c.family_id==family,claim_topics.c.claim_id==values['id']))
                        if any(tags.values()):
                            c.execute(claim_topics.insert().values(claim_id=values['id'],family_id=family,**tags))
                    c.execute(delete(table).where(table.c.id==values['id'],table.c.family_id==family))
                    c.execute(table.insert().values(**values))
                    if table is claims:published_claims.append(values)
            for cid in output.get('supersedes',[]):
                old=c.execute(select(claims).where(claims.c.id==cid,claims.c.family_id==family)).mappings().first()
                if old:
                    replacement = supersession_replacement(old, published_claims)
                    if replacement is not None:
                        lineage={r['source_id']:r for r in [*old['source_refs'],*replacement['source_refs']]}
                        c.execute(links.insert().values(id=stable(job['id'],'supersession',cid),family_id=family,
                            from_id=replacement['id'],to_id=cid,relation='SUPERSEDES',basis='EXPLICIT',
                            source_refs=list(lineage.values()),active=True,origin_job=job['id']))
            c.execute(update(jobs).where(jobs.c.id==job['id']).values(status='DONE',mode=mode,error=None,lease_token=None,lease_until=None))
            if job['scope'].startswith('session:'):
                from .retention import stage_digest
                stage_digest(c,family,job['scope'][8:])
            self._bump(c,family)
            # Materialize after compilation so the family has a notebook even
            # before anyone opens its screen. No file access or network workers.
            from .child_memory import notebook_files,store_notebook_files
            listing=self.listing(family,limit=10000)
            language=self.language(family)
            for person in listing['people']:
                if person['kind']=='CHILD':
                    store_notebook_files(c,family,person['id'],notebook_files(listing,person['id'],language))
            return 'PUBLISHED_AFTER_REVALIDATION' if revalidated else 'PUBLISHED'

    def close(self): self.engine.dispose()
