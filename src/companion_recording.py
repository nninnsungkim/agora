"""One-time invitation handoff to a family session or isolated adult rehearsal."""
from uuid import uuid4
from .session_preparation import opening_guide


class CompanionRecording:
    def __init__(self, primary, rehearsal):
        self.primary = primary
        self.rehearsal = rehearsal
        self.pending = None
        self.pending_starter = None
        self.pending_setup = None
        self.pending_preparation_id = None
        self.started_saved_handoff = None
        self.family_voice = primary is rehearsal and primary.context_service.family_voice

    def _require_idle(self):
        if self.primary.phase == 'live' or self.rehearsal.phase == 'live':
            raise ValueError('End the current conversation before starting another.')

    def _current_choice(self, selection, child_id):
        if not isinstance(selection, dict) or set(selection) != {'id'} or not isinstance(selection['id'], str):
            raise ValueError('Choose a session invitation.')
        family = self.primary.context_service
        companion = family.companion
        if child_id != companion.child_id or not family.repo.status(family.family_id)['consent']:
            raise ValueError('Open a current invitation from your family space.')
        key = selection['id']
        workshop = self.primary.session_starters
        binding = workshop.dependencies.get(key) or {}
        catalog_choice = (key.startswith('SI_') and binding.get('child_id') == child_id
                          and workshop.rows.get(key, {}).get('catalog_revision'))
        if key.startswith('SP_') or binding.get('plan_edit_draft') or catalog_choice or (
                binding.get('child_id') == child_id and workshop.rows.get(key, {}).get('workbench_ref')):
            brief = self.primary.prepare_starter(selection, child_id=child_id)
            choice = dict(title=brief['title'], opening=(opening_guide(brief) or {}).get('opening',''))
        else:
            choice = companion.current_choice(key)
            if choice is None:
                raise ValueError('This invitation has changed. Return to Explore for the current question.')
            brief = self.primary.prepare_starter(selection, child_id=child_id)
        setup = {key: choice[key] for key in ('title', 'opening')}
        for key in ('language', 'session_guide', 'prepared_investigations', 'investigation', 'inquiry_routes'):
            if brief.get(key):
                setup[key] = brief[key]
        if brief.get('kid_opening'):
            guide = opening_guide(brief)
            setup.update(opening=guide.get('original_opening', guide['opening']), kid_opening=guide['opening'])
        if self.family_voice:
            for key in ('saved_plan', 'plan_preparation', 'educational_opportunity','content_revision',
                        'plan_preferences', 'background_facts', 'parent_briefing',
                        'catalog_id', 'catalog_revision', 'catalog_selector', 'workbench_ref'):
                if key in brief:
                    setup[key] = brief[key]
        return setup, brief

    def _project_setup(self, project_id, child_id):
        from .family.inquiry import project_conversation_context, read_project

        family = self.primary.context_service
        with family.repo.transaction() as connection:
            family.repo._family(connection, family.family_id)
            project = read_project(connection, family.family_id, project_id)
            if project['child_id'] != child_id or project['status'] != 'ACTIVE':
                raise ValueError('PROJECT_NOT_RESUMABLE')
        return dict(title=project['goal'], language=family.language,
                    project_context=project_conversation_context(project))

    def preview_status(self, starter_id):
        """Only the holder of this invitation can read its ready setup."""
        record = self.rehearsal.selected_preparation
        if (not self.pending or starter_id != self.pending[0] or not record
                or record['token'] != self.pending_preparation_id or self.rehearsal.phase == 'live'):
            return dict(status='DISCARDED', in_use=False, opening_guide=None)
        status = self.rehearsal.preparation_status()
        try:
            current = status['status'] != 'DISCARDED' and (not record['is_current'] or record['is_current']())
        except (ValueError, KeyError):
            current = False
        if not current:
            return dict(status='DISCARDED', in_use=False, opening_guide=None)
        material = self.rehearsal.session_preparer.result(record['token'])
        return dict(status, opening_guide=opening_guide(self.pending_setup, material))

    def reviewed_preparation(self, selection, child_id, brief):
        """Only the exact pending preview can contribute its optional preparation."""
        if (self.family_voice or not self.pending or self.pending[1:] != (selection, child_id)
                or self.rehearsal.phase == 'live'):
            return self.primary.reviewed_preparation(brief, child_id)
        record = self.rehearsal.selected_preparation
        if not record or record['token'] != self.pending_preparation_id:
            return self.primary.reviewed_preparation(brief, child_id)
        preview, refs = self.rehearsal.reviewed_preparation(record['brief'], None)
        if not preview.get('plan_preparation'):
            return self.primary.reviewed_preparation(brief, child_id)
        return dict(brief, prepared_investigations=preview['prepared_investigations'],
                    plan_preparation=preview['plan_preparation']), refs

    def _preview(self):
        handoff_id = self.pending[0]
        status = self.preview_status(handoff_id)
        guide = status.pop('opening_guide')
        return dict(starter_id=handoff_id, session_brief=dict(
            schema_version='session.brief.v3',starter_id=handoff_id,**self.pending_setup),
            opening_guide=guide, preparation=status, recording_library=self.rehearsal.context_service.library())

    def prepare(self, payload):
        if self.family_voice and set(payload) == {'project_id', 'child_id'}:
            self._require_idle()
            project_id, child_id = payload['project_id'], payload['child_id']
            setup = self._project_setup(project_id, child_id)
            selection = {'project_id': project_id}
            if not self.pending or self.pending[1:] != (selection, child_id) or self.pending_setup != setup:
                self.pending = (uuid4().hex, selection, child_id)
                self.pending_setup = setup
                self.pending_preparation_id = None
                self.pending_starter = None
            return self._preview()
        if set(payload) != {'starter', 'child_id'}:
            raise ValueError('Choose a session invitation.')
        self._require_idle()
        setup, source_brief = self._current_choice(payload['starter'], payload['child_id'])
        if (self.pending and self.pending[1:] == (payload['starter'],payload['child_id'])
                and self.pending_setup == setup):
            return self._preview()
        if self.family_voice:
            chosen = source_brief
        else:
            workshop = self.rehearsal.session_starters
            with workshop.lock:
                chosen = workshop._remember('', **setup, preferences=source_brief.get('plan_preferences'),
                                            origin='COMPANION_SESSION_STARTER')['brief']
        inputs = self.primary.preparation_inputs(source_brief,child_id=payload['child_id'])
        if not self.family_voice:
            # Fictional demo history must not become an adult participant's
            # remembered family. The selected question is sufficient setup.
            inputs['context'] = ()
        inputs['target_child_id'] = payload['child_id'] if self.family_voice else None
        self.pending_preparation_id = self.rehearsal.warm_preparation(chosen, **inputs)['id']
        handoff_id = uuid4().hex
        self.pending = (handoff_id, payload['starter'], payload['child_id'])
        self.pending_starter = payload['starter'] if self.family_voice else {'id':chosen['starter_id']}
        self.pending_setup = setup
        return self._preview()

    def start(self, payload):
        if (self.family_voice and self.started_saved_handoff
                and payload.get('starter') == {'id':self.started_saved_handoff[0]}
                and payload.get('adult_script_consent') is True and payload.get('input_kind')=='ADULT_AUDIO'):
            _, selection, child = self.started_saved_handoff
            return self.primary.begin_context(dict(payload, child_id=child, child_assent=True, starter=selection))
        self._require_idle()
        if self.pending is None or payload.get('starter') != {'id': self.pending[0]}:
            raise ValueError('Open the current session invitation before recording.')
        if payload.get('input_kind') != 'ADULT_AUDIO' or payload.get('adult_script_consent') is not True:
            raise ValueError('Confirm that everyone taking part agrees before recording.' if self.family_voice else
                             'Confirm that all adults agree before recording.')
        _, selection, child_id = self.pending
        project_id = selection.get('project_id')
        if project_id:
            selected = self._project_setup(project_id, child_id)
        else:
            selected, _ = self._current_choice(selection, child_id)
        if selected != self.pending_setup:
            raise ValueError('This project changed. Open it again to start a conversation.' if project_id else
                             'This invitation has changed. Choose it again before recording.')
        if self.family_voice:
            started = self.primary.begin_context(dict(
                adult_script_consent=True,input_kind='ADULT_AUDIO',child_id=child_id,
                child_assent=True,starter=None if project_id else selection,
                project_id=project_id,topic=selected['title'] if project_id else None,
                allow_knowledge_lookup=payload.get('allow_knowledge_lookup') is True,
                **{key:payload[key] for key in ('share_recording_transcript','share_session_review') if key in payload}))
            if not project_id and selection['id'].startswith('SP_'):
                self.started_saved_handoff = self.pending
            self.pending = None
            return started
        started = self.rehearsal._begin_context(dict(
            adult_script_consent=True, input_kind='ADULT_AUDIO',
            starter=self.pending_starter,
            share_recording_transcript=payload.get('share_recording_transcript') is True,
            share_session_review=payload.get('share_session_review') is True,
        ), language=self.primary.context_service.language)
        self.pending = None
        return started
