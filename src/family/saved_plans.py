"""Only a parent's explicitly saved selection is durable; candidate edits remain drafts."""
from contextlib import nullcontext
from copy import deepcopy
import re
from uuid import uuid4

from sqlalchemy import select, update

from .inquiry import valid_plan_sources, valid_sources
from .evidence import distinct_source_refs, reliable_source
from .models import saved_plans
from .plan_edit_scope import focused_edit
from .repository import ContextError, now, ref, stable
from ..session_preparation import opening_guide
from ..session_starters import planning_options
from ..inquiry_routes import prepared_route_choice, with_inquiry_routes


def saved_selector(value):
    if not isinstance(value, dict) or not isinstance(value.get('id'), str):
        return None
    if not value['id'].startswith('SP_'):
        return None
    match = re.fullmatch(r'SP_([a-f0-9]{32})_([1-9][0-9]{0,8})', value['id'])
    if set(value) != {'id'} or not match:
        raise ContextError('Choose a saved version of this plan.')
    return match[1], int(match[2])


def _fields(payload, required, optional=()):
    if not set(required) <= payload.keys() or payload.keys() - set(required) - set(optional):
        raise ContextError('Choose a plan and its child in your family space.')


def _selection(value):
    if not isinstance(value, dict) or not isinstance(value.get('id'), str) or not value['id']:
        raise ContextError('Choose a session plan by ID.')
    if (value.keys() - {'id', 'approach', 'setting'} or
            any(not isinstance(item, str) for item in value.values())):
        raise ContextError('Choose a server-owned plan.')
    return value['id']


def _present(row):
    brief = with_inquiry_routes(deepcopy(row['brief']))
    identity = dict(id=row['id'], version=row['version'], starter_id=row['starter_id'],
                    content_revision=brief['content_revision'])
    key = f"SP_{row['id']}_{row['version']}"
    brief.update(starter_id=key, saved_plan=identity)
    return dict(id=key, plan_id=row['id'], version=row['version'], child_id=row['child_id'],
                title=brief['title'], opening=(opening_guide(brief) or {}).get('opening', ''),
                session_guide=brief.get('session_guide'), source_refs=deepcopy(row['source_refs']),
                updated_at=row['updated_at'], brief=brief)


def _reviewed_version(payload):
    if 'route_version' not in payload:
        return None
    version = payload['route_version']
    if not isinstance(version, str) or not re.fullmatch('[0-9a-f]{64}', version):
        raise ContextError('Choose the current prepared paths before saving.')
    return version


def _pin_routes(brief, version):
    prepared = prepared_route_choice(brief, brief.get('prepared_investigations'))
    if prepared.get('route_version') != version:
        raise ContextError('The prepared paths have changed. Open this plan again.')
    return dict(brief, inquiry_routes=prepared['inquiry_routes'], inquiry_route_source='PREPARATION',
                content_revision=version[:16], plan_preparation=dict(brief['plan_preparation'], route_version=version))


