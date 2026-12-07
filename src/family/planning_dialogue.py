"""A parent's planning conversation and its last reviewable plan, scoped to one child."""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import re
from uuid import uuid4

from sqlalchemy import delete, select, update

from .evidence import distinct_source_refs
from .inquiry import valid_sources
from .models import planning_drafts as drafts
from .plan_edit_scope import focused_edit
from .repository import ContextError, now, stable
from .saved_plans import _fields, _present, _selection, saved_selector
from ..ede.contracts import obj, validate
from ..ede.reasoner import ProviderError
from ..ede.session_language import parent_prompt
from ..session_preparation import opening_guide
from ..session_materials import inspect_materials, photo_digest


DIALOGUE_REPLY = obj(reply={'type': 'string', 'minLength': 1, 'maxLength': 600},
                     plan_requested={'type': 'boolean'})
DIALOGUE_PROMPT = (
    "You are planning a conversation privately with a parent. Speak to the parent in English. "
    "Use their selected plan, if any, and follow corrections over earlier ideas. Offer one concrete "
    "possibility. Ask one short question only when the answer would materially change the session. "
    "A photo label is tentative. Prefer the parent's corrections and descriptions. "
    "Do not invent a child's behavior. Set plan_requested only when the latest parent turn explicitly "
    "asks you to produce the finished plan. Agreement with an idea is not such a request. "
    "Do not claim a plan was generated, saved, or started."
)

# A direct keyboard equivalent of the Make plan button needs no conversational round trip.
MAKE_PLAN = {'make the plan', 'make that plan', 'make this plan', 'make my plan',
             '이대로 계획 만들기', '이대로 계획 만들어줘', '계획 만들어줘', '지금 말한 걸로 짜줘'}
AGREEMENT = {'yes','okay','ok','sure','sounds good','i like that','that sounds good',
             '응','그래','좋아','좋네','네','괜찮네','그거 좋다','그거 재밌겠네'}


