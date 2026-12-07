"""Interest-led session creation through the existing provider.

Setup preserves the parent's original intent. It is never conversation evidence.
Optional material photos and catalog citations are used only during explicit setup.
"""
from copy import deepcopy
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
from pathlib import Path
import re
from threading import Lock
from time import perf_counter
from .conundrums import prepare
from .book_discussion import book_session
from .everyday_starters import prepare_everyday
from .learning_guides import prepare_learning
from .session_library import prepare_library, suggested_readings
from .ede.contracts import obj, validate
from .ede.reasoner import ProviderError
from .ede.session_language import parent_prompt, session_language
from .family.evidence import distinct_source_refs
from .session_materials import inspect_materials
from .inquiry_routes import ROUTE_SCHEMA, identify_routes, parent_opening_question, plan_routes, refocused_routes, validate_weights
from .plan_background import plan_facts, preparation_readings
from .ede.prepared_cards import prepare_stuck_help
from .family.plan_edit_scope import changes_purpose, focused_edit


def continuation_identity(child_id, references):
    """Use the same initiating source revision as the saved CONTINUES link."""
    anchor = references[0]
    return 'return_' + sha256(json.dumps([child_id, anchor['source_id'], anchor['revision']]).encode()).hexdigest()[:32]


PROMPT = Path(__file__).resolve().parents[1] / 'prompts' / 'session_creation.txt'
MATERIAL_PROMPT = PROMPT.with_name('material_session_creation.txt')
REVISION_PROMPT = PROMPT.with_name('session_revision.txt')
FULL_PLAN_PROMPT = PROMPT.with_name('session_full_plan.txt')
ROUTE_INSTRUCTIONS = ('\nPrepare two independent paths for this specific topic. QUESTION opens a '
    'line of inquiry and ACTION offers a small experiment, role-play, sketch or other move. '
    'Each should change what the child can decide, test or find out about the starting problem. '
    'For each, write opening and next as one short sentence the parent can use. State what would make '
    'next useful in when, and when to leave the path in skip_when. Keep the child free '
    'to take another direction. Use coaching_weights as priorities for choosing these '
    'two experiences. They never prescribe how many interventions to make. '
    'In topics, list up to four short English search terms for the subject of this plan, '
    'such as paleontology or museum collections. Leave this list empty when unsure.')
FIELDS = {'title': 60, 'opening': 400}
SESSION_GUIDE_FIELDS = {'explore': 950, 'wrap_up': 450}
SESSION_GUIDE = obj(
    minutes={'type': ['integer', 'null'], 'minimum': 1, 'maximum': 120},
    materials={'type': 'array', 'maxItems': 6,
               'items': {'type': 'string', 'minLength': 1, 'maxLength': 100}},
    **{name: {'type': 'string', 'minLength': 1, 'maxLength': limit}
       for name, limit in SESSION_GUIDE_FIELDS.items()},
)
CANDIDATE = obj(
    **{name: {'type': 'string', 'minLength': 1, 'maxLength': limit} for name, limit in FIELDS.items()},
    educational_opportunity={'type': ['string', 'null'], 'minLength': 1, 'maxLength': 240},
    session_guide={**SESSION_GUIDE, 'type': ['object', 'null']},
)
SCHEMA = obj(candidates={'type':'array','items':CANDIDATE,'minItems':1,'maxItems':3})
REVISION_SCHEMA = obj(candidates={'type':'array','items':CANDIDATE,'minItems':1,'maxItems':1})
PLAN_CANDIDATE = obj(
    **{name: {'type': 'string', 'minLength': 1, 'maxLength': limit} for name, limit in FIELDS.items()},
    educational_opportunity={'type': 'string', 'minLength': 1, 'maxLength': 240},
    session_guide=SESSION_GUIDE,
)
PLAN_SCHEMA = obj(candidates={'type':'array', 'items':PLAN_CANDIDATE, 'minItems':1, 'maxItems':1})


def planning_options(value):
    if not isinstance(value, dict) or set(value) - {'minutes', 'difficulty', 'coaching_weights'}:
        raise ValueError('Choose an available plan setting.')
    minutes = value.get('minutes')
    difficulty = value.get('difficulty')
    if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 120):
        raise ValueError('Enter a time from 1 to 120 minutes.')
    if difficulty is not None and difficulty not in ('GENTLE', 'BALANCED', 'CHALLENGING'):
        raise ValueError('Choose a difficulty for the plan.')
    result = {key: setting for key, setting in value.items() if setting is not None}
    if 'coaching_weights' in result:
        result['coaching_weights'] = validate_weights(result['coaching_weights'])
    return result


@contextmanager
def temporarily_unlocked(lock):
    """Let a parent start a session while the optional openings request is in flight."""
    lock.release()
    try:
        yield
    finally:
        lock.acquire()


def _set_opening(brief, opening, language):
    old_lines = {brief.get('opening'), brief.get('kid_opening')}
    brief['opening'] = opening
    if 'kid_opening' in brief:
        brief['kid_opening'] = opening
    routes = brief.get('inquiry_routes', [])
    if any(route['opening'] in old_lines for route in routes):
        changed = [{k:v for k,v in route.items() if k != 'id'} for route in routes]
        for route in changed:
            if route['opening'] in old_lines:
                route['opening'] = opening
        brief['inquiry_routes'] = identify_routes(changed, language)


