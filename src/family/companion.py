"""Family invitations; fictional seed data is confined to the demo launcher."""
from copy import deepcopy
from contextlib import nullcontext
import re
from uuid import uuid4

from .repository import stable
from .saved_plans import saved_selector
from ..conundrums import catalog
from ..everyday_starters import conundrum_library
from ..session_preparation import opening_guide
from ..session_materials import photo_digest
from ..session_starters import planning_options


class CompanionPilot:
    def __init__(self, service, child_id, *, recording=None):
        self.service = service
        self.child_id = child_id
        self.recording = recording
        self.messages = []
        self.replies = {}
        self.recommended_ids = ()
        self.invitation_message_id = None
        self.pending_reply = None
        self.timely_status = 'UNAVAILABLE'
        self.first_interest = None

    def clear(self):
        self.messages.clear()
        self.replies.clear()
        self.recommended_ids = ()
        self.invitation_message_id = None
        self.pending_reply = None
        self.timely_status = 'UNAVAILABLE'
        self.first_interest = None

    def _append(self, role, text, choices=None):
        message = dict(id=uuid4().hex, role=role, text=text)
        if choices:
            message['choices'] = choices
        self.messages.append(message)
        del self.messages[:-40]

    def _valid_messages(self, messages):
        offered = {choice['id'] for message in messages for choice in message.get('choices', ())}
        available = self.service.rehearsal.available_starter_ids(offered, child_id=self.child_id)
        current = []
        for message in messages:
            choices = message.get('choices')
            if not choices:
                current.append(message)
                continue
            remaining = [row for row in choices if row['id'] in available]
            if remaining and choices[0]['id'] == remaining[0]['id']:
                current.append(dict(message, choices=remaining))
        return current

    def current_choice(self, starter_id):
        matches = [message for message in self.messages if
                   any(c['id'] == starter_id for c in message.get('choices', ()))]
        return next((choice.copy() for message in reversed(self._valid_messages(matches))
                     for choice in message['choices'] if choice['id'] == starter_id), None)

    def inbox(self, payload):
        if set(payload) - {'feed_request'}:
            raise ValueError('Choose a topic or activity for today.')
        today = payload.get('feed_request', '')
        if not isinstance(today, str) or len(today) > 160:
            raise ValueError('Use up to 160 characters for today’s suggestions.')
        today = today.strip()
        if today:
            # A tab-local filter must not rewrite invitations in another tab.
            feed = self.service.recommend_starters(self.child_id, today=today)
        else:
            feed = self._refresh_invitations()
        return self._snapshot(feed)

    def _refresh_invitations(self):
        korean = self.service.language == 'ko'
        feed = self.service.recommend_starters(self.child_id)
        options = feed['items']
        self.timely_status = feed.get('timely_status', 'UNAVAILABLE')
        lead = options[0] if options else None
        from .companion_fixture import MAP_OPENING, PILOT_CHILD, PILOT_FAMILY
        if (lead and not korean and self.service.family_id == PILOT_FAMILY and self.child_id == PILOT_CHILD and
                lead['kind'] == 'continuation' and lead['opening'] == MAP_OPENING):
            from ..ede.prepared_cards import MOON_ROUTE, SCHOOLYARD_SHADE
            workshop = self.service.rehearsal.session_starters
            with workshop.lock:
                binding = workshop.dependencies[lead['id']]
                options = list(options)
                authored = [(2, MOON_ROUTE)] if len(options) > 2 and not options[2].get('source') else []
                # Keep the original authored demo available to clients of the
                # three-choice inbox. The modern rows always use the real ranker.
                if len(options) > 1 and (options[1].get('catalog_id')
                                         or options[1]['title'] == 'The Best Map Leaves Something Out'):
                    authored.append((1, SCHOOLYARD_SHADE))
                for index, guide in authored:
                    starter = workshop._remember('', **guide, origin='AUTHORED_COMPANION_STARTER', binding=binding)
                    options[index] = dict(starter['item'], opening=guide['opening'],
                                          minutes=guide['session_guide']['minutes'], source_refs=binding['source_refs'],
                                          feed_lane='adjacent' if index == 1 else 'discover',
                                          session_type='Investigate' if index == 1 else 'Discussion')
        choices = [self._choice(item) for item in options]
        signature = tuple((item['id'], item.get('feed_lane'), item.get('catalog_revision'), item.get('reason'),
                           tuple((r['source_id'], r['revision']) for r in item.get('source_refs', ())))
                          for item in choices)
        self.messages = self._valid_messages(self.messages)
        if not choices:
            self.messages = [m for m in self.messages if m['id'] != self.invitation_message_id]
            self.invitation_message_id = None
            self.recommended_ids = ()
            return feed
        if signature != self.recommended_ids or not any(m.get('choices') for m in self.messages):
            message = '오늘의 대화 주제' if korean else 'Today’s topics'
            if lead['kind']=='continuation':
                child = self.service.repo.person(self.service.family_id, self.child_id, 'CHILD')
                message = '지난 대화에서 이어갈 주제' if korean else f"From your last conversation with {child['name']}"
            # Refresh the home suggestions in place. A late public-feed result must
            # leave the family's explicit one-line revision as the most recent offer.
            self.messages = [m for m in self.messages if m['id'] != self.invitation_message_id]
            self.invitation_message_id = uuid4().hex
            home = dict(id=self.invitation_message_id, role='companion', text=message, choices=choices)
            self.messages = [home, *self.messages[-39:]]
            self.recommended_ids = signature
        return feed

    def _snapshot(self, feed=None):
        from ..session_catalog import catalog_external_sources, catalog_shelf
        if feed is None:
            feed = self._refresh_invitations()
        available = self.service.rehearsal.session_starters.status()['available']
        child = self.service.repo.person(self.service.family_id, self.child_id, 'CHILD')
        language = self.service.language
        browse_keys = ('id', 'catalog_id', 'content_revision', 'catalog_revision', 'genre', 'title',
                       'activity_label', 'topic_tags', 'activity_tags', 'topic_labels', 'activity_labels',
                       'date', 'recent', 'book')
        library, catalog = [], []
        for group in catalog_shelf(language):
            library.append(dict(genre=group['genre'], title=group['title'], items=[
                {k: item[k] for k in ('id', 'title', 'book', 'date', 'recent', 'catalog_revision') if k in item}
                for item in group['items']]))
            catalog.extend({k: item[k] for k in browse_keys if k in item} for item in group['items'])
        external = catalog_external_sources()
        for news in feed.get('timely', ()):
            source = news.get('source') or {}
            if source.get('url') and source.get('title'):
                external.append(dict(title=source['title'], url=source['url'], language='en',
                                     publisher=source.get('publisher', ''), open_mode='external'))
        published = {item['id']: item for item in catalog}
        conundrums = [dict(item, catalog_id=published[item['id']]['catalog_id'],
                          catalog_revision=published[item['id']]['catalog_revision'])
                      for item in conundrum_library(language) if item['id'] in published]
        return dict(child_id=self.child_id, child_name=child['name'],
                    child_age=self.service.repo.child_age(self.service.family_id, self.child_id),
                    messages=deepcopy(self._valid_messages(self.messages) if
                                      feed.get('today', {}).get('text') else self.messages),
                    conundrums=conundrums, library=library,
                    catalog_items=catalog, external_items=external,
                    feed_rows=[dict(id=r['id'], title=r['title'], items=[self._choice(i) for i in r['items']])
                               for r in feed.get('rows', ())],
                    feed_today=feed.get('today', dict(text='', status='none')),
                    recommendation_id=self.invitation_message_id,
                    mode='REAL_LLM' if available else 'LOCAL_PILOT', timely_status=feed.get('timely_status','UNAVAILABLE'))

    @staticmethod
    def _choice(item):
        keys = ('id', 'title', 'opening', 'minutes', 'materials', 'visible_materials', 'activity',
                'feed_lane', 'session_type', 'source', 'source_refs', 'catalog_id', 'content_revision',
                'catalog_revision', 'activity_label', 'topic_tags', 'activity_tags', 'genre', 'reason')
        return {key: item[key] for key in keys if key in item}

    def reply(self, payload, *, provider_window=nullcontext):
        language = self.service.language
        korean = language == 'ko'
        words, request_id = payload.get('text'), payload.get('request_id')
        choice_id = payload.get('choice_id')
        intent = payload.get('intent', 'revision')
        if intent not in ('exact', 'plan', 'openings', 'revision', 'materials', 'material_plan', 'book'):
            raise ValueError('Choose how to use your topic.')
        materials = intent in ('materials', 'material_plan')
        open_plan = intent in ('exact', 'plan', 'material_plan', 'book')
        photo = payload.get('photo') if materials else None
        digest = photo_digest(photo) if photo is not None else None
        allowed = {'text', 'request_id', 'choice_id', 'intent', 'planning'} | ({'photo'} if materials else set())
        if set(payload) - allowed or not isinstance(words, str) or not (0 if digest else 1) <= len(words.strip()) <= 160:
            raise ValueError('Send a short reply of up to 160 characters.')
        if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,80}', request_id):
            raise ValueError('A valid reply ID is required.')
        if choice_id is not None and (not isinstance(choice_id, str) or len(choice_id) > 80):
            raise ValueError('Choose an available starting point.')
        text = words.strip()
        preferences = planning_options(payload.get('planning', {}))
        child_age = self.service.repo.child_age(self.service.family_id, self.child_id)
        fingerprint = (text, choice_id, intent, digest, language, preferences, child_age)
        if request_id in self.replies:
            original, selected = self.replies[request_id]
            if original != fingerprint:
                raise ValueError('That reply ID was already used.')
            if selected:
                saved = saved_selector({'id': selected})
                if saved:
                    plan = self.service.plans.open(dict(child_id=self.child_id, plan_id=saved[0], version=saved[1]))['plan']
                    return dict(self._snapshot(), starting_choice=plan)
                current = self.current_choice(selected)
                if not current:
                    raise ValueError('Choose a current starting point.')
                return dict(self._snapshot(), starting_choice=current)
            return self.inbox({})
        if self.service.rehearsal.phase == 'live' or (self.recording and self.recording.phase == 'live'):
            raise ValueError('End the current conversation before changing the question.')
        self.service.repo.person(self.service.family_id, self.child_id, 'CHILD')
        workshop = self.service.rehearsal.session_starters
        if self.pending_reply and self.pending_reply[0] == request_id:
            raise ValueError('These openings are still being prepared.')
        reservation = self.pending_reply = (request_id, object())
        if intent in ('exact', 'book'):
            if intent == 'book':
                chosen = workshop.plan_book(text, child_id=self.child_id, language=language,
                                            child_age=child_age, preferences=preferences)
                response = '읽던 대목으로 이야기하기' if korean else 'Talk about your book'
            else:
                chosen = workshop.use_topic(dict(prompt=text), child_id=self.child_id, language=language,
                                            child_age=child_age, preferences=preferences)
                response = '입력한 주제' if korean else 'Your topic'
            choices = [dict(chosen['item'], opening=opening_guide(chosen['brief'])['opening'])]
        else:
            try:
                prior = None
                if intent == 'revision':
                    self._refresh_invitations()
                    latest = next((message['choices'] for message in reversed(self.messages)
                                   if message.get('choices')), [])
                    prior = self.current_choice(choice_id) if choice_id else next(iter(latest), None)
                    if prior is None:
                        raise ValueError('That invitation has changed. Choose a current question.')
                if workshop.status()['available']:
                    choices = self._generate(text, request_id, prior, provider_window, with_materials=materials,
                        photo=photo, digest=digest, reservation=reservation, child_age=child_age,
                        preferences=preferences, require_guide=open_plan)
                    if korean:
                        response = '준비물로 할 수 있는 활동' if materials else '대화 계획 초안' if intent == 'plan' else '첫 질문'
                    else:
                        response = 'Activities with your materials' if materials else 'Session draft' if intent == 'plan' else 'Opening questions'
                elif prior:
                    choice, response = self._revise(text, prior)
                    choices = [choice]
                else:
                    raise ValueError('지금은 첫 질문을 추천할 수 없어요. 입력한 주제로 계획을 열어 보세요.' if korean
                                     else 'Opening suggestions need a model connection. You can open a plan with your own words.')
                if (self.pending_reply is not reservation or self.service.rehearsal.phase == 'live' or
                        self.service.repo.child_age(self.service.family_id, self.child_id) != child_age or
                        self.recording and self.recording.phase == 'live'):
                    raise ValueError('Another session or topic has been chosen.')
                offered = {choice['id'] for choice in choices}
                if self.service.rehearsal.available_starter_ids(offered, child_id=self.child_id) != offered:
                    raise ValueError('The family history behind these openings has changed.')
            finally:
                if self.pending_reply is reservation:
                    self.pending_reply = None
        self.pending_reply = None
        starting_choice = choices[0] if open_plan else None
        if starting_choice and self.service.family_voice:
            starting_choice = self.service.plans.save(dict(
                child_id=self.child_id, starter={'id':starting_choice['id']}))['plan']
            choices = []
        self._append('parent', text or ('준비물 사진' if korean else 'Photo of materials'))
        self._append('companion', response, choices)
        self.replies[request_id] = (fingerprint, starting_choice['id'] if starting_choice else None)
        if len(self.replies) > 40:
            del self.replies[next(iter(self.replies))]
        return dict(self._snapshot(), starting_choice=starting_choice) if open_plan else self.inbox({})

    def _generate(self, text, request_id, prior, provider_window, *, with_materials, photo, digest, reservation,
                  child_age, preferences, require_guide):
        related = self.service._starter_context(self.child_id, text) if text and not with_materials else []
        private_terms = []
        material_history = None
        if with_materials:
            from .starter_context import starter_context
            repo, family = self.service.repo, self.service.family_id
            private_terms = [person['name'] for person in
                             repo.listing(family)['people']]

            def material_history(material):
                return starter_context(repo, family, self.child_id, text, material=material)

        workshop = self.service.rehearsal.session_starters
        result = workshop.generate(dict(prompt=text, request_id=stable('companion', request_id)),
                                   child_id=self.child_id, context=related, previous_invitation=prior,
                                   language=self.service.language, child_age=child_age, preferences=preferences,
                                   require_guide=require_guide,
                                   provider_window=provider_window, with_materials=with_materials,
                                   material_photo=photo, material_digest=digest, private_terms=private_terms,
                                   material_history=material_history,
                                   request_current=lambda: self.pending_reply is reservation and
                                   self.service.rehearsal.phase!='live' and
                                   (not self.recording or self.recording.phase!='live'))
        choices = []
        for candidate in result['candidates']:
            brief = candidate['brief']
            guide = brief.get('session_guide') or {}
            option = dict(candidate['item'], opening=brief['opening'], **guide,
                          **{key: brief[key] for key in ('source', 'visible_materials') if key in brief})
            if brief.get('origin') == 'MATERIAL_SESSION' and guide.get('explore'):
                option['activity'] = guide['explore']
            choices.append(self._choice(option))
        return choices

    def _revise(self, text, prior):
        folded = text.casefold().strip('.!?')
        if self.service.language == 'ko':
            if text.endswith('?'):
                return self._prepared(text, text[:60], text, prior['id']), '입력한 질문'
            if re.fullmatch(r'(?:조금\s*|더\s*)?(?:짧게|간단히|간단하게)(?:\s*해\s*줘)?', folded):
                opening = re.split(r'(?<=[.!?])\s+', prior['opening'].strip())[-1]
                if opening == prior['opening']:
                    return prior, '이미 한 문장입니다.'
                return self._prepared(text, prior['title'], opening, prior['id']), '한 문장으로 줄인 질문'
            raise ValueError('지금은 연결이 끊겨 계획을 고칠 수 없어요. 저장한 계획은 그대로 열 수 있어요.')
        if re.fullmatch(r"(?:(?:please|can you) )?(?:(?:make (?:it|that)|something|a bit) )?"
                        r"(?:shorter|short|quicker|quick)(?: please)?", folded):
            question = re.split(r'(?<=[.!?])\s+', prior['opening'].strip())[-1]
            if 'map' in prior['opening'].casefold():
                question = 'Could a map be right about every road and still send you the wrong way?'
            elif question == prior['opening']:
                return prior, 'Already one sentence.'
            return (self._prepared(text, prior['title'], question, prior['id']),
                    'Shortened question')
        if re.search(r'\b(soccer|football)\b', folded) and not text.endswith('?'):
            return (self._prepared(text, 'The last pass', 'It’s the last play. Your best scorer is open, '
                                   'and so is the only teammate who hasn’t touched the ball. Who do you pass to?'),
                    'Passing the ball')
        if text.endswith('?'):
            return self._prepared(text, text[:60], text), 'Your question'
        topic = re.sub(r'^(?:(?:something|a question|what) about |make it about |let’s talk about |try )', '', text,
                       flags=re.IGNORECASE).strip(' .!')
        matches = catalog(topic[:100])
        if matches['matched']:
            item = matches['items'][0]
            return (dict(id=item['id'], title=item['title'], opening=f"{item['situation']} {item['question']}"),
                    'From the collection')
        return (self._prepared(text, topic[:60] or 'Your idea',
                               f'What do you wish you could find out about {topic or "that"}?'),
                'Opening question')

    def _prepared(self, text, title, opening, prior_id=None):
        workshop = self.service.rehearsal.session_starters
        prepared = workshop.prepare_pilot_reply(text, title, opening, prior_id=prior_id, language=self.service.language)
        return dict(prepared['item'], opening=prepared['brief']['opening'])