class PlanningDialogue:
    def __init__(self, service):
        self.service, self.repo, self.family = service, service.repo, service.family_id

    @property
    def workshop(self):
        return self.service.rehearsal.session_starters

    def _scope(self, c, child):
        self.service.plans._scope(c, child)
        return drafts.c.family_id == self.family, drafts.c.child_id == child

    def _current(self, c, row):
        data = row['contents']
        if row['source_refs'] and not valid_sources(c, self.family, row['source_refs']):
            raise ContextError('The records behind this planning conversation changed.')
        if data.get('plan_id'):
            plan = self.service.plans._row(c, row['child_id'], data['plan_id'], data['plan_version'])
            if plan['session_id']:
                raise ContextError('This plan has already started.')
        # A dated news recommendation also has a publication revision/expiry guard.
        for snapshot in (data.get('base'), data.get('review')):
            if snapshot:
                brief = snapshot['brief']
                public_id = brief.get('feed_starter_id') or brief.get('starter_id', '')
                if public_id.startswith('NT_'):
                    self.workshop.prepare({'id': public_id})

    def _row(self, c, p, *, check_version=False):
        row = c.execute(select(drafts).where(*self._scope(c, p['child_id']),
                                           drafts.c.id == p['draft_id'])).mappings().first()
        if not row:
            raise ContextError('This planning conversation is no longer available.')
        self._current(c, row)
        if check_version:
            self._version(row, p)
        return row

    @staticmethod
    def _version(row, p):
        if type(p.get('version')) is not int or p['version'] != row['version']:
            raise ContextError('This planning conversation changed. Open its latest version.')

    def _restore(self, snapshot):
        if snapshot and snapshot['brief']['starter_id'].startswith('SI_'):
            brief, binding = deepcopy(snapshot['brief']), deepcopy(snapshot['binding'])
            if binding.get('edited_plan'):
                binding['edited_plan'] = tuple(binding['edited_plan'])
            with self.workshop.lock:
                alternate = snapshot.get('alternate')
                if alternate:
                    self.workshop._store(alternate['starter_id'], deepcopy(alternate), binding)
                self.workshop._store(brief['starter_id'], brief, binding)

    def _snapshot(self, brief, child, refs=()):
        with self.workshop.lock:
            binding = deepcopy(self.workshop.dependencies.get(brief['starter_id']) or
                               dict(child_id=child, source_refs=list(refs)))
            snapshot = dict(brief=deepcopy(brief), binding=binding)
            alternate_id = (brief.get('alternate_intent') or {}).get('id', '')
            if alternate_id.startswith('SI_') and alternate_id in self.workshop.rows:
                snapshot['alternate'] = deepcopy(self.workshop.rows[alternate_id])
            return snapshot

    def _view(self, row, *, details=True):
        data = row['contents']
        snapshot = data.get('review') or data.get('base')
        brief = snapshot['brief'] if snapshot else {}
        parent = next((t['text'] for t in data['turns'] if t['role'] == 'parent'), '')
        view = dict(id=row['id'], version=row['version'], child_id=row['child_id'], mode=data['mode'],
                    status=data['status'], base_id=(data.get('base') or {}).get('brief', {}).get('starter_id'),
                    plan_id=data.get('plan_id'), plan_version=data.get('plan_version'),
                    title=brief.get('title') or parent[:100] or (data.get('material') or {}).get('label',''),
                    opening=(opening_guide(brief) or {}).get('opening',''),
                    updated_at=row['updated_at'], turn_count=len(data['turns']),
                    choice_id=(data.get('review') or {}).get('brief',{}).get('starter_id'))
        if details:
            self._restore(data.get('base'))
            self._restore(data.get('review'))
            view['turns'] = [dict(role=t['role'], text=t['text']) for t in data['turns']]
            view['choice'] = self.service.plans._choice(brief['starter_id'], brief) if data.get('review') else None
            view['material'] = data.get('material')
        return view

    def _quota(self):
        return self.service.planning_budget.status(self.family)

    def status(self, p):
        _fields(p, ('child_id',), ('draft_id',))
        with self.repo.plan_transaction() as c:
            rows = c.execute(select(drafts).where(*self._scope(c, p['child_id'])).order_by(
                drafts.c.updated_at.desc(), drafts.c.id)).mappings().all()
            valid = []
            for row in rows:
                try:
                    self._current(c, row)
                except ValueError:
                    continue
                valid.append(row)
            ongoing = [r for r in valid if (r['contents']['turns'] or r['contents'].get('review') or r['contents'].get('material')) and not (
                r['contents']['status'] == 'READY' and
                (r['contents'].get('review') or {}).get('brief', {}).get('saved_plan'))]
            wanted = next((r for r in valid if r['id'] == p['draft_id']), None) if 'draft_id' in p else next(iter(ongoing), None)
            return dict(draft=self._view(wanted) if wanted else None,
                        drafts=[self._view(row, details=False) for row in ongoing], planning_quota=self._quota())

    def open(self, p):
        _fields(p, ('child_id',), ('starter','plan_id','plan_version','reviewed','fresh','catalog_revision'))
        child = p['child_id']
        selector = p.get('starter')
        key = _selection(selector) if selector is not None else None
        saved = saved_selector(selector) if selector else None
        if ('plan_id' in p) != ('plan_version' in p):
            raise ContextError('Choose the saved version you want to change.')
        if 'plan_id' in p and (not isinstance(p['plan_id'],str) or type(p['plan_version']) is not int
                               or p['plan_version'] < 1):
            raise ContextError('Choose the saved version you want to change.')
        base_plan = (p['plan_id'], p['plan_version']) if 'plan_id' in p else saved
        if base_plan is None and key and key.startswith('SI_'):
            binding = self.workshop.dependencies.get(key) or {}
            if binding.get('child_id') == child and binding.get('edited_plan'):
                base_plan = tuple(binding['edited_plan'])
        if 'fresh' in p and (type(p['fresh']) is not bool or p['fresh'] and (key or base_plan)):
            raise ContextError('Start from scratch to open a new planning conversation.')
        if saved and saved != base_plan:
            raise ContextError('Choose the saved version you want to change.')
        with self.repo.plan_transaction() as c:
            self._check_idle()
            scope = self._scope(c, child)
            saved_row = self.service.plans._row(c, child, *base_plan) if base_plan else None
            if saved_row and saved_row['session_id']:
                raise ContextError('This plan has already started.')
            anchor = 'plan:' + saved_row['id'] if saved_row else 'selection:' + key if key else 'scratch'
            pinned = None
            if 'catalog_revision' in p:
                if not selector or base_plan:
                    raise ContextError('Choose the published lesson you want to open.')
                selected = self.service.rehearsal.prepare_starter(selector, child_id=child)
                pinned = self.workshop.pin_catalog_edition(selected, p['catalog_revision'], child)
                anchor += ':' + p['catalog_revision']
            if selector and set(selector) != {'id'}:
                anchor += ':' + stable(selector)
            rows = c.execute(select(drafts).where(*scope)).mappings().all()
            for row in rows:
                contents = row['contents']
                reviewed_id = (contents.get('review') or {}).get('brief', {}).get('starter_id')
                history = contents.get('history', [])
                undo = next((h for h in reversed(history) if key and h['snapshot']['brief']['starter_id'] == key), None)
                if row['anchor'] == anchor or key and key == reviewed_id or p.get('reviewed') is True and undo:
                    if p.get('fresh') is True and (contents['turns'] or contents.get('material') or contents.get('uploads')):
                        # Preserve a previous idea under its own id while opening a blank page.
                        c.execute(update(drafts).where(drafts.c.id==row['id']).values(anchor='scratch:' + row['id']))
                        continue
                    if (saved_row and row['anchor'] == anchor and contents.get('plan_version') != saved_row['version']):
                        # An edit made in an independent window changed the authoritative version.
                        c.execute(delete(drafts).where(drafts.c.id==row['id']))
                        continue
                    self._current(c, row)
                    if base_plan and (contents.get('plan_id'), contents.get('plan_version')) != base_plan:
                        raise ContextError('Open the current saved version before editing.')
                    if base_plan and key and not saved and not undo and key not in {
                            reviewed_id, (contents.get('base') or {}).get('brief', {}).get('starter_id')}:
                        lineage = self.workshop.dependencies.get(key) or {}
                        if lineage.get('child_id') != child or tuple(lineage.get('edited_plan') or ()) != base_plan:
                            raise ContextError('This review does not belong to the saved version you chose.')
                        review = self._snapshot(self.service.rehearsal.prepare_starter(selector,child_id=child), child)
                        before = contents.get('review') or contents.get('base')
                        previous = dict(snapshot=before, applied=contents.get('applied',0))
                        contents = dict(contents, review=review, status='READY', applied=len(contents['turns']),
                                        history=[*history,previous][-8:])
                        contents.pop('pending',None)
                        contents.pop('finish_request',None)
                        refs = distinct_source_refs([*row['source_refs'], *review['binding']['source_refs']])
                        row = self._write(c,row,contents,source_refs=refs)
                    if p.get('reviewed') is True and undo and reviewed_id != key:
                        contents = dict(contents, review=undo['snapshot'], status='READY', applied=undo['applied'],
                                        turns=contents['turns'][:undo['applied']], history=history[:history.index(undo)])
                        contents.pop('pending', None)
                        contents.pop('finish_request', None)
                        row = self._write(c, row, contents)
                    return dict(draft=self._view(row), planning_quota=self._quota())
            base, refs = None, []
            if saved_row or key:
                if saved_row and key and not saved:
                    # A generated revision is only callable with its real, server-owned lineage.
                    binding = self.workshop.dependencies.get(key) or {}
                    if tuple(binding.get('edited_plan') or ()) != base_plan:
                        raise ContextError('Open the review for the plan you chose.')
                selector = selector or {'id': _present(saved_row)['id']}
                brief = pinned or self.service.rehearsal.prepare_starter(selector, child_id=child)
                if not brief.get('starter_id'):
                    # Legacy conundrum selectors can contain a chosen setting and approach.
                    # Preserve that variant across restart and later operations accepting only an id.
                    sid = 'SI_' + stable(self.family,child,selector,brief['content_revision'])[:24]
                    brief = dict(brief, starter_id=sid)
                    with self.workshop.lock:
                        self.workshop._store(sid, brief, dict(child_id=child, source_refs=[]))
                base = self._snapshot(brief, child)
                refs = base['binding']['source_refs']
            data = dict(mode='revision' if saved_row else 'selected' if key else 'scratch', turns=[],
                        status='DRAFT', base=base, review=None)
            if saved_row:
                data.update(plan_id=saved_row['id'], plan_version=saved_row['version'])
            row = dict(id=uuid4().hex, version=1, family_id=self.family, child_id=child, anchor=anchor,
                       source_refs=refs, contents=data, updated_at=now())
            c.execute(drafts.insert().values(**row))
            return dict(draft=self._view(row), planning_quota=self._quota())

    def voice_context(self, p):
        with self.repo.plan_transaction() as c:
            row = self._row(c, p, check_version=True)
            self._check_idle()
            data = row['contents']
            brief = (data.get('review') or data.get('base') or {}).get('brief') or {}
            plan = {k:brief[k] for k in ('title','session_guide','educational_opportunity') if k in brief}
            if brief:
                plan['opening'] = (opening_guide(brief) or {}).get('opening','')
            return dict(mode=data['mode'], version=row['version'], language=self.service.language,
                        plan=plan, material=data.get('material'),
                        turns=[dict(role=t['role'],text=t['text']) for t in data['turns']])

    def _check_idle(self):
        if self.service.worker.live_session():
            raise ContextError('Finish the family session before planning another one.')

    @staticmethod
    def _write(c, row, data, **values):
        record = dict(row, contents=data, version=row['version'] + 1, updated_at=now(), **values)
        c.execute(update(drafts).where(drafts.c.id == row['id']).values(
            **{key: record[key] for key in ('version','updated_at','contents',*values)}))
        return record

    @staticmethod
    def _request(p):
        key = p['request_id']
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}', key):
            raise ContextError('Send a valid operation ID.')
        return key

    def material(self, p, *, provider_window=nullcontext):
        """Inspect once, keep only bounded material descriptions, never the image."""
        _fields(p, ('child_id','draft_id','version','request_id'), ('photo','text','correction'))
        key = self._request(p)
        correcting = 'correction' in p
        if ('photo' in p) == correcting or correcting and 'text' in p:
            raise ContextError('Choose a material photo or correct its description.')
        words = p.get('correction', p.get('text',''))
        if not isinstance(words,str) or len(words.strip()) > 1200 or correcting and not words.strip():
            raise ContextError('Describe the material in up to 1,200 characters.')
        words = words.strip()
        digest = None if correcting else photo_digest(p['photo'])
        signature = stable(digest, words)
        with self.repo.plan_transaction() as c:
            row = self._row(c,p)
            self._check_idle()
            data = deepcopy(row['contents'])
            receipts = data.setdefault('uploads',{})
            if key in receipts:
                prior = receipts[key]
                if prior['signature'] != signature or prior['state'] != 'applied':
                    raise ContextError('This photo request was already attempted. Reopen the current draft.')
                return dict(draft=self._view(row),planning_quota=self._quota())
            self._version(row,p)
            if correcting:
                if not data.get('material'):
                    raise ContextError('Open the material you want to correct.')
                if len(receipts) >= 32:
                    raise ContextError('Continue your material corrections in the planning conversation.')
                value = dict(label=words[:180],description=words,visible_materials=[],tentative=False)
                receipts[key] = dict(signature=signature,state='applied',photo=False)
                data.update(material=value, material_id=key, status='DRAFT')
                data.pop('pending_material',None)
                data.pop('pending',None)
                return dict(draft=self._view(self._write(c,row,data)),planning_quota=self._quota())
            if sum(op['photo'] for op in receipts.values()) >= 3:
                raise ContextError('Three photos have been checked for this draft. Describe the material in words.')
            if not self.workshop.status()['available']:
                raise ContextError('Photo recognition is unavailable. Describe what you have in the conversation.')
            # Commits before dispatch across workers. A timeout also counts as an attempt.
            self.service.planning_budget.reserve_photo(self.family,stable('planning-photo',row['id'],key))
            receipts[key] = dict(signature=signature,state='attempted',photo=True)
            data['pending_material'] = key
            c.execute(update(drafts).where(drafts.c.id==row['id']).values(contents=data))
            language = self.service.language
        with provider_window():
            material,_ = inspect_materials(self.workshop.provider,'',p['photo'],None,(),lambda:True,language=language)
        names = material['visible_materials']
        book = material.get('printed_book') or {}
        observation = ' '.join(material.get('material_observations',[]))
        value = dict(label=book.get('title') or ', '.join(names) or observation, visible_materials=names,
                     description=observation,tentative=True)
        if book:
            value['printed_book'] = book
        if words:
            value['parent_caption'] = words
        with self.repo.plan_transaction() as c:
            row = self._row(c,p,check_version=True)
            self._check_idle()
            if language != self.service.language:
                raise ContextError('The language changed. Reopen this planning conversation.')
            data = deepcopy(row['contents'])
            if data.get('pending_material') != key:
                raise ContextError('A different photo was chosen. Open the current draft.')
            data['uploads'][key]['state'] = 'applied'
            data.pop('pending_material')
            data.update(material=value, material_id=key, status='DRAFT')
            data.pop('pending',None)
            return dict(draft=self._view(self._write(c,row,data)),planning_quota=self._quota())

    def turn(self, p, *, provider_window=nullcontext):
        _fields(p, ('child_id','draft_id','version','request_id','role','text','channel'), ('request_plan',))
        key, role, channel = self._request(p), p['role'], p['channel']
        if (channel not in ('text','voice') or role not in ('parent','assistant') or
                channel == 'text' and role != 'parent' or
                not isinstance(p['text'], str) or not 1 <= len(p['text'].strip()) <= 4000):
            raise ContextError('Send one completed planning turn of up to 4,000 characters.')
        text = p['text'].strip()
        normalized = ' '.join(text.casefold().strip('.!?。！？ ').split())
        # A Realtime tool call alone must not spend a final-plan slot on a bare
        # acknowledgement. Share the same evidence rule as the keyboard path.
        voice_guard = {'plan_request_allowed': normalized not in AGREEMENT} if channel == 'voice' and role == 'parent' else {}
        if 'request_plan' in p and (type(p['request_plan']) is not bool or channel != 'text'):
            raise ContextError('Only an explicit parent text submission can also request a plan.')
        direct = channel == 'text' and (normalized in MAKE_PLAN or p.get('request_plan') is True)
        with self.repo.plan_transaction() as c:
            row = self._row(c, p)
            self._check_idle()
            data = deepcopy(row['contents'])
            existing = next((t for t in data['turns'] if t['id'] == key), None)
            if existing:
                if ((existing['role'], existing['text'], existing['channel']) != (role, text, channel)
                        or existing.get('explicit',False) != (p.get('request_plan') is True)):
                    raise ContextError('This operation ID was used for different words.')
                if voice_guard and next(t for t in reversed(data['turns']) if t['role']=='parent')['id'] != key:
                    voice_guard['plan_request_allowed'] = False
                return dict(draft=self._view(row), plan_requested=existing.get('plan_requested', False), **voice_guard)
            self._version(row, p)
            if len(data['turns']) >= 80 or sum(len(t['text']) for t in data['turns']) + len(text) > 48000:
                raise ContextError('This planning conversation is full. Review the plan with the ideas already here.')
            snapshot = data.get('review') or data.get('base') or {}
            if (channel == 'text' and len(data['turns']) == data.get('applied', 0)
                    and data.get('material_id') == data.get('applied_material')
                    and focused_edit(text, snapshot.get('brief'))):
                direct = True
            turn = dict(id=key, role=role, text=text, channel=channel, plan_requested=direct,
                        explicit=p.get('request_plan') is True)
            data['turns'].append(turn)
            data['status'] = 'DRAFT'
            data.pop('pending', None)
            row = self._write(c, row, data)
            view = self._view(row)
            language = self.service.language
        if channel == 'voice' or direct:
            return dict(draft=view, plan_requested=direct, **voice_guard)
        provider = self.workshop.provider
        if not provider:
            return dict(draft=view, plan_requested=False, reply_unavailable=True)
        material = data.get('review') or data.get('base') or {}
        brief = material.get('brief', {})
        packet = dict(state_version=row['version'], language=language, turns=view['turns'],
                      plan={k: brief[k] for k in ('title','opening','session_guide','educational_opportunity') if k in brief})
        if data.get('material'):
            packet['planning_material'] = data['material']
        try:
            with provider_window():
                from .planning_budget import TEXT_MODEL, TEXT_OUTPUT_LIMIT
                instruction = parent_prompt(DIALOGUE_PROMPT, language)
                billing_id = stable('planning-parent-turn', self.family, row['id'], key)
                budget = self.service.planning_budget
                budget.reserve(self.family, billing_id, packet, instruction, DIALOGUE_REPLY, dialogue=True)
                answer = provider.request(packet, prompt=instruction, model=TEXT_MODEL,
                    output_schema=DIALOGUE_REPLY, max_output_tokens=TEXT_OUTPUT_LIMIT,
                    task='PLANNING_DIALOGUE', reasoning_effort='low',
                    on_usage=lambda record: budget.record_usage(self.family, billing_id, record))
                validate(answer, DIALOGUE_REPLY)
                if not answer['reply'].strip():
                    raise ValueError('Empty planning reply.')
                if normalized in AGREEMENT:
                    answer['plan_requested'] = False
        except (ProviderError, ValueError, TimeoutError, OSError):
            answer = None
        with self.repo.plan_transaction() as c:
            current = self._row(c, p)
            if (not answer or current['version'] != row['version'] or self.service.language != language
                    or self.service.worker.live_session()):
                return dict(draft=self._view(current), plan_requested=False, reply_unavailable=True)
            data = deepcopy(current['contents'])
            data['turns'][-1]['plan_requested'] = answer['plan_requested']
            data['turns'].append(dict(id='reply-' + key, role='assistant', text=answer['reply'].strip(), channel='text'))
            return dict(draft=self._view(self._write(c,current,data)), plan_requested=answer['plan_requested'])

    def _finished(self, c, row):
        if row['contents'].get('billing_request'):
            # Also settles a shared cost ledger after a process stopped just after the plan commit.
            self.service.planning_budget.complete(self.family, row['contents']['billing_request'])
        view = self._view(row)
        base = None
        if view['plan_id']:
            base = _present(self.service.plans._row(c, row['child_id'], view['plan_id'], view['plan_version']))
            if (view['choice'] or {}).get('id') == base['id']:
                view['choice'] = base
        return dict(draft=view, choice=view['choice'], saved=base, planning_quota=self._quota())

    def finish(self, p, *, provider_window=nullcontext):
        _fields(p, ('child_id','draft_id','version','request_id'))
        request_id, child = self._request(p), p['child_id']
        with self.repo.plan_transaction() as c:
            row = self._row(c, p)
            self._check_idle()
            data = deepcopy(row['contents'])
            previous_op = data.get('finish_request')
            if previous_op and previous_op['id'] == request_id:
                if data['status'] == 'READY' and previous_op['version'] == p['version']:
                    return self._finished(c, row)
                raise ContextError('That generation request belongs to an earlier draft.')
            self._version(row, p)
            if data['status'] == 'READY':
                return self._finished(c, row)
            snapshot = data.get('review') or data.get('base')
            effective = data['turns'][data.get('applied', 0):]
            parents = [t['text'] for t in effective if t['role'] == 'parent']
            new_material = data.get('material_id') != data.get('applied_material')
            if not parents and not new_material:
                if not snapshot:
                    raise ContextError('Tell us what you would like to explore first.')
                data.update(review=snapshot, status='READY', finish_request=dict(id=request_id,version=p['version']))
                return self._finished(c, self._write(c, row, data))
            pending = data.get('pending')
            if pending and datetime.fromisoformat(pending['at']) + timedelta(minutes=10) > datetime.now(timezone.utc):
                raise ContextError('This plan is already being prepared.')
            ticket = uuid4().hex
            data['pending'] = dict(ticket=ticket, at=now())
            c.execute(update(drafts).where(drafts.c.id==row['id']).values(contents=data))
            view = self._view(row)
            language, age = self.service.language, self.repo.child_age(self.family, child)
        rid = stable('planning', self.family, row['id'], row['version'], request_id)
        material = data.get('material') or {}
        # A label inferred from an image is never attributed to the parent.
        photo_request = ('사진 속 준비물로 대화 계획을 만들어요.' if language == 'ko' else
                         'Plan a session using the material in this photo.')
        intention = ('\n'.join(parents) or material.get('parent_caption')
                     or (material.get('description') if material.get('tentative') is False else '') or photo_request)
        seed = intention if len(intention) <= 1200 else intention[:600] + ' … ' + intention[-597:]
        # All turns, including the uncropped tail of long instructions, go to the planner.
        options = dict(planning_scope=self.family, planning_budget=self.service.planning_budget,
                       planning_dialogue=view['turns'], planning_material=material or None)
        def current():
            with self.repo.plan_transaction() as c:
                latest = self._row(c, p)
                return (latest['version'] == row['version'] and self.service.language == language
                        and self.repo.child_age(self.family, child) == age and not self.service.worker.live_session()
                        and (latest['contents'].get('pending') or {}).get('ticket') == ticket)
        try:
            if snapshot:
                sid = snapshot['brief']['starter_id']
                result = self.service.plans.revise(dict(child_id=child, starter={'id':sid}, text=seed,
                    request_id=rid), provider_window=provider_window, planning_current=current,
                    allow_field_edit=len(parents) == 1 and not new_material, **options)
                brief = result['choices'][0]['brief']
            else:
                result = self.workshop.generate(dict(prompt=seed,request_id=rid), child_id=child,
                    context=self.service._starter_context(child, ' '.join(parents) or material.get('label','')), child_age=age,
                    language=language, require_guide=True, request_current=current,
                    provider_window=provider_window, **options)
                brief = result['candidates'][0]['brief']
            review = self._snapshot(brief, child)
            refs = distinct_source_refs([*row['source_refs'], *review['binding']['source_refs']])
            with self.repo.plan_transaction() as c:
                latest = self._row(c, p, check_version=True)
                self._check_idle()
                if (self.service.language != language or age != self.repo.child_age(self.family, child)
                        or (latest['contents'].get('pending') or {}).get('ticket') != ticket
                        or refs and not valid_sources(c,self.family,refs)):
                    raise ContextError('The planning conversation changed while preparing this plan.')
                data = deepcopy(latest['contents'])
                data.pop('pending', None)
                if snapshot:
                    history = data.get('history', [])
                    data['history'] = [*history, dict(snapshot=snapshot,applied=data.get('applied',0))][-8:]
                data.update(review=review, applied=len(data['turns']), applied_material=data.get('material_id'),
                            status='READY', billing_request=rid,
                            finish_request=dict(id=request_id,version=p['version']))
                latest = self._write(c, latest, data, source_refs=refs)
                if self.service.family_voice and not data.get('plan_id'):
                    self.service.plans.save(dict(child_id=child,starter={'id':brief['starter_id']}), connection=c)
        except Exception:
            self.service.planning_budget.failed(self.family, rid)
            with self.repo.plan_transaction() as c:
                latest = c.execute(select(drafts).where(drafts.c.id==row['id'])).mappings().first()
                if latest and (latest['contents'].get('pending') or {}).get('ticket') == ticket:
                    data = deepcopy(latest['contents'])
                    data.pop('pending')
                    c.execute(update(drafts).where(drafts.c.id==row['id']).values(contents=data))
            raise
        self.service.planning_budget.complete(self.family, rid)
        with self.repo.plan_transaction() as c:
            latest = self._row(c, p)
            if latest['contents'].get('finish_request') != dict(id=request_id,version=p['version']):
                raise ContextError('The planning conversation changed. Open the latest plan.')
            return self._finished(c, latest)

    def discard(self, p):
        _fields(p, ('child_id','draft_id','version'))
        with self.repo.plan_transaction() as c:
            row = self._row(c, p, check_version=True)
            c.execute(delete(drafts).where(drafts.c.id==row['id']))
        return dict(draft=None)

    def direct_edit(self, child, selector, brief):
        """A manual edit belongs to the parent's existing review, with the same undo history."""
        opened = self.open(dict(child_id=child, starter=selector, reviewed=True))['draft']
        payload = dict(child_id=child,draft_id=opened['id'],version=opened['version'])
        with self.repo.plan_transaction() as c:
            row = self._row(c, payload, check_version=True)
            data = deepcopy(row['contents'])
            before = data.get('review') or data.get('base')
            if before and before['brief']['starter_id'] != selector['id'] and row['anchor'] != 'selection:' + selector['id']:
                raise ContextError('Open the current review before applying a change.')
            after = self._snapshot(brief, child)
            refs = distinct_source_refs([*row['source_refs'], *after['binding']['source_refs']])
            if refs and not valid_sources(c,self.family,refs):
                raise ContextError('The family records used for this plan have changed.')
            if before:
                previous = dict(snapshot=before,applied=data.get('applied',0))
                data['history'] = [*data.get('history',[]), previous][-8:]
            applied = data.get('applied', 0)
            pending = len(data['turns']) > applied or data.get('material_id') != data.get('applied_material')
            data.update(review=after, status='DRAFT' if pending else 'READY', applied=applied)
            data.pop('pending', None)
            data.pop('finish_request', None)
            self._write(c,row,data,source_refs=refs)

    def saved(self, c, child, reviewed_id, saved):
        """Move this conversation onto the committed version; unrelated drafts stay editable."""
        rows = c.execute(select(drafts).where(*self._scope(c, child))).mappings().all()
        for row in rows:
            data = deepcopy(row['contents'])
            anchor = data.get('review') or data.get('base') or {}
            if anchor.get('brief', {}).get('starter_id') != reviewed_id:
                continue
            if data.get('plan_id') and data['plan_id'] != saved['plan_id']:
                continue
            if any(other['id'] != row['id'] and other['anchor'] == 'plan:' + saved['plan_id'] for other in rows):
                continue
            base = dict(brief=saved['brief'],binding=dict(child_id=child,source_refs=saved['source_refs']))
            # Another tab can save an already-reviewed plan while the parent is
            # speaking again. Those later words have not been applied to this version.
            applied = data.get('applied', 0)
            pending = len(data['turns']) > applied or data.get('material_id') != data.get('applied_material')
            data.update(mode='revision', status='DRAFT' if pending else 'READY',
                        plan_id=saved['plan_id'], plan_version=saved['version'], base=base, review=base, applied=applied)
            data.pop('pending', None)
            data.pop('history', None)
            self._write(c, row, data, anchor='plan:' + saved['plan_id'], source_refs=distinct_source_refs(
                [*row['source_refs'], *saved['source_refs']]))
            break