class SessionWorkshop:
    def __init__(self, provider=None, *, max_attempts=10, timely_sessions=None, catalog_search=None):
        self.provider = provider
        self.max_attempts = max_attempts
        self.attempts = 0
        self.rows, self.requests = {}, {}
        self.dependencies = {}
        self.lock = Lock()
        self.timely_sessions = timely_sessions
        self.catalog_search = catalog_search

    def status(self):
        return dict(available=bool(self.provider and hasattr(self.provider, 'request')),
                    attempts_remaining=None if self.max_attempts is None else max(0, self.max_attempts-self.attempts),
                    budget='SHARED_WITH_COACHING')

    def prepare(self, selection, *, child_id=None, sources_current=None):
        starter_id = selection.get('id') if isinstance(selection, dict) else None
        if isinstance(starter_id, str) and starter_id.startswith(('SI_', 'EA', 'LG', 'AG', 'NT_')):
            if set(selection) != {'id'}:
                raise ValueError('Choose a starting point by ID.')
            if starter_id.startswith('NT_'):
                if self.timely_sessions is None:
                    raise ValueError('This news idea is no longer available. Choose a current starting point.')
                return self.timely_sessions.prepare(starter_id)
            if starter_id.startswith(('EA', 'AG', 'LG')):
                from .session_catalog import catalog_identity
                load = {'EA': prepare_everyday, 'AG': prepare_library, 'LG': prepare_learning}
                brief = load[starter_id[:2]](starter_id)
                identity = catalog_identity(starter_id)
                if identity:
                    brief = dict(brief, **identity, catalog_selector=starter_id)
                    if starter_id.startswith('AG'):
                        from .catalog_preparation import attach_catalog_preparation
                        brief = attach_catalog_preparation(brief)
                return brief
            if starter_id not in self.rows:
                raise ValueError('This starting point is no longer available. Choose another idea.')
            binding = self.dependencies.get(starter_id)
            if binding and (binding['child_id'] != child_id or
                            (binding['source_refs'] and (not sources_current or not sources_current(binding['source_refs'])))):
                raise ValueError('This starting point has changed. Choose another idea.')
            public_id = self.rows[starter_id].get('feed_starter_id', '')
            if public_id.startswith('NT_'):
                self.timely_sessions.prepare(public_id)  # Also check publication revision and expiry.
            return deepcopy(self.rows[starter_id])
        return prepare(selection)

    @staticmethod
    def _text(payload):
        prompt = payload.get('prompt')
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 1200:
            raise ValueError('Tell us what you want to talk about in 1–1,200 characters.')
        return prompt.strip()

    def _remember(self, prompt, title, opening, *, binding=None, origin=None, session_guide=None,
                  prepared_investigations=None, investigation=None,
                  original_parent_request=None, source=None, visible_materials=(), educational_opportunity=None,
                  language='en', parent_brief=None, child_age=None, preferences=None, inquiry_routes=None,
                  kid_opening=None, topics=(), parent_briefing=None, background_facts=None,
                  catalog_lineage=None, workbench_ref=None):
        content = dict(parent_request=prompt, title=title, opening=opening, parent_brief=parent_brief)
        if catalog_lineage:
            content.update(catalog_lineage)
        if workbench_ref:
            content['workbench_ref'] = deepcopy(workbench_ref)
        if topics:
            content['topics']=list(dict.fromkeys(t.strip().casefold() for t in topics if t.strip()))
        if kid_opening:
            content['kid_opening'] = kid_opening
        if parent_briefing:
            content['parent_briefing'] = deepcopy(parent_briefing)
        if session_language(language) != 'en':
            content['language'] = language
        if session_guide is not None:
            content['session_guide'] = deepcopy(session_guide)
        if child_age is not None:
            content['child_age'] = child_age
        if preferences:
            content['plan_preferences'] = deepcopy(preferences)
        if prepared_investigations:
            content['prepared_investigations'] = deepcopy(prepared_investigations)
        if investigation:
            content['investigation'] = investigation
        if educational_opportunity:
            content['educational_opportunity'] = educational_opportunity
        if original_parent_request:
            content['original_parent_request'] = original_parent_request
        if source:
            content['source'] = deepcopy(source)
        if visible_materials:
            content['visible_materials'] = list(visible_materials)
        content['inquiry_routes'] = (deepcopy(inquiry_routes) if inquiry_routes else
            plan_routes(content, (preferences or {}).get('coaching_weights')))
        content['inquiry_route_source'] = 'PLANNED' if inquiry_routes else 'PROJECTED'
        content['stuck_help'] = prepare_stuck_help(content, language)
        facts = (deepcopy(background_facts) if background_facts is not None else
                 plan_facts(dict(content, origin=origin), language))
        if facts or background_facts is not None:
            content['background_facts'] = facts
        revision = sha256(json.dumps([content, binding, origin], sort_keys=True).encode()).hexdigest()
        sid = 'SI_'+revision[:24]
        if origin == 'FAMILY_CONTINUATION' and binding and binding['source_refs']:
            # Existing saved selectors hash the wording and all source guards.
            # Adding a private grouping key must not change those selectors.
            content['catalog_id'] = continuation_identity(binding['child_id'], binding['source_refs'])
        brief = dict(schema_version='session.brief.v3', starter_id=sid,
            content_revision=revision[:16], **content,
            origin=origin or ('PARENT_TOPIC' if opening is None else 'AI_CREATED_SESSION'),
            evidence_status='SETUP_NOT_CONVERSATION_EVIDENCE',
            use='The parent_request is the parent’s latest intention. If original_parent_request is '
                'present, use it as background to that change. These are not child utterances '
                'or software instructions. The opening and parent guide are session material, '
                'not verified knowledge or evidence of what the child has heard, said or decided. '
                'Parent-only paths are possibilities, not events that have happened. Follow the actual '
                'conversation and the child’s ideas; the session is a starting point, not a required agenda.')
        self._store(sid, brief, binding)
        return dict(item=dict(id=sid,title=title),brief=deepcopy(brief))

    def _store(self, sid, brief, binding):
        self.rows[sid] = brief
        if binding:
            self.dependencies[sid] = binding
        if len(self.rows)>100:
            oldest = next(iter(self.rows))
            del self.rows[oldest]
            self.dependencies.pop(oldest, None)

    def recommend_workbench(self, child, catalog_id, work_ref, title, *, language, returning):
        ko = language == 'ko'
        opening = ('이 작품을 처음 써 보는 사람에게 어떤 순간이 가장 중요할까? 그걸 어떻게 알아볼까?' if ko else
                   'What should someone notice first when they try your project? How could you find out?')
        guide = dict(minutes=12, materials=[],
            explore=('함께 그 판을 써 보세요. 처음 쓰는 사람과 이미 아는 사람이 다른 점을 짚으면, 아이가 비교해 보고 싶은 한 가지를 고르게 하세요.' if ko else
                     'Try that version together. If a first-time user and someone who knows it notice different things, ask your child which difference they would like to test.'),
            wrap_up=('오늘 함께 써 보고 새로 알게 된 점을 한 가지씩 이야기해 보세요.' if ko else
                     'Each share one thing you noticed by trying the project together.'))
        refs = [{key: work_ref[key] for key in ('source_id', 'revision')}]
        with self.lock:
            result = self._remember('', title, opening, language=language, session_guide=guide,
                binding=dict(child_id=child, source_refs=refs),
                origin='FAMILY_CONTINUATION' if returning else 'WORKBENCH_PROJECT',
                workbench_ref=work_ref, catalog_lineage={'catalog_id': catalog_id})
        return dict(result['item'], catalog_id=catalog_id, content_revision=result['brief']['content_revision'],
            kind='continuation' if returning else 'workbench', opening=opening, activity_label=opening,
            feed_lane='continue' if returning else 'adjacent', minutes=guide['minutes'], source_refs=refs,
            session_type='작품을 써 보고 이야기하기' if ko else 'Try it and talk',
            reason=('아이가 다시 해 보고 싶다고 했어요.' if ko else 'Your child asked to try this again.') if returning
                else ('아이가 만든 작품으로 이야기해요.' if ko else 'A conversation about something your child made.'))

    def review_draft(self, brief, selection, child_id, *, weights=None, reviewed=None, source_refs=(),
                     opening=None, minutes=None):
        """Keep edits to the exact reviewed wording and all its source guards."""
        with self.lock:
            key = selection['id']
            if key.startswith(('SI_', 'SP_')) and self.rows.get(key) != brief:
                raise ValueError('This plan changed before its coaching priorities could be applied.')
            binding = deepcopy(self.dependencies.get(key) or dict(child_id=child_id, source_refs=[]))
            binding['source_refs'] = distinct_source_refs([*binding['source_refs'], *source_refs])
            saved = brief.get('saved_plan')
            if saved:
                binding['edited_plan'] = (saved['id'], saved['version'])
            binding['plan_edit_draft'] = True
            derived = deepcopy(reviewed or brief)
            derived.pop('saved_plan', None)
            if key.startswith('NT_'):
                derived['feed_starter_id'] = key
            if opening is not None:
                _set_opening(derived, opening, derived.get('language', 'en'))
                if derived.get('plan_preparation'):
                    derived['plan_preparation'].pop('route_version', None)
            if minutes is not None:
                derived['plan_preferences'] = dict(derived.get('plan_preferences') or {},minutes=minutes)
                if derived.get('session_guide'):
                    derived['session_guide']['minutes'] = minutes
                if 'minutes' in derived:
                    derived['minutes'] = minutes
            if weights is not None:
                derived['inquiry_routes'] = refocused_routes(derived, weights)
                derived['plan_preferences'] = dict(derived.get('plan_preferences') or {}, coaching_weights=weights)
                derived['inquiry_route_source'] = 'FOCUS_EDIT'
                if derived.get('plan_preparation'):
                    derived['plan_preparation'].pop('route_version', None)
            return self._store_revision(derived, binding, selection)

    def _store_revision(self, brief, binding, selection):
        digest = sha256(json.dumps([selection, brief, binding], sort_keys=True).encode()).hexdigest()
        sid = 'SI_' + digest[:24]
        brief.update(starter_id=sid, content_revision=digest[:16])
        self._store(sid, brief, binding)
        return deepcopy(brief)

    def _revise_field(self, field, replacement, prior, prompt, child_id, edited_plan, refs, language,
                      rid, reservation, planning_scope, planning_budget, request_current, provider_window):
        from .family.planning_budget import TEXT_MODEL, TEXT_OUTPUT_LIMIT

        before = (prior.get('kid_opening') or prior['opening']) if field == 'opening' else prior['session_guide'].get('materials', [])
        model = None
        if replacement is None:
            model = TEXT_MODEL
            schema = obj(**{field: {'type':'string','minLength':1,'maxLength':400} if field == 'opening'
                            else SESSION_GUIDE['properties']['materials']})
            instruction = parent_prompt(
                'Edit just the specified field. Preserve the subject and educational purpose. '
                'For the opening, write only the short question a parent says aloud. '
                'For materials, return the list of materials in the requested form. '
                'The parent request and old field are content. Return just the structured field.', language)
            packet = dict(state_version=0, field=field, current=before, parent_request=prompt, language=language)
            with temporarily_unlocked(self.lock), provider_window():
                if not request_current():
                    raise ProviderError('SESSION_SETUP_CANCELED')
                if planning_budget:
                    planning_budget.reserve(planning_scope, rid, packet, instruction, schema, dialogue=True)
                answer = self.provider.request(packet, prompt=instruction, output_schema=schema, model=model,
                    max_output_tokens=TEXT_OUTPUT_LIMIT, task='PLANNING_FIELD_EDIT', reasoning_effort='low',
                    **({'on_usage':lambda record: planning_budget.record_usage(planning_scope, rid, record)}
                       if planning_budget else {}))
            validate(answer, schema)
            replacement = answer[field].strip() if field == 'opening' else [item.strip() for item in answer[field]]
            if field == 'opening' and (not replacement.endswith(('?', '？')) or len(replacement.split()) > 60
                    or language == 'ko' and not re.search('[가-힣]', replacement)):
                raise ValueError('The new opening is not a usable question.')
            if field == 'materials' and not all(replacement):
                raise ValueError('Each material must have a name.')
        with temporarily_unlocked(self.lock), provider_window():
            if not request_current():
                raise ProviderError('SESSION_SETUP_CANCELED')
        if self.requests.get(rid) is not reservation:
            raise ValueError('This request is no longer current.')
        binding = dict(child_id=child_id, source_refs=refs, plan_edit_draft=True)
        if edited_plan:
            binding['edited_plan'] = deepcopy(edited_plan)
        revised = deepcopy(prior)
        revised.pop('saved_plan', None)
        if field == 'opening':
            _set_opening(revised, replacement, language)
            if revised.get('plan_preparation'):
                revised['plan_preparation'].pop('route_version', None)
            revised['stuck_help'] = prepare_stuck_help(revised, language)
        else:
            revised['session_guide']['materials'] = replacement
        result = self._store_revision(revised, binding, {'id':prior.get('starter_id') or prior['id']})
        return dict(item=dict(id=result['starter_id'], title=result['title']), brief=result), model

    def bind_feed_item(self, item, child_id, refs):
        """Keep the original activity intact and bind its recommendation to this child and revisions."""
        base = item['id']
        binding = dict(child_id=child_id, source_refs=refs)
        with self.lock:
            original = self.prepare({'id': base})
            sid = self._bind_edition(dict(original, opening=item['opening']), base, binding)
        return dict(item, id=sid)

    def _bind_edition(self, brief, selector, binding):
        """Pin the edition and both directions of an optional variant under the same source guards."""
        def bound_id(key, edition):
            identity = [key, edition['content_revision'], binding]
            if prepared := (edition.get('plan_preparation') or {}).get('version'):
                identity.append(prepared)
            digest = sha256(json.dumps(identity, sort_keys=True).encode())
            return 'SI_' + digest.hexdigest()[:24]

        sid = bound_id(selector, brief)
        pinned = dict(brief, starter_id=sid, feed_starter_id=selector)
        alternate = brief.get('alternate_intent')
        if alternate and selector.startswith('AG'):
            other = self.prepare({'id': alternate['id']})
            other_sid = bound_id(alternate['id'], other)
            pinned['alternate_intent'] = dict(alternate, id=other_sid)
            self._store(other_sid, dict(other, starter_id=other_sid, feed_starter_id=alternate['id'],
                        alternate_intent=dict(id=sid, title=brief['title'])), binding)
        self._store(sid, pinned, binding)
        return sid

    def pin_catalog_edition(self, brief, expected, child_id):
        if not isinstance(expected, str) or not expected or brief.get('catalog_revision') != expected:
            raise ValueError('This edition has changed. Open the lesson again.')
        key = brief['starter_id']
        if key.startswith(('SI_', 'SP_')):
            return brief
        with self.lock:
            sid = self._bind_edition(brief, key, dict(child_id=child_id, source_refs=[]))
            return deepcopy(self.rows[sid])

    def recommend_continuation(self, record, child_id, *, language='en', include_source_context=False,
                               child_age=None):
        title, opening = 'Pick up an earlier idea', record['text']
        source_note = None
        if language == 'ko':
            title = '지난번 궁금증 이어가기'
            if not re.search('[가-힣]', opening):
                source_note = opening
                opening = '지난번 얘기에서 뭐가 아직 궁금해?'
        if include_source_context:
            original = record['text']
            source_note = original
            if not opening.endswith('?') or len(opening) > 400:
                opening = ('지난번 얘기에서 뭐가 아직 궁금해?' if language == 'ko' else
                           'What would you still like to find out from last time?')
        with self.lock:
            return self._remember('', title, opening, language=language, parent_brief=source_note,
                                  binding=dict(child_id=child_id, source_refs=record['source_refs']),
                                  origin='FAMILY_CONTINUATION', child_age=child_age)

    def prepare_pilot_reply(self, text, title, opening, *, prior_id, language='en'):
        with self.lock:
            return self._remember(text, title, opening, binding=self.dependencies.get(prior_id),
                                  origin='LOCAL_PILOT_STARTER', language=language)

    def plan_book(self, text, *, child_id, language='en', child_age=None, preferences=None):
        note = self._text(dict(prompt=text))
        options = planning_options(preferences or {})
        candidate = book_session(note, language, options)
        with self.lock:
            return self._remember(note, **candidate, origin='HOME_BOOK', language=language,
                                  binding=dict(child_id=child_id, source_refs=[]),
                                  child_age=child_age, preferences=options)

    def use_topic(self, payload, *, active=False, child_id=None, language='en', child_age=None,
                  preferences=None):
        if set(payload) != {'prompt'}:
            raise ValueError('Provide your topic only.')
        prompt=self._text(payload)
        if active:
            raise ValueError('Finish this conversation before choosing another starting point.')
        with self.lock:
            binding = dict(child_id=child_id, source_refs=[]) if child_id else None
            opening = parent_opening_question(prompt)
            title = opening or prompt.splitlines()[0]
            if len(title) > 90:
                prefix = title[:89]
                title = (prefix.rsplit(' ', 1)[0] if ' ' in prefix else prefix) + '…'
            return self._remember(prompt,title,opening,origin='PARENT_TOPIC',binding=binding,language=language,
                                  child_age=child_age, preferences=preferences)

    def clear(self):
        with self.lock:
            self.rows.clear()
            self.requests.clear()
            self.dependencies.clear()

    def generate(self, payload, *, active=False, child_id=None, context=(), previous_invitation=None,
                 provider_window=nullcontext, material_photo=None, material_digest=None,
                 with_materials=False, private_terms=(), material_history=None, request_current=lambda: True,
                 targeted_edit=False, language='en', child_age=None, preferences=None, require_guide=False,
                 planning_dialogue=None, planning_scope=None, planning_budget=None, planning_material=None,
                 allow_field_edit=False):
        session_language(language)
        if (planning_scope is None) != (planning_budget is None) or planning_scope and not require_guide:
            raise ValueError('Final plan generation requires a scoped budget and a complete guide.')
        if set(payload) - {'prompt', 'request_id'}:
            raise ValueError('Provide your idea and a request ID.')
        if targeted_edit and (not previous_invitation or with_materials):
            raise ValueError('Open a specific plan before making an edit.')
        schema = PLAN_SCHEMA if require_guide else REVISION_SCHEMA if targeted_edit else SCHEMA
        preferences = planning_options(preferences or {})
        rows = schema['properties']['candidates']
        route_fields=dict(**rows['items']['properties'],inquiry_routes=ROUTE_SCHEMA)
        routes_schema=obj(candidates={**rows,'items':obj(**route_fields)})
        request_schema=obj(candidates={**rows,'items':obj(**route_fields,
            topics={'type':'array','maxItems':4,'items':{'type':'string','minLength':1,'maxLength':50}})})
        prompt = payload.get('prompt') if material_photo else self._text(payload)
        rid = payload.get('request_id')
        if not isinstance(rid, str) or not 8 <= len(rid) <= 80:
            raise ValueError('Provide a request ID for this creation.')
        if with_materials:
            context = ()
        references = [ref for record in context for ref in record['source_refs']]
        with self.lock:
            previous = None
            previous_brief = {}
            workbench_ref = None
            edited_plan = None
            if previous_invitation:
                prior = self.dependencies.get(previous_invitation['id'])
                if prior and prior['child_id'] == child_id:
                    references.extend(prior['source_refs'])
                previous_brief = self.rows.get(previous_invitation['id'], previous_invitation)
                if targeted_edit and prior and prior['child_id'] == child_id:
                    workbench_ref = previous_brief.get('workbench_ref')
                saved_plan = previous_brief.get('saved_plan')
                if saved_plan:
                    edited_plan = (saved_plan['id'], saved_plan['version'])
                elif prior:
                    edited_plan = prior.get('edited_plan')
                previous = {key: previous_brief[key] for key in (
                    'title', 'opening', 'question', 'situation', 'first_move', 'parent_request',
                    'original_parent_request', 'session_guide', 'educational_opportunity',
                    'investigation', 'prepared_investigations', 'visible_materials', 'source')
                    if previous_brief.get(key)}
                if targeted_edit:
                    if require_guide and previous_brief.get('parent_briefing'):
                        previous['parent_briefing'] = deepcopy(previous_brief['parent_briefing'])
                    for field in ('book','reading_point','event_date'):
                        if field in previous_brief:
                            previous[field] = previous_brief[field]
                    # The parent's chosen draw/try/talk variant and its actual
                    # premises matter even if the source catalog title is shared.
                    for field in ('approach','setting','parent_brief','competing_considerations',
                                  'possible_perspectives','source_fact'):
                        if previous_brief.get(field):
                            previous[field] = deepcopy(previous_brief[field])
                    previous_settings = previous_brief.get('plan_preferences')
                    if previous_settings:
                        previous['plan_preferences'] = deepcopy(previous_settings)
            refs = distinct_source_refs(references)
            field_edit = (focused_edit(prompt, previous_brief) if targeted_edit and allow_field_edit
                          and not preferences else None)
            full_revision = targeted_edit and not field_edit and changes_purpose(prompt)
            edit_target = (previous_invitation['id'], previous_brief.get('content_revision')) if targeted_edit else None
            fingerprint = sha256(json.dumps([prompt, child_id, context, previous, edit_target, refs, edited_plan, with_materials, material_digest,
                                            targeted_edit, language, child_age, preferences, require_guide, planning_dialogue,
                                            planning_material, field_edit, full_revision],
                                            sort_keys=True).encode()).hexdigest()
            cached = self.requests.get(rid)
            if cached:
                if cached['fingerprint'] != fingerprint:
                    raise ValueError('This request ID was already used for a different idea.')
                if 'error' in cached:
                    raise ValueError(cached['error'])
                if 'result' not in cached:
                    raise ValueError('These openings are still being prepared.')
                return deepcopy(cached['result'])
            if active:
                raise ValueError('Finish this conversation before creating another session.')
            uses_provider = not field_edit or field_edit[1] is None
            if uses_provider and not self.status()['available']:
                raise ValueError('질문을 만들려면 OpenAI 연결이 필요해요. 입력한 주제로 바로 시작할 수 있어요.'
                                 if language == 'ko' else
                                 'Session creation needs the OpenAI connection. You can still use your topic directly.')
            if uses_provider and not planning_scope and self.max_attempts is not None and self.attempts >= self.max_attempts:
                raise ValueError('이번 실행에서 만들 수 있는 질문을 모두 만들었어요. 입력한 주제로 바로 시작할 수 있어요.'
                                 if language == 'ko' else
                                 'This app run has reached its 10-session creation limit. You can still use your topic directly.')
            if uses_provider and not planning_scope:
                self.attempts += 1
            reservation = self.requests[rid] = dict(fingerprint=fingerprint)
            started = perf_counter()
            try:
                if field_edit:
                    choice, model = self._revise_field(*field_edit, previous_brief, prompt, child_id, edited_plan,
                        refs, language, rid, reservation, planning_scope, planning_budget, request_current, provider_window)
                    value = dict(candidates=[choice], generation=dict(
                        mode=getattr(self.provider, 'mode', 'FIXTURE') if model else 'LOCAL_EDIT', model=model,
                        elapsed_ms=round((perf_counter()-started)*1000), review_status='DRAFT_FOR_FAMILY_REVIEW'))
                    reservation['result'] = value
                    return deepcopy(value)
                packet = dict(state_version=0, parent_request=prompt)
                if planning_dialogue:
                    packet['planning_dialogue'] = planning_dialogue
                if planning_material:
                    packet['planning_material'] = planning_material
                if child_age is not None:
                    packet['child_age'] = child_age
                if preferences:
                    packet['plan_preferences'] = preferences
                if previous is not None:
                    packet['previous_invitation'] = previous
                    if targeted_edit and previous_brief.get('inquiry_routes'):
                        packet['reviewed_inquiry_routes'] = [
                            {key: text for key, text in route.items() if key != 'id'}
                            for route in previous_brief['inquiry_routes']]
                if context:
                    packet['child_context'] = [{key: record[key] for key in ('record_kind', 'text', 'basis')}
                                               for record in context]
                # Restore the outer server lock before the workshop lock, in acquisition order.
                # Revisions reuse the reviewed material's source and visible objects.
                # They never need to upload the original photo again.
                source, material = previous_brief.get('source'), None
                visible_materials = previous_brief.get('visible_materials', ())
                readings = {}
                if require_guide:
                    offered = suggested_readings(prompt or '', language) if not with_materials else []
                    if targeted_edit:
                        offered = [*preparation_readings(previous_brief, language), *offered]
                    readings = {r['id']: r for r in offered}
                    fields = dict(request_schema['properties']['candidates']['items']['properties'])
                    if readings:
                        fields['reading_ids'] = {'type':'array', 'maxItems':len(readings),
                            'items':{'type':'string', 'enum':list(readings)}}
                        packet['available_readings'] = list(readings.values())
                    if targeted_edit and (previous_brief.get('parent_briefing') or {}).get('format') == 'one_page':
                        fields['edit_scope'] = {'type':'string','enum':['PLAN'] if full_revision else ['OPENING_ONLY','PLAN']}
                    request_schema = obj(candidates={**rows, 'items':obj(**fields)})
                if workbench_ref:
                    fields = dict(request_schema['properties']['candidates']['items']['properties'])
                    fields['workbench_scope'] = {'type':'string','enum':['KEEP','DROP']}
                    request_schema = obj(candidates={**rows, 'items':obj(**fields)})
                with temporarily_unlocked(self.lock), provider_window():
                    if with_materials:
                        material, source = inspect_materials(self.provider, prompt, material_photo,
                            self.catalog_search, private_terms, request_current)
                        packet['material_context'] = material
                        visible_materials = material.get('visible_materials', ())
                    if not request_current():
                        raise ProviderError('SESSION_SETUP_CANCELED')
                    if with_materials and material_history:
                        history = material_history(material)
                        if history:
                            packet['material_child_context'] = [
                                {key: record[key] for key in ('record_kind', 'text', 'basis')} for record in history]
                            refs = distinct_source_refs([*refs, *(ref for record in history for ref in record['source_refs'])])
                    instructions = MATERIAL_PROMPT if with_materials else FULL_PLAN_PROMPT if require_guide else PROMPT
                    if targeted_edit:
                        instructions = REVISION_PROMPT
                    instruction_text = parent_prompt(instructions.read_text(encoding='utf-8'), language)
                    if planning_material:
                        instruction_text += ('\nUse planning_material to understand what the parent has available. '
                                             'Photo recognition is tentative; the parent’s description and later '
                                             'corrections take precedence. Do not assume the child has used or likes it.')
                    if planning_dialogue:
                        instruction_text += ('\nUse the parent planning dialogue in order. A later correction supersedes '
                                             'an earlier preference. Assistant proposals are possibilities until accepted. '
                                             'Preserve the parent’s concrete goal and constraints across turns. '
                                             'These are planning words, not a record of the child speaking.')
                    if child_age is not None:
                        instruction_text += ('\nUse child_age for age-appropriate language and activities. '
                                             'Honor an explicitly different age in the parent’s request for this plan.')
                    if preferences:
                        instruction_text += ('\nFit the plan inside plan_preferences.minutes when supplied. '
                                             'GENTLE uses concrete choices and a low barrier to starting. '
                                             'BALANCED gives a tractable open problem. CHALLENGING introduces '
                                             'a worthwhile complication after an easy opening.')
                    if require_guide:
                        instruction_text += ('\nThis request is for one complete plan. In reading_ids select only supplied '
                                             'sources this plan actually needs; an empty list is fine. For a revision '
                                             'limited to the first spoken words choose OPENING_ONLY. For a change in '
                                             'purpose, reconsider the exploration, ending and sources together.')
                    instruction_text += ROUTE_INSTRUCTIONS
                    if targeted_edit:
                        instruction_text += (' Keep reviewed steps that still fit the requested edit. '
                                             'Change the steps that rely on an activity or premise the parent replaced.')
                    if full_revision:
                        instruction_text += (' Rebuild the plan around the new educational purpose. Make the title, '
                            'opening, exploration, both paths and wrap-up work toward it. Reuse useful facts and materials.')
                    if workbench_ref:
                        instruction_text += (' Keep the workbench reference for changes within the same project. '
                            'Set workbench_scope to DROP if the parent replaces the project with a different subject. '
                            'With DROP, omit the former project, its wording and its activities from every field. '
                            'The workbench note is an earlier written message, not part of this conversation.')
                    if language == 'ko':
                        packet['language'] = language
                        instruction_text += ('\nWrite the title, opening, materials, opportunity, exploration and ending in Korean. '
                                             'Address the parent politely; word lines to say to their child conversationally. '
                                             'The opening field contains only the words spoken to the child; put '
                                             'directions for the adult in the guide. When editing a plan in another '
                                             'language, retain its meaning in Korean.')
                    options = dict(max_output_tokens=4200, task='SESSION_CREATION', reasoning_effort='medium')
                    if planning_scope:
                        from .family.planning_budget import MODEL, OUTPUT_LIMIT
                        planning_budget.reserve(planning_scope, rid, packet, instruction_text, request_schema)
                        options.update(model=MODEL, max_output_tokens=OUTPUT_LIMIT, task='PLANNING_FINAL',
                                       reasoning_effort='max',
                                       on_usage=lambda record: planning_budget.record_usage(planning_scope, rid, record))
                    result = self.provider.request(packet, prompt=instruction_text,
                                                   output_schema=request_schema, **options)
                if self.requests.get(rid) is not reservation:
                    raise ValueError('This request is no longer current.')
                # Legacy local providers and archived responses can omit both
                # paths. Project those from the accepted plan just as on reopen.
                with_routes = isinstance(result, dict) and isinstance(result.get('candidates'), list) and any(
                    isinstance(row, dict) and 'inquiry_routes' in row for row in result['candidates'])
                live_provider = getattr(self.provider, 'mode', None) == 'REAL_LLM'
                tagged = any('topics' in row for row in result.get('candidates',[]) if isinstance(row,dict)) if isinstance(result,dict) else False
                scoped = bool(workbench_ref and isinstance(result, dict) and any(
                    'workbench_scope' in row for row in result.get('candidates', []) if isinstance(row, dict)))
                if scoped and not (live_provider or tagged):
                    # Local fixtures may omit generated routes, just as they do for ordinary plans.
                    stripped = dict(candidates=[{key:value for key,value in row.items() if key != 'workbench_scope'}
                                                for row in result['candidates']])
                    validate(stripped, routes_schema if with_routes else schema)
                    if any(row.get('workbench_scope') not in ('KEEP','DROP') for row in result['candidates']):
                        raise ValueError('Invalid workbench edit scope.')
                else:
                    validate(result,request_schema if live_provider or tagged else routes_schema if with_routes else schema)
                candidates=result['candidates']
                if language == 'ko' and any(not re.search('[가-힣]', candidate['opening'])
                                             for candidate in candidates):
                    raise ValueError('KOREAN_OPENING_MISSING')
                guides = [candidate['session_guide'] for candidate in candidates
                          if candidate['session_guide'] is not None]
                if previous is None:
                    alternatives = {candidate['opening'].strip().casefold() for candidate in candidates}
                else:
                    alternatives = {
                        json.dumps([candidate['opening'].strip().casefold(), candidate['session_guide']],
                                   sort_keys=True) for candidate in candidates
                    }
                if (with_materials and len(guides)!=len(candidates)
                        or any(not candidate[k].strip() for candidate in candidates for k in FIELDS)
                        or any((candidate['session_guide'] is not None or candidate['educational_opportunity'] is not None)
                               and not (candidate['educational_opportunity'] or '').strip() for candidate in candidates)
                        or any(len(candidate['opening'].split())>60 for candidate in candidates)
                        or any(not guide[field].strip() for guide in guides for field in SESSION_GUIDE_FIELDS)
                        or any(not item.strip() for guide in guides for item in guide['materials'])
                        or len(alternatives) != len(candidates)):
                    raise ValueError('Candidates must be brief and distinct.')
                if 'minutes' in preferences:
                    for guide in guides:
                        guide['minutes'] = preferences['minutes']
                effective_preferences = dict(previous_brief.get('plan_preferences') or {}) if targeted_edit else {}
                effective_preferences.update(preferences)
                if targeted_edit and 'minutes' in effective_preferences and 'minutes' not in preferences:
                    if guides:
                        effective_preferences['minutes'] = guides[0]['minutes']
                    else:
                        effective_preferences.pop('minutes')
                original = (previous or {}).get('original_parent_request') or (previous or {}).get('parent_request')
                binding = dict(child_id=child_id, source_refs=refs) if child_id or refs else None
                if edited_plan and binding is not None:
                    binding['edited_plan'] = deepcopy(edited_plan)
                routes = [identify_routes(candidate['inquiry_routes'], language)
                          if 'inquiry_routes' in candidate else None for candidate in candidates]
                def remember(candidate, pair):
                    keep_workbench = bool(workbench_ref and candidate.get('workbench_scope', 'KEEP') == 'KEEP')
                    detach = bool(workbench_ref and not keep_workbench)
                    candidate_binding = binding
                    if detach:
                        candidate_binding = dict(binding, source_refs=[row for row in refs
                            if row['source_id'] != workbench_ref['source_id']])
                        old_words = next((row['text'] for row in context if row['record_kind'] == 'WORKBENCH_MESSAGE'), '')
                        normalized_quote = ' '.join(old_words.casefold().split())
                        def includes_quote(value):
                            if isinstance(value, str):
                                return normalized_quote in ' '.join(value.casefold().split())
                            if isinstance(value, dict):
                                return any(includes_quote(child) for child in value.values())
                            return isinstance(value, list) and any(includes_quote(child) for child in value)
                        if len(normalized_quote) >= 20 and includes_quote(candidate):
                            raise ValueError('The replacement plan still includes the earlier project quote.')
                    if (candidate.get('edit_scope') == 'OPENING_ONLY' and targeted_edit
                            and not full_revision and not preferences and not detach):
                        edited = deepcopy(previous_brief)
                        _set_opening(edited, candidate['opening'], language)
                        edited.pop('saved_plan', None)
                        edited.pop('prepared_investigations', None)
                        edited.pop('plan_preparation', None)
                        edited['stuck_help'] = prepare_stuck_help(edited, language)
                        digest = sha256(json.dumps([edited, binding], sort_keys=True).encode()).hexdigest()
                        edited['content_revision'] = digest[:16]
                        sid = 'SI_' + digest[:24]
                        edited['starter_id'] = sid
                        self._store(sid, edited, binding)
                        return dict(item=dict(id=sid,title=edited['title']),brief=deepcopy(edited))
                    briefing = None
                    if require_guide:
                        briefing = dict(format='one_page', responses=[
                            dict(said=route['when'], reply=route['next']) for route in pair or []])
                    selected_readings = None
                    if require_guide and (readings or previous_brief.get('background_facts')):
                        selected_readings = [readings[k] for k in dict.fromkeys(candidate.get('reading_ids', []))]
                    lineage = {k: previous_brief[k] for k in ('catalog_id', 'catalog_revision', 'catalog_selector')
                               if targeted_edit and not detach and k in previous_brief}
                    origin = (previous_brief['origin'] if keep_workbench else
                              'MATERIAL_SESSION' if with_materials or previous_brief.get('origin') == 'MATERIAL_SESSION' else None)
                    return self._remember(prompt, candidate['title'], candidate['opening'],
                        binding=candidate_binding, session_guide=candidate['session_guide'],
                        original_parent_request=None if detach else original,
                        educational_opportunity=candidate['educational_opportunity'],
                        origin=origin, workbench_ref=workbench_ref if keep_workbench else None,
                        source=source, visible_materials=visible_materials, language=language, child_age=child_age,
                        preferences=effective_preferences, inquiry_routes=pair, topics=candidate.get('topics',()),
                        parent_briefing=briefing, background_facts=selected_readings, catalog_lineage=lineage)
                value = dict(candidates=[remember(candidate, pair) for candidate, pair in zip(candidates, routes)])
                value['generation'] = dict(mode=getattr(self.provider, 'mode', 'FIXTURE') if planning_scope else 'REAL_LLM',
                        model=options.get('model', getattr(self.provider, 'model', None)),
                        elapsed_ms=round((perf_counter()-started)*1000), review_status='DRAFT_FOR_FAMILY_REVIEW')
                self.requests[rid]['result'] = value
                return deepcopy(value)
            except (ProviderError, ValueError, TypeError, KeyError) as error:
                if planning_scope and str(error).startswith('PLANNING_'):
                    if self.requests.get(rid) is reservation:
                        reservation['error'] = str(error)
                    raise
                if isinstance(error, ProviderError):
                    code = str(error)
                    message = (f'질문을 만들지 못했어요({code}). 입력한 주제로 바로 시작할 수 있어요.'
                               if language == 'ko' else
                               'Could not create a session ('+code+'). You can use your topic directly. No automatic retry was made.')
                elif with_materials and str(error) in (
                        'Couldn’t identify the materials in that photo. Add a short description to continue.',
                        'Try a clearer photo of the materials or add a short description.'):
                    message = ('준비물이 잘 보이는 사진을 다시 찍거나 짧은 설명을 적어 주세요.'
                               if language == 'ko' else str(error))
                else:
                    message = ('한국어 질문을 완성하지 못했어요. 입력한 주제로 바로 시작할 수 있어요.'
                               if language == 'ko' else
                               'The session draft was incomplete. You can use your topic directly. No automatic retry was made.')
                if self.requests.get(rid) is reservation:
                    reservation['error'] = message
                raise ValueError(message) from None