class SavedPlans:
    def __init__(self, service):
        self.service = service
        self.repo = service.repo
        self.family = service.family_id

    def _scope(self, connection, child):
        if not isinstance(child, str) or not 1 <= len(child) <= 100:
            raise ContextError('Choose the child for this plan.')
        self.repo._family(connection, self.family)
        self.repo._person(connection, self.family, child, 'CHILD')
        return (saved_plans.c.family_id == self.family, saved_plans.c.child_id == child)

    def _row(self, connection, child, plan_id, version=None):
        scope = self._scope(connection, child)
        row = connection.execute(select(saved_plans).where(*scope, saved_plans.c.id == plan_id)).mappings().first()
        if not row or not valid_plan_sources(connection, self.family, child, row['source_refs'],
                                              row['brief'].get('workbench_ref')):
            raise ContextError('This saved plan is unavailable. Its family evidence may have changed.')
        if version is not None and (type(version) is not int or version != row['version']):
            raise ContextError('The plan has a newer version. Open it again before continuing.')
        return row

    def listing(self, payload):
        _fields(payload, ('child_id',))
        with self.repo.transaction() as connection:
            scope = self._scope(connection, payload['child_id'])
            rows = connection.execute(select(saved_plans).where(*scope, saved_plans.c.session_id.is_(None))
                                      .order_by(saved_plans.c.updated_at.desc(), saved_plans.c.id)).mappings()
            return dict(plans=[_present(row) for row in rows if valid_plan_sources(connection, self.family,
                payload['child_id'], row['source_refs'], row['brief'].get('workbench_ref'))])

    def open(self, payload):
        _fields(payload, ('child_id','plan_id','version'))
        if type(payload['version']) is not int or not isinstance(payload['plan_id'], str):
            raise ContextError('Choose a saved version of this plan.')
        with self.repo.transaction() as connection:
            row = self._row(connection, payload['child_id'], payload['plan_id'], payload['version'])
            return dict(plan=_present(row))

    def preview(self, payload):
        _fields(payload, ('child_id','starter'), ('catalog_revision',))
        child, selector = payload['child_id'], payload['starter']
        _selection(selector)
        with self.repo.transaction() as connection:
            saved = saved_selector(selector)
            if saved:
                return dict(brief=_present(self._row(connection, child, *saved))['brief'])
            self._scope(connection, child)
            brief = self.service.rehearsal.prepare_starter(selector, child_id=child)
            if 'catalog_revision' in payload:
                brief = self.service.rehearsal.session_starters.pin_catalog_edition(
                    brief, payload['catalog_revision'], child)
            return dict(brief=brief)

    def resolve(self, selection, child):
        plan_id, version = saved_selector(selection)
        plan = self.open(dict(child_id=child, plan_id=plan_id, version=version))['plan']
        return plan['brief'], dict(child_id=child, source_refs=plan['source_refs'])

    def preparation(self, payload):
        """Read preparation for the exact plan under the normal evidence guard."""
        brief = self.preview(payload)['brief']
        if brief.get('prepared_investigations'):
            material = brief['prepared_investigations']
            return dict(status='READY', directions=material, **prepared_route_choice(brief, material))
        app = self.service.rehearsal
        record = app.selected_preparation
        if not record or record['target_child_id'] != payload['child_id'] or app.phase == 'live':
            return dict(status='NOT_REQUESTED')
        chosen = record['brief']
        starter = brief.get('saved_plan', {}).get('starter_id') or brief.get('starter_id')
        chosen_starter = chosen.get('saved_plan', {}).get('starter_id') or chosen.get('starter_id')
        if (starter != chosen_starter or chosen.get('content_revision') != brief.get('content_revision')
                or (not brief.get('saved_plan') and chosen != brief)):
            return dict(status='NOT_REQUESTED')
        if record['is_current'] and not record['is_current']():
            return dict(status='DISCARDED')
        status = app.session_preparer.status(record['token'])['status']
        material = app.session_preparer.result(record['token'])
        return dict(status=status, directions=material, **prepared_route_choice(brief, material))

    def from_source(self, payload):
        _fields(payload, ('child_id', 'record_id', 'revision'))
        child = payload['child_id']
        companion = self.service.companion
        if not companion or child != companion.child_id or type(payload['revision']) is not int:
            raise ContextError('Choose a record for the child in this plan.')
        self.repo.person(self.family, child, 'CHILD')
        source = self.service.read_source(payload)
        if source['session_id']:
            session = self.repo.session(self.family, source['session_id'])
            if session['child_id'] != child or session['status'] != 'ENDED':
                raise ContextError('Choose a record from a finished conversation with this child.')
        if source['subject_id'] and source['subject_id'] != child:
            self.repo.person(self.family, source['subject_id'], 'PARENT')
        if source['kind'] == 'WORKBENCH_MESSAGE':
            from .workbench_evidence import reference
            from ..session_starters import continuation_identity
            if source['subject_id'] != child or 'corrected_text' in source['data']:
                raise ContextError('Choose a current workbench message from this child.')
            choice = self.service.rehearsal.session_starters.recommend_workbench(child,
                continuation_identity(child, [ref(source)]), reference(source), source['data']['project_title'],
                language=self.service.language, returning=True)
            self.service.rehearsal.prepare_starter({'id':choice['id']}, child_id=child)
            return dict(choice=dict(id=choice['id'], title=choice['title'], opening=choice['opening'], child_id=child))
        if not reliable_source(source):
            raise ContextError('Correct this transcript before using it in a plan.')
        result = self.service.rehearsal.session_starters.recommend_continuation(
            dict(text=source['text'], source_refs=[ref(source)]), child,
            language=self.service.language, include_source_context=True,
            child_age=self.repo.child_age(self.family, child))
        return dict(choice=dict(result['item'], opening=result['brief']['opening'], child_id=child))

    def save(self, payload, *, recording=None, connection=None):
        _fields(payload, ('child_id','starter'), ('plan_id','expected_version','route_version'))
        child, selector = payload['child_id'], payload['starter']
        reviewed_version = _reviewed_version(payload)
        if (('plan_id' in payload) != ('expected_version' in payload)
                or ('plan_id' in payload and (not isinstance(payload['plan_id'], str)
                    or type(payload['expected_version']) is not int or payload['expected_version'] < 1))):
            raise ContextError('Choose the current saved version before applying an edit.')
        app = self.service.rehearsal
        key = _selection(selector)
        with (nullcontext(connection) if connection is not None else self.repo.plan_transaction()) as connection:
            scope = self._scope(connection, child)
            saved = saved_selector(selector)
            if saved:
                row = self._row(connection, child, *saved)
                if reviewed_version and (row['brief'].get('plan_preparation') or {}).get('route_version') != reviewed_version:
                    raise ContextError('The prepared paths have changed. Open this plan again.')
                if ('plan_id' in payload and (payload['plan_id'],payload['expected_version']) != saved):
                    raise ContextError('Choose the plan you opened for editing.')
                return dict(plan=_present(row))
            brief = app.prepare_starter(selector, child_id=child)
            refs = (app.session_starters.dependencies.get(key) or {}).get('source_refs', [])
            if recording:
                brief, prepared_refs = recording.reviewed_preparation(selector, child, brief)
            else:
                brief, prepared_refs = app.reviewed_preparation(brief, child)
            if reviewed_version:
                brief = _pin_routes(brief, reviewed_version)
            refs = distinct_source_refs([*refs, *prepared_refs])
            if not valid_plan_sources(connection, self.family, child, refs, brief.get('workbench_ref')):
                raise ContextError('The family records used for this plan have changed.')
            values = dict(starter_id=key, brief=brief, source_refs=refs, updated_at=now())
            if 'plan_id' in payload:
                row = self._row(connection, child, payload['plan_id'])
                if row['session_id']:
                    raise ContextError('This plan has already started.')
                if row['version'] != payload['expected_version']:
                    if row['version'] == payload['expected_version'] + 1 and key == row['starter_id']:
                        return dict(plan=_present(row))  # Retry of the same committed edit.
                    raise ContextError('The plan has a newer version. Open it again before continuing.')
                plan_id = row['id']
                if key != row['starter_id']:
                    expected = (row['id'], row['version'])
                    lineage = (app.session_starters.dependencies.get(key) or {}).get('edited_plan')
                    if lineage != expected:
                        raise ContextError('Apply an edit made to this saved plan.')
                    connection.execute(update(saved_plans).where(saved_plans.c.id == plan_id)
                                       .values(**values, version=row['version'] + 1))
            else:
                if (app.session_starters.dependencies.get(key) or {}).get('edited_plan'):
                    raise ContextError('Apply this edit to the saved plan you opened.')
                # Multiple saves of a pending choice share one plan. The family
                # can choose the same activity again after the earlier session.
                origin = (stable(key, brief['approach'], brief['setting'])
                          if brief.get('conundrum_id') else key)
                pending = connection.execute(select(saved_plans.c.id).where(*scope,
                    saved_plans.c.created_from == origin, saved_plans.c.session_id.is_(None))).scalar_one_or_none()
                plan_id = pending or uuid4().hex
                if not pending:
                    connection.execute(saved_plans.insert().values(id=plan_id, family_id=self.family,
                                       child_id=child, created_from=origin, version=1, session_id=None, **values))
            committed = self._row(connection, child, plan_id)
            if (committed['brief'].get('plan_preparation') or {}).get('route_version') != (
                    brief.get('plan_preparation') or {}).get('route_version'):
                raise ContextError('A different version of these paths was saved. Open the saved plan first.')
            plan = _present(committed)
            self.service.planning_dialogue.saved(connection, child, key, plan)
            return dict(plan=plan)

    def revise(self, payload, *, provider_window=nullcontext, planning_dialogue=None,
               planning_scope=None, planning_budget=None, planning_current=None, planning_material=None,
               allow_field_edit=True):
        _fields(payload, ('child_id','starter','text','request_id'), ('planning','route_version','opening'))
        child, selection = payload['child_id'], payload['starter']
        self.repo.person(self.family, child, 'CHILD')
        key = _selection(selection)
        app = self.service.rehearsal
        prior = app.prepare_starter(selection, child_id=child)
        if not prior:
            raise ContextError('Choose the plan you want to edit.')
        saved = saved_selector(selection)
        if saved:
            with self.repo.transaction() as connection:
                if self._row(connection, child, *saved)['session_id']:
                    raise ContextError('This plan has already started.')
        edit = payload['text']
        language = self.service.language
        age = self.repo.child_age(self.family, child)
        preferences = planning_options(payload.get('planning', {}))
        pinned, pinned_refs = None, []
        version = _reviewed_version(payload)
        if version:
            prepared, pinned_refs = app.reviewed_preparation(prior, child)
            pinned = _pin_routes(prepared, version)
        opening = payload.get('opening')
        if 'opening' in payload and (not isinstance(opening,str) or not 1 <= len(opening.strip()) <= 600
                or not isinstance(edit,str) or edit.strip() or 'difficulty' in preferences):
            raise ContextError('Enter the exact new opening separately from a request to rewrite the plan.')
        if opening:
            opening = opening.strip()
        if isinstance(edit, str) and not edit.strip() and (opening or preferences) and 'difficulty' not in preferences:
            recording = getattr(self.service.companion, 'recording', None)
            if app.phase == 'live' or recording is not None and recording.phase == 'live':
                raise ContextError('Finish this session before editing its plan.')
            if not isinstance(payload['request_id'], str) or not 8 <= len(payload['request_id']) <= 80:
                raise ContextError('Provide a request ID for this edit.')
            existing = dict(prior.get('plan_preferences') or {})
            if pinned is None and (not opening or opening == (opening_guide(prior) or {}).get('opening')) and all(
                    existing.get(field) == value for field,value in preferences.items()):
                return dict(choices=[self._choice(key, prior)])
            change = app.session_starters.review_draft(prior, selection, child, weights=preferences.get('coaching_weights'),
                minutes=preferences.get('minutes'), opening=opening, reviewed=pinned, source_refs=pinned_refs)
            self.service.planning_dialogue.direct_edit(child, selection, change)
            return dict(choices=[self._choice(change['starter_id'], change)])
        request = dict(prompt=edit, request_id=payload['request_id'])
        seed = app.session_starters._text(request)
        def live():
            recording = getattr(self.service.companion, 'recording', None)
            return app.phase == 'live' or (recording is not None and recording.phase == 'live')
        def current():
            if planning_current and not planning_current():
                return False
            if pinned_refs:
                with self.repo.transaction() as conn:
                    if not valid_sources(conn, self.family, pinned_refs):
                        return False
            return (self.repo.status(self.family)['consent'] and not live() and self.service.language == language
                    and self.repo.child_age(self.family, child) == age
                    and app.prepare_starter(selection, child_id=child) == prior)
        reviewed = (app.session_starters.review_draft(prior, selection, child, reviewed=pinned, source_refs=pinned_refs)
                    if pinned is not None else prior)
        field_edit = allow_field_edit and not preferences and focused_edit(seed, reviewed)
        context = () if field_edit else self.service._starter_context(child, seed)
        if reviewed.get('workbench_ref') and not field_edit:
            work_ref = reviewed['workbench_ref']
            original = self.service.read_source(dict(record_id=work_ref['source_id'], revision=work_ref['revision'], child_id=child))
            context = [dict(record_kind='WORKBENCH_MESSAGE', text=original['text'][:600],
                basis='SOURCE_STATEMENT', source_refs=[ref(original)]), *context][:3]
        if field_edit and not planning_scope:
            planning_scope, planning_budget = self.family, self.service.planning_budget
        result = app.session_starters.generate(request, child_id=child, active=live(),
                context=context, previous_invitation=dict(id=reviewed.get('starter_id') or key, **reviewed),
                provider_window=provider_window, request_current=current, targeted_edit=True, language=language,
                child_age=age, preferences=preferences, require_guide=bool(planning_scope or preferences or prior.get('session_guide')),
                allow_field_edit=bool(field_edit),
                **(dict(planning_dialogue=planning_dialogue, planning_scope=planning_scope,
                        planning_budget=planning_budget, planning_material=planning_material) if planning_scope else {}))
        if not current():
            raise ContextError('The plan changed while its edit was being prepared.')
        choices = []
        for candidate in result['candidates']:
            sid = candidate['item']['id']
            brief = app.prepare_starter({'id': sid}, child_id=child)
            with app.session_starters.lock:
                # Child/source bindings are generated on the server, never supplied by a client.
                app.session_starters.dependencies[sid]['plan_edit_draft'] = True
            choices.append(self._choice(sid, brief))
        return dict(choices=choices)

    @staticmethod
    def _choice(sid, brief):
        return dict(id=sid, title=brief['title'], opening=(opening_guide(brief) or {}).get('opening',''),
                    session_guide=brief.get('session_guide'), brief=brief)

    def start(self, app, payload, saved):
        child = payload.get('child_id')
        previous_engine = app.engine
        try:
            with self.repo.plan_transaction() as connection:
                row = self._row(connection, child, *saved)
                if row['session_id']:
                    if (payload.get('adult_script_consent') is True and app.phase == 'live'
                            and (app.input_kind != 'ADULT_AUDIO' or payload.get('child_assent') is True)
                            and app.engine and app.engine.state.session_id == row['session_id']
                            and app.input_kind == payload.get('input_kind','SYNTHETIC_TEXT')):
                        return app.repeat_plan_start()
                    raise ContextError('This plan has already started. Check your family history.')
                result = app._begin_context(payload)
                connection.execute(update(saved_plans).where(saved_plans.c.id == row['id'])
                                   .values(session_id=result['session_id']))
                return result
        except Exception:
            if app.engine is not None and app.engine is not previous_engine:
                app.forget()
            raise
