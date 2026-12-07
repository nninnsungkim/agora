"""Application-owned Family Context and the existing Guided engine integration."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from dataclasses import fields
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import RLock
from time import monotonic
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from .repository import Repository, ContextError, stable, ref, now
from .compiler import CompilerWorker
from .context_evidence import observed_at
from .evidence import NATIVE_POLICY, distinct_source_refs, reliable_source
from .review_plan import follow_up_refs, follow_up_sources
from ..ede.state import ConversationState
from ..ede.engine import Engine
from ..ede.delivery_timing import dispatch_slot
from ..ede.guided_reasoner import DisabledReasoner
from ..ede.reasoner import ProviderError
from ..ede.session_review import generate_review, review_input
from ..coaching_jobs import CoachingJobs
from ..iphone_experiment import Rehearsal, ROLE_SOURCE, STT_MODE, TOPIC
from ..speech_errors import SpeechUnavailable
from ..guided_events import parent_memory_command
from .memory_inputs import spoken_highlight


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'))


def onboarding_library(language, *, family_voice, uses_recording_preferences):
    """First-visit state, also available before the public beta creates storage."""
    view = dict(consent=False, language=language, people=[], sources=[], claims=[], entities=[],
                links=[], jobs=[], version=0)
    if family_voice:
        view.update(family_voice=True, companion_pilot=True,
                    uses_recording_preferences=uses_recording_preferences)
    return view


class FamilyService:
    def __init__(self,repository,family_id,*,compiler=None,reasoner=None,assistant=None,transcribe=None,
                 vault_path=None,vault_child_id=None,recording_test=False,timely_sessions=None,family_voice=False,
                 prepare_sessions=False, guided_pilot=False, planning_budget_path=None):
        self.repo=repository;self.family_id=family_id
        from .planning_budget import PlanningBudget
        self.planning_budget = PlanningBudget(repository, shared_path=planning_budget_path)
        from .child_memory import ChildNotebook
        self.notebook=ChildNotebook(self)
        self.recording_test=recording_test
        if family_voice and (recording_test or getattr(transcribe, 'mode', None) != 'SONIOX_STT_LIVE_SERVICE'):
            raise ValueError('Family voice requires Soniox and the consent-scoped family store.')
        self.family_voice=family_voice
        self.recording_probe_lock=RLock()
        if guided_pilot and not family_voice:
            raise ValueError('The Guided pilot requires the family voice path.')
        self.guided_pilot = guided_pilot
        self.companion=None
        from .saved_plans import SavedPlans
        self.plans = SavedPlans(self)
        from .planning_dialogue import PlanningDialogue
        self.planning_dialogue = PlanningDialogue(self)
        self.worker=CompilerWorker(repository,compiler,family_id)
        self.assistant=assistant
        self.vault=None
        if vault_path is not None:
            from .vault import LocalVault
            self.vault=LocalVault(repository,family_id,vault_path,vault_child_id)
        from .inquiry import InquiryProjects
        self.projects=InquiryProjects(repository,family_id,getattr(reasoner,'provider',None),
            share_artifact_text=os.environ.get('AGORA_PROJECT_ARTIFACT_ZDR_VERIFIED') == '1')
        if transcribe is None:
            from ..xai_live import DisabledSpeech
            transcribe=DisabledSpeech()
        self.rehearsal=ContextRehearsal(self,transcribe=transcribe,reasoner=reasoner,
                                        timely_sessions=timely_sessions,prepare_sessions=prepare_sessions)
        self.worker.live_session=lambda: self.rehearsal.phase=='live' or (
                getattr(self.companion,'recording',None) is not None and self.companion.recording.phase=='live')
        if self.vault:
            self.vault.live_session=self.worker.live_session

    @property
    def language(self):
        return self.repo.language(self.family_id)

    @property
    def uses_recording_preferences(self):
        return self.family_voice and not self.guided_pilot

    @staticmethod
    def validate_recording_preferences(choices):
        if (not isinstance(choices, dict) or set(choices) != {'coaching', 'review'}
                or any(type(value) is not bool for value in choices.values())):
            raise ContextError('Choose which recording features to use.')

    def save_recording_preferences(self, choices):
        if not self.uses_recording_preferences or self.rehearsal.phase == 'live':
            raise ContextError('Change recording settings between conversations.')
        self.validate_recording_preferences(choices)
        return dict(recording_preferences=self.repo.set_recording_choices(self.family_id, choices))

    def set_language(self, payload):
        if set(payload) != {'language'} or payload['language'] not in ('en', 'ko'):
            raise ContextError('Choose English or Korean.')
        if payload['language'] != self.language:
            recorder = getattr(self.companion, 'recording', None)
            if self.rehearsal.phase == 'live' or (recorder and recorder.phase == 'live'):
                raise ContextError('대화를 마친 뒤 언어를 변경해 주세요.' if self.language == 'ko'
                                   else 'Finish this conversation before changing the language.')
            self.repo.set_language(self.family_id, payload['language'])
            self.invalidate_preparation()
            self.rehearsal.session_starters.clear()
            if self.companion:
                self.companion.clear()
        return dict(language=self.language)

    def invalidate_preparation(self,source_ids=None):
        from .planning_voice import stop_planning_voice
        stop_planning_voice(self)
        apps = [self.rehearsal]
        recording = getattr(self.companion, 'recording', None)
        if recording is not None and recording not in apps:
            apps.append(recording)
        for app in apps:
            if source_ids is not None and not any(r['source_id'] in source_ids
                    for record in (app.selected_preparation,app.active_preparation) if record
                    for r in (record.get('binding') or {}).get('source_refs',())):
                continue
            app.discard_session_preparation()

    def set_child_age(self, payload):
        if set(payload) != {'child_id', 'age'}:
            raise ContextError('Choose a child and enter their age.')
        child_id, age = payload['child_id'], payload['age']
        recorder = getattr(self.companion, 'recording', None)
        if self.rehearsal.phase == 'live' or (recorder and recorder.phase == 'live'):
            raise ContextError('Finish the conversation before changing your child’s age.')
        previous = self.repo.child_age(self.family_id, child_id)
        self.repo.set_child_age(self.family_id, child_id, age)
        if previous != age:
            self.invalidate_preparation()
        return dict(child_id=child_id, age=age)

    def onboard(self,payload, *, initial_language=None):
        if self.vault:
            with self.vault.lock:
                return self._onboard(payload, initial_language)
        return self._onboard(payload, initial_language)

    @classmethod
    def validate_setup(cls, payload, *, family_voice, uses_recording_preferences):
        consent = payload.get('context_consent_active')
        if type(consent) is not bool:
            raise ContextError('INVALID_CONSENT')
        first = payload.get('first_session')
        if 'recording_preferences' in payload:
            if not consent or not uses_recording_preferences:
                raise ContextError('Choose which recording features to use.')
            cls.validate_recording_preferences(payload['recording_preferences'])
        if 'first_session' in payload:
            from ..conundrums import INTERESTS
            if (not consent or not family_voice or not isinstance(first, dict)
                    or set(first) != {'age', 'interest'}
                    or first['age'] is not None and (type(first['age']) is not int or not 4 <= first['age'] <= 11)
                    or not isinstance(first['interest'], str)
                    or first['interest'] and first['interest'] not in INTERESTS):
                raise ContextError('Choose an age from 4 to 11 and a topic, or skip either question.')
        if consent:
            for field in ('parent_name', 'child_name'):
                name = payload.get(field)
                if name and (not isinstance(name, str) or not 1 <= len(name.strip()) <= 100):
                    raise ContextError('INVALID_PERSON')

    def _onboard(self, payload, initial_language):
        self.validate_setup(payload, family_voice=self.family_voice,
                            uses_recording_preferences=self.uses_recording_preferences)
        consent = payload['context_consent_active']
        policy = 2 if self.family_voice else 1
        first = payload.get('first_session')
        recording = payload.get('recording_preferences')
        if consent is False:
            self.repo.configure(self.family_id, False, policy_version=policy)
            self.invalidate_preparation()
            self.projects.clear_directions()
            self.rehearsal.forget()
            self.rehearsal.session_starters.clear()
            if self.companion: self.companion.clear()
            if self.vault: self.vault.sync_once()
            return dict(consent=False,deleted=True)
        with self.repo.plan_transaction():
            was_active = self.repo.status(self.family_id)['consent']
            self.repo.configure(self.family_id, consent, policy_version=policy)
            if not was_active and initial_language is not None:
                self.repo.set_language(self.family_id, initial_language)
            if recording is not None:
                self.repo.set_recording_choices(self.family_id, recording)
            people = self.repo.listing(self.family_id)['people']
            korean = self.language == 'ko'
            if not people:
                parent = payload.get('parent_name') or ('보호자' if korean else 'Parent')
                self.repo.add_person(self.family_id, 'PARENT', parent, stable(self.family_id, 'owner'))
            child_name = payload.get('child_name') or (('아이' if korean else 'Child') if first else None)
            if child_name and not any(person['kind']=='CHILD' for person in people):
                child_id = self.vault.child if self.vault else (
                    self.companion.child_id if self.family_voice and self.companion else payload.get('child_id'))
                child = self.repo.add_person(self.family_id, 'CHILD', child_name, child_id)
                if first and first['age'] is not None:
                    self.repo.set_child_age(self.family_id, child['id'], first['age'])
        if first and not was_active and self.companion:
            self.companion.first_interest = first['interest']
        return self.library()

    def library(self,subject_id=None,cursor=None,limit=100):
        if self.recording_test:
            return dict(consent=False,language=self.language,recording_test=True,coach_available=self.rehearsal.reasoner is not None,
                        session_review_available=self.rehearsal.can_review(),
                        speech=self.rehearsal.speech_readiness(self.language))
        if not self.repo.status(self.family_id)['consent']:
            return onboarding_library(self.language, family_voice=self.family_voice,
                                      uses_recording_preferences=self.uses_recording_preferences)
        data=self.repo.listing(self.family_id,subject_id=subject_id,limit=500)
        data['projects_available'] = True
        data['project_handoff_available'] = True
        data['project_challenges_available'] = True
        data['project_directions_available'] = self.projects.provider is not None
        data['language']=self.language
        data['voice_note_available'] = callable(getattr(self.rehearsal.transcribe, 'voice_note', None))
        data.update(self.repo.page_sources(self.family_id,subject_id=subject_id,cursor=cursor,limit=limit))
        data['compiler_mode']=self.worker.compiler.mode
        data['search_mode']='POSTGRES_FTS' if self.repo.engine.dialect.name=='postgresql' else 'SQLITE_TEST_SEARCH'
        if self.companion:
            data.update(companion_pilot=True, companion_child_id=self.companion.child_id)
        if self.family_voice:
            data.update(family_voice=True,inline_recording_setup=True,coach_available=self.rehearsal.reasoner is not None,
                        knowledge_lookup_available=getattr(self.rehearsal.reasoner,'search_provider',None) is not None,
                        session_review_available=self.rehearsal.can_review(),speech=self.rehearsal.speech_readiness(self.language))
            if self.guided_pilot:
                data.update(guided_pilot=True)
            if self.uses_recording_preferences:
                data.update(uses_recording_preferences=True,
                            recording_preferences=self.repo.recording_choices(self.family_id))
        if self.vault: data['vault']=self.vault.info()
        return data

    def coaching_readiness(self):
        provider=getattr(self.rehearsal.reasoner,'provider',None)
        if not (self.recording_test or self.family_voice) or not hasattr(provider,'check_connection'):
            return dict(enabled=False,code='COACH_NOT_CONFIGURED',message='Live coaching is not configured for this trial.')
        return provider.check_connection()

    def recording_readiness(self, payload):
        """Connection checks only. Neither provider receives audio or a transcript."""
        if (not self.family_voice or not isinstance(payload, dict) or set(payload) != {'coaching'}
                or type(payload['coaching']) is not bool):
            raise ContextError('Open a family recording to check its connection.')
        with self.recording_probe_lock:
            if not self.repo.status(self.family_id)['consent'] or self.rehearsal.phase == 'live':
                raise ContextError('Open a family recording to check its connection.')
            language = self.language
            if not payload['coaching']:
                return dict(audio=self.rehearsal.speech_readiness(language, verify=True))
            with ThreadPoolExecutor(max_workers=2) as workers:
                audio = workers.submit(self.rehearsal.speech_readiness, language, verify=True)
                coaching = workers.submit(self.coaching_readiness)
                return dict(audio=audio.result(), coaching=coaching.result())

    def _starter_context(self, child_id, seed='', *, include_recent_turns=True):
        if self.recording_test or child_id is None:
            return []
        from .starter_context import starter_context
        return starter_context(self.repo, self.family_id, child_id, seed,
                               include_recent_turns=include_recent_turns)

    def generate_starters(self, payload):
        workshop = self.rehearsal.session_starters
        request = dict(payload)
        child_id = request.pop('child_id', None)
        previous_id = request.pop('previous_starter_id', None)
        seed = workshop._text(request)
        recording = self.companion.recording if self.companion else None
        active = self.rehearsal.phase=='live' or (recording is not None and recording.phase=='live')
        previous = None
        if previous_id is not None:
            if not isinstance(previous_id, str) or not re.fullmatch(r'SI_[0-9a-f]{24}', previous_id):
                raise ValueError('Choose a current session draft to revise.')
            brief = self.rehearsal.prepare_starter({'id': previous_id}, child_id=child_id)
            if brief['origin'] != 'AI_CREATED_SESSION':
                raise ValueError('Choose a current session draft to revise.')
            previous = dict(id=previous_id, **brief)
        return workshop.generate(request, active=active, child_id=child_id,
                                 context=self._starter_context(child_id, seed),
                                 previous_invitation=previous, language=self.language)

    def recommend_starters(self, child_id, *, today=''):
        from .companion_fixture import PILOT_FAMILY, PILOT_CHILD
        from .session_feed import recent_selections, recommendations, revisited_sources
        from .starter_context import starter_context
        context = [] if self.recording_test else starter_context(self.repo, self.family_id, child_id, for_feed=True)
        selected = recent_selections(self.repo, self.family_id, child_id) if not self.recording_test else set()
        revisited = revisited_sources(self.repo, self.family_id, child_id, context)
        first_interest = self.companion.first_interest if self.companion and self.companion.child_id == child_id else None
        from .workbench_evidence import recent
        workbench = recent(self.repo, self.family_id, child_id) if getattr(self, 'workbench_enabled', False) and not today else ()
        return recommendations(self.rehearsal.session_starters, child_id, context, selected, revisited, workbench=workbench,
                               language=self.language, first_interest=first_interest, today=today,
                               fictional_demo=self.family_id == PILOT_FAMILY and child_id == PILOT_CHILD)

    def note(self,payload):
        kind=payload.get('kind','PARENT_NOTE')
        if kind=='TRANSCRIPT': raise ContextError('USE_SESSION_EVENTS_FOR_TRANSCRIPT')
        rid=payload.get('record_id')
        if rid:
            if type(payload.get('revision')) is not int: raise ContextError('SOURCE_REVISION_REQUIRED')
            old=self.repo.source(self.family_id,rid)
            if old['data'].get('origin')=='OBSIDIAN_MARKDOWN': raise ContextError('EDIT_ORIGINAL_IN_VAULT')
            if old['revision']!=payload['revision']: raise ContextError('SOURCE_REVISION_CONFLICT')
            if old['kind']=='TRANSCRIPT':
                app=self.rehearsal;tid=old['data'].get('turn_id')
                if app.engine and app.phase=='live' and app.engine.state.session_id==old['session_id'] and tid in app.engine.state.turns:
                    self.invalidate_preparation({rid})
                    turn=app.engine.state.turns[tid]
                    if app.coaching_jobs:app.coaching_jobs.discard_context_work()
                    app.correct(old['session_id'],dict(turn_id=tid,transcript_version=turn['transcript_version'],
                        text=payload['text'],speaker=turn['speaker']))
                    return self.repo.source(self.family_id,rid)
                old['data']=dict(old['data'],text=payload['text'],transcript_status='CORRECTED',
                    source='PARENT_CORRECTED_TRANSCRIPT',asr_confidence=None,
                    transcript_version=old['data'].get('transcript_version',1)+1)
            invalidated={rid}
            if old['kind'] == 'WORKBENCH_MESSAGE':
                result = self.repo.correct_workbench_source(self.family_id, rid, payload['revision'],
                                                            payload.get('text'), invalidated)
            else:
                result = self.repo.put_source(self.family_id,external_key=old['external_key'],
                    text_value=payload.get('text'),kind=old['kind'],subject_id=old['subject_id'],
                    session_id=old['session_id'],occurred_at=old['occurred_at'],data=old['data'],
                    event_id=payload.get('event_id'),expected_revision=payload.get('revision'),invalidated=invalidated)
            # A later conversation/review may cite this older source too.
            self.rehearsal.invalidate_review()
            self.invalidate_preparation(invalidated)
            self.rehearsal.forget_sources(invalidated)
            self.rehearsal.refresh_context()
            return result
        people=self.repo.listing(self.family_id)['people']
        subject=payload.get('subject_id')
        if not subject and kind in ('PHILOSOPHY','PARENT_NOTE','VOICE_NOTE'):
            subject=next(p['id'] for p in people if p['kind']=='PARENT')
        if kind=='PHILOSOPHY' and not any(p['id']==subject and p['kind']=='PARENT' for p in people):
            raise ContextError('PHILOSOPHY_REQUIRES_PARENT_SUBJECT')
        return self.repo.put_source(self.family_id,external_key='note:'+str(payload.get('event_id') or uuid4().hex),
            text_value=payload.get('text'),kind=kind,subject_id=subject,
            occurred_at=payload.get('occurred_at'),data=dict(origin='PARENT_INPUT',basis='PARENT_REPORTED'),
            event_id=payload.get('event_id'))

    def erase(self,payload):
        old=self.repo.source(self.family_id,payload.get('record_id'),for_erasure=True)
        if old['data'].get('origin')=='OBSIDIAN_MARKDOWN': raise ContextError('EDIT_ORIGINAL_IN_VAULT')
        affected=self.repo.erase_source(self.family_id,old['id'],payload.get('revision'))
        self.invalidate_preparation(affected)
        app=self.rehearsal
        app.invalidate_review()
        if app.engine:
            state=app.engine.state
            tid=old['data'].get('turn_id') if old['session_id']==state.session_id else None
            if tid:
                app._erased_turns.add(tid)
                state.turns.pop(tid,None)
                state.events=[e for e in state.events if e.get('turn_id')!=tid]
                from ..ede.inquiry_routes import forget_evidence
                forget_evidence(state, tid)
            app.forget_sources(affected, turn_id=tid)
            app.closed_stream=None
            app.refresh_context()
        return dict(deleted=True)

    def read_source(self,payload):
        record=self.repo.source(self.family_id,payload.get('record_id'))
        if 'child_id' in payload and record['kind']=='WORKBENCH_MESSAGE' and record['subject_id']!=payload['child_id']:
            raise ContextError('SOURCE_NOT_FOUND')
        if payload.get('revision') is not None and payload['revision']!=record['revision']:
            raise ContextError('SOURCE_REVISION_CONFLICT')
        return record

    def voice_note(self,audio,subject_id,kind):
        if self.rehearsal.phase=='live':raise ContextError('END_CONVERSATION_BEFORE_RECORDING_NOTE')
        people=self.repo.listing(self.family_id)['people']
        if kind not in ('PARENT_NOTE','PHILOSOPHY','GROWTH_OBSERVATION','VOICE_NOTE','OPEN_QUESTION','CHILD_REFLECTION'):
            raise ContextError('INVALID_VOICE_NOTE_KIND')
        if not any(p['id']==subject_id for p in people): raise ContextError('PERSON_NOT_IN_FAMILY')
        if kind=='PHILOSOPHY' and not any(p['id']==subject_id and p['kind']=='PARENT' for p in people):
            raise ContextError('PHILOSOPHY_REQUIRES_PARENT_SUBJECT')
        speech=self.rehearsal.transcribe
        if not speech.readiness()['enabled'] or not hasattr(speech,'voice_note'):
            raise ContextError('AUDIO_READINESS_REQUIRED')
        if kind in ('OPEN_QUESTION','CHILD_REFLECTION'):
            self.repo.person(self.family_id,subject_id,'CHILD')
        options={'language':self.language} if speech.mode=='SONIOX_STT_LIVE_SERVICE' else {}
        if kind=='CHILD_REFLECTION':
            options['seconds']=10
        result=speech.voice_note(audio,**options)
        if kind in ('OPEN_QUESTION','CHILD_REFLECTION'):
            return dict(text=result['text'],saved=False)
        # No native accuracy confidence exists. Keep this attributable, not verified profile truth.
        return self.repo.put_source(self.family_id,external_key='voice:'+uuid4().hex,text_value=result['text'],kind=kind,
            subject_id=subject_id,
            data=dict(origin='PARENT_VOICE_NOTE',asr_quality='UNMEASURED',source=result['source']))

    def pack(self,child_id=None,topic=None,exclude_session=None,parent_id=None,*,preferred_source_refs=(),project_pack=None,
             workbench_ref=None):
        from .context_evidence import historical_transcript_ids, relevance, source_order, specific_terms, surrounding_source_ids
        from .vault_context import parent_document, vault_excerpt
        from .child_memory import PROFILE, memory_items, normalized
        from .context_evidence import tag_terms
        from .session_pack import attach_child_context
        data=self.repo.listing(self.family_id,limit=1000)
        if child_id and len(data['sources'])==1000:
            # A parent's standing exclusion survives a busy family's rolling evidence window.
            from .models import sources
            from sqlalchemy import select
            known={s['id'] for s in data['sources']}
            with self.repo.transaction() as conn:
                protected=conn.execute(select(sources).where(sources.c.family_id==self.family_id,
                    sources.c.subject_id==child_id,sources.c.deleted.is_(False),
                    sources.c.data['origin'].as_string()=='FAMILY_NOTEBOOK')).mappings()
                data['sources'].extend(dict(r) for r in protected if r['id'] not in known)
        parent_id=parent_id or stable(self.family_id,'owner')
        subjects={parent_id}
        if child_id: subjects.add(child_id)
        valid_now=now()
        historical=historical_transcript_ids(self.repo,self.family_id,data['sources'],child_id,parent_id,
                                            exclude_session=exclude_session,at=valid_now)
        eligible={s['id']:s for s in data['sources'] if (exclude_session is None or s['session_id']!=exclude_session) and
            s['occurred_at']<=valid_now and (s['kind']!='TRANSCRIPT' or s['id'] in historical) and
            (s['subject_id'] in subjects or (s['subject_id'] is None and s['kind']!='TRANSCRIPT')) and reliable_source(s)}
        query=specific_terms(topic or '')
        memory=memory_items(data,child_id,at=valid_now) if child_id else []
        parent_edits=[s for s in eligible.values() if s['subject_id']==child_id and
                      s['data'].get('origin')=='FAMILY_NOTEBOOK' and s['data'].get('replaces')]
        hidden_refs={r['source_id'] for s in parent_edits for r in s['data'].get('source_refs',())}
        hidden_texts={s['data']['replaces'][1] for s in parent_edits}
        def finish(value):
            if child_id:
                protected_notes={sid for sid,row in eligible.items()
                                 if row['data'].get('origin')=='FAMILY_NOTEBOOK'}
                if hidden_refs or protected_notes:
                    value['records'] = [r for r in value['records'] if normalized(r['text']) not in hidden_texts
                        and not any(ref['source_id'] in hidden_refs or ref['source_id'] in protected_notes
                                    for ref in r['source_refs'])]
                    ids={r['record_id'] for r in value['records']}
                    value['source_manifest']=[r for r in value['source_manifest'] if r['context_source_id'] in ids]
                    kept={ref['source_id'] for entry in value['source_manifest'] for ref in entry['source_refs']}
                    value['evidence']=[r for r in value['evidence'] if r['id'] in kept]
                    if hidden_refs and value.get('project_context'):
                        value.pop('project_context')
                attach_child_context(value,memory,eligible,age=self.repo.child_age(self.family_id,child_id),
                                     language=self.language,topic=topic,hidden_sources=hidden_refs)
            if workbench_ref and child_id:
                from .inquiry import valid_sources
                from .workbench_evidence import KIND, reference
                selected = {key: workbench_ref[key] for key in ('source_id', 'revision')}
                with self.repo.transaction() as c:
                    rows = valid_sources(c, self.family_id, [selected], child_id=child_id)
                if rows and rows[0]['kind'] == KIND and reference(rows[0]) == workbench_ref:
                    source = rows[0]
                    rid = 'src:' + source['id']
                    excerpt = source['text'][:600]
                    value['records'].insert(0, dict(record_id=rid, record_kind=KIND, text=excerpt,
                        basis='SOURCE_STATEMENT', source_refs=[selected], workbench_ref=workbench_ref))
                    value['source_manifest'].insert(0, dict(context_source_id=rid, source_refs=[selected]))
                    value['evidence'].insert(0, dict(id=source['id'], revision=source['revision'],
                        text=excerpt, subject_id=child_id, kind=KIND, occurred_at=source['occurred_at']))
            return dict(value,version=sha256(canonical(value).encode()).hexdigest(),repository_version=data['version'])
        if project_pack is not None:
            return finish({key:project_pack[key] for key in ('records','source_manifest','evidence','project_context')
                           if key in project_pack})
        promoted={cid for item in memory if item['promotable'] for cid in item.get('claim_ids',())}
        source_terms={sid:specific_terms(source['text']) for sid,source in eligible.items()}
        preferred={r['source_id'] for r in preferred_source_refs
                   if r['source_id'] in eligible and eligible[r['source_id']]['revision']==r['revision']}
        matched=preferred | {sid for sid,terms in source_terms.items() if relevance(query,terms)}
        def source_text(source):
            if not parent_document(source):
                return source['text']
            if source['kind']=='PHILOSOPHY':
                return vault_excerpt(source['text'],set(),limit=1600)
            return (vault_excerpt(source['text'],query) or
                    vault_excerpt(source['text'],set()))

        compiled=[];manifest=[];used=set();budget=0;evidence_chars=0;reference_count=0
        vault_ids=set()
        historical_only={r['source_id'] for claim in data['claims'] if claim['valid_to'] and claim['valid_to']<=valid_now
                         for r in claim['source_refs']}
        from .starter_context import past_session_context
        summaries={row['claim']['id']:row for row in past_session_context(self.repo,self.family_id,child_id,
                    parent_id=parent_id,exclude_session=exclude_session)}
        rows=[claim for claim in data['claims'] if claim['kind'] not in ('SESSION_SUMMARY','SESSION_TOPIC')]
        rows.extend(summary['claim'] for summary in summaries.values())
        ranked=[]
        for claim in rows:
            if (claim['basis']=='INFERRED' or claim['kind'] in PROFILE) and claim['id'] not in promoted:
                continue
            summary=summaries.get(claim['id'])
            if ((summary is None and claim['subject_id'] not in subjects) or
                    (claim['valid_to'] and claim['valid_to']<=valid_now)): continue
            if claim['valid_from'] and claim['valid_from']>valid_now: continue
            refs=claim['source_refs']
            if not refs or any(r['source_id'] not in eligible or eligible[r['source_id']]['revision']!=r['revision'] for r in refs): continue
            ids={r['source_id'] for r in refs}
            philosophy=claim['kind']=='PARENT_PHILOSOPHY' and claim['basis']=='EXPLICIT'
            if philosophy and (claim['subject_id']!=parent_id or any(parent_document(eligible[sid]) and
                    eligible[sid]['kind']!='PHILOSOPHY' for sid in ids)):
                continue
            terms = specific_terms(claim['text']) | tag_terms(claim)
            for sid in ids:
                if not parent_document(eligible[sid]):
                    terms |= source_terms[sid]
            score=relevance(query,terms)
            if topic is not None and not (ids & preferred or score or philosophy): continue
            date = max(observed_at(eligible[sid]) or '' for sid in ids)
            ranked.append(((bool(ids & preferred), philosophy, score, date),claim))
        for _,claim in sorted(ranked,key=lambda entry:entry[0],reverse=True):
            summary=summaries.get(claim['id'])
            refs=claim['source_refs']
            from_vault={r['source_id'] for r in refs if parent_document(eligible[r['source_id']])}
            if from_vault & vault_ids or len(vault_ids | from_vault)>2: continue
            added=sum(len(source_text(eligible[r['source_id']])) for r in refs if r['source_id'] not in used)
            if (budget+len(claim['text'])>12000 or evidence_chars+added>14000 or len(compiled)>=20 or
                    reference_count+len(refs)>60):continue
            cid='ctx:'+claim['id']
            item=dict(record_id=cid,record_kind='PAST_SESSION_CONTEXT' if summary else claim['kind'],subject_id=claim['subject_id'],
                text=claim['text'],basis=('PARENT_REPORTED' if claim['kind']!='PARENT_PHILOSOPHY' and
                    claim['basis']!='INFERRED' and all(parent_document(eligible[r['source_id']]) for r in refs)
                    else claim['basis']),valid_from=claim['valid_from'] if any(observed_at(eligible[r['source_id']])
                    for r in refs) else None,valid_to=claim['valid_to'],source_refs=refs)
            if summary:item['origin_session_id']=summary['session_id']
            compiled.append(item);manifest.append(dict(context_source_id=cid,source_refs=refs))
            vault_ids.update(from_vault)
            used.update(r['source_id'] for r in refs);budget+=len(claim['text']);evidence_chars+=added;reference_count+=len(refs)
        neighbors=surrounding_source_ids(data['sources'],matched|used,set(eligible))
        relevant_transcripts = matched | neighbors
        # Uncompiled notes and relevant original evidence remain usable; don't pretend extraction succeeded.
        originals=sorted(eligible.values(),key=lambda s:(s['id'] in matched,s['id'] in neighbors,
                         s['kind']=='PHILOSOPHY',observed_at(s) or ''),reverse=True)
        evidence=[]
        for source in originals:
            if len(manifest)>=24: break
            if source['id'] in historical_only: continue
            if source['id'] in used or (source['kind']=='TRANSCRIPT' and source['id'] not in relevant_transcripts): continue
            if topic is not None and source['id'] not in relevant_transcripts and source['kind']!='PHILOSOPHY': continue
            vault_source=parent_document(source)
            if vault_source and len(vault_ids)>=2: continue
            if vault_source and source['kind']!='PHILOSOPHY' and topic is not None and source['id'] not in preferred:
                if not relevance(query,specific_terms(vault_excerpt(source['text'],query))): continue
            original = source_text(source)
            if not original or budget+len(original)>20000 or evidence_chars+len(original)>14000: continue
            cid='src:'+source['id']
            kind = 'PARENT_PHILOSOPHY' if vault_source and source['kind']=='PHILOSOPHY' else source['kind']
            basis = 'EXPLICIT' if kind=='PARENT_PHILOSOPHY' else 'PARENT_REPORTED' if vault_source else 'SOURCE_STATEMENT'
            evidence.append(dict(record_id=cid,record_kind=kind,subject_id=source['subject_id'],
                text=original,basis=basis,
                occurred_at=observed_at(source),source_refs=[ref(source)]))
            if vault_source: vault_ids.add(source['id'])
            if source['kind']=='TRANSCRIPT':evidence[-1]['origin_session_id']=source['session_id']
            manifest.append(dict(context_source_id=cid,source_refs=[ref(source)]));budget+=len(original)
            evidence_chars+=len(original)
        # Attach exact evidence excerpts to compiled records; lineage is not just an opaque ID.
        cited={r['source_id'] for entry in manifest for r in entry['source_refs']}
        source_rows=[dict(id=s['id'],revision=s['revision'],text=source_text(s),occurred_at=observed_at(s),
            subject_id=s['subject_id'],kind=s['kind'],data={k:s['data'].get(k) for k in ('speaker','input_kind','asr_confidence','source')})
            for s in sorted((eligible[sid] for sid in cited),key=source_order)]
        value=dict(records=compiled+evidence,source_manifest=manifest,evidence=source_rows)
        while value['records'] and len(canonical(value))>60000:
            dropped=value['records'].pop()['record_id']
            value['source_manifest']=[entry for entry in value['source_manifest'] if entry['context_source_id']!=dropped]
            remaining={r['source_id'] for entry in value['source_manifest'] for r in entry['source_refs']}
            value['evidence']=[row for row in value['evidence'] if row['id'] in remaining]
        # Budget admission keeps direct matches ahead of contextual neighbors;
        # the admitted raw exchange is then presented in conversation order.
        originals=[row for row in value['records'] if row['record_id'].startswith('src:')]
        value['records']=[row for row in value['records'] if not row['record_id'].startswith('src:')]+sorted(
            originals,key=lambda row:source_order(eligible[row['source_refs'][0]['source_id']]))
        return finish(value)

    def ask(self,payload):
        query=payload.get('question','')
        subject=payload.get('subject_id')
        if subject and not any(p['id']==subject for p in self.repo.listing(self.family_id)['people']):
            raise ContextError('PERSON_NOT_IN_FAMILY')
        params=dict(subject_id=subject,since=payload.get('since'),until=payload.get('until'))
        if self.assistant:
            language=self.language
            plan=self.assistant.plan(query,language=language)
            query=plan['query'];params.update(since=params['since'] or plan['since'],until=params['until'] or plan['until'])
        results=self.repo.search(self.family_id,query,**params)
        source_ids=set()
        for item in results:
            record=item['record']
            source_ids.update([record['id']] if item['kind']=='source' else [r['source_id'] for r in record['source_refs']])
        evidence=[self.repo.source(self.family_id,sid) for sid in source_ids]
        if not evidence: return dict(status='NO_EVIDENCE',answer=None,sources=[],results=[])
        if self.assistant:
            answer=self.assistant.answer(payload['question'],evidence,language=language)
            if not set(answer['source_ids'])<=source_ids or (answer['answer'] and not answer['source_ids']):
                raise ContextError('INVALID_HISTORY_ANSWER_EVIDENCE')
            return dict(status='REAL_LLM_ANSWER',answer=answer['answer'],sources=evidence,results=results)
        return dict(status='EVIDENCE_ONLY_LLM_NOT_CONFIGURED',answer=None,sources=evidence,results=results)

    def export(self):
        data=self.repo.listing(self.family_id,limit=10000)
        output=BytesIO()
        def note(title,rid,body):
            return '---\nid: '+json.dumps(rid)+'\ntitle: '+json.dumps(title,ensure_ascii=False)+'\n---\n\n'+body+'\n'
        with ZipFile(output,'w',ZIP_DEFLATED) as archive:
            archive.writestr('README.md', '# Agora Family Context\n\nVersioned text export. Edits here do not sync to Agora.\nRaw audio is not included.\n')
            for person in data['people']:
                relevant=[s for s in data['sources'] if s['subject_id']==person['id']]
                archive.writestr('People/'+person['id']+'.md',note(person['name'],person['id'],
                    '# '+person['name']+'\n\n'+'\n'.join('[[../Sources/'+s['id']+'|'+s['kind']+']]' for s in relevant)))
            source_ids={s['id'] for s in data['sources']}
            for source in data['sources']:
                related=[r for r in data['links'] if source['id'] in (r['from_id'],r['to_id'])]
                body='# '+source['kind']+'\n\n'+source['text']+'\n\nOccurred: '+(observed_at(source) or 'Unknown')+'\n\nRevision: '+str(source['revision'])
                if source['subject_id']: body+='\n\n[[../People/'+source['subject_id']+']]' 
                for relation in related:
                    target=relation['to_id'] if relation['from_id']==source['id'] else relation['from_id']
                    if relation['relation']=='REBASED_FROM' and target not in source_ids:
                        body+='\n\nOriginal record ID: '+target+' (transcript expired)'
                    else:
                        folder='../Sources/' if target in source_ids else '../Entities/'
                        body+='\n\n'+relation['relation']+': [['+folder+target+']]'
                archive.writestr('Sources/'+source['id']+'.md',note(source['kind'],source['id'],body))
            for entity in data['entities']:
                if entity['kind'] in ('PARENT','CHILD'): continue
                archive.writestr('Entities/'+entity['id']+'.md',note(entity['name'],entity['id'],
                    '# '+entity['name']+'\n\n'+'\n'.join('[[../Sources/'+r['source_id']+']] (revision '+str(r['revision'])+')' for r in entity['source_refs'])))
            for claim in data['claims']:
                body=claim['text']+'\n\nBasis: '+claim['basis']+'\n\n'+'\n'.join('[[../Sources/'+r['source_id']+']] (revision '+str(r['revision'])+')' for r in claim['source_refs'])
                archive.writestr('Context/'+claim['id']+'.md',note(claim['kind'],claim['id'],body))
            from .inquiry import project_markdown_lines
            for child in (person for person in data['people'] if person['kind']=='CHILD'):
                from .child_memory import notebook_files
                for file in notebook_files(data,child['id'],self.language):
                    archive.writestr(file['path'],file['markdown'])
                for project in self.projects.overview(child['id'])['projects']:
                    lines = project_markdown_lines(project, lambda entry:
                        f'[[../Sources/{entry["source_id"]}]] (revision {entry["revision"]})')
                    archive.writestr(f'Projects/{project["id"]}.md',
                        note(project['goal'], project['id'], '\n'.join(lines)))
        return output.getvalue()

    def import_saved(self,path,parent_account_id):
        # Explicit CLI import only. No scans of examples/evaluation reports.
        imported=[]
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as c:
            c.row_factory=sqlite3.Row
            for raw in c.execute('SELECT * FROM saved_inquiries WHERE parent_account_id=?',(parent_account_id,)):
                row=dict(raw)
                imported.append(self.repo.put_source(self.family_id,external_key='legacy:'+row['id'],
                    text_value=row['question_text'],kind='SAVED_INQUIRY',occurred_at=row['created_at'],
                    data=dict(legacy_id=row['id'],source_session_id=row['source_session_id'],
                        source_turn_ids=json.loads(row['source_turn_ids']))))
        return imported

    def close(self):
        from .planning_voice import stop_planning_voice
        stop_planning_voice(self)
        self.planning_budget.close()
        if self.vault: self.vault.close()
        self.worker.close();self.rehearsal.forget()
        self.rehearsal.review_worker.shutdown(wait=False, cancel_futures=True)
        self.rehearsal.session_preparer.close()


class ContextRehearsal(Rehearsal):
    def preparation_inputs(self, brief, *, child_id=None):
        service = self.context_service
        if service.recording_test:
            return super().preparation_inputs(brief, child_id=child_id)
        from ..catalog_preparation import PUBLIC_CATALOG_PREPARATION
        from .inquiry import valid_sources
        public_preparation = ((brief.get('plan_preparation') or {}).get('origin') == PUBLIC_CATALOG_PREPARATION
                              and brief.get('prepared_investigations'))
        context = []
        if not public_preparation:
            seed = ((brief.get('original_parent_request') or brief.get('parent_request'))
                    or brief.get('opening') or brief.get('first_move') or '')
            context = service._starter_context(child_id, seed)
        prior = self.session_starters.dependencies.get(brief.get('starter_id')) or {}
        if work_ref := brief.get('workbench_ref'):
            source = service.read_source(dict(record_id=work_ref['source_id'], revision=work_ref['revision'], child_id=child_id))
            context = [dict(record_kind='WORKBENCH_MESSAGE', text=source['text'][:600], basis='SOURCE_STATEMENT',
                            source_refs=[ref(source)]), *context][:3]
        if not public_preparation and prior and (brief.get('feed_starter_id') or brief.get('origin')=='FAMILY_CONTINUATION'):
            # An adjacent subject may share no words with the earlier activity that motivated it.
            from .starter_context import MAX_RECORDS
            refs = {(r['source_id'], r['revision']) for r in prior['source_refs']}
            grounding = [row for row in service._starter_context(child_id)
                         if any((r['source_id'], r['revision']) in refs for r in row['source_refs'])]
            context = [*grounding, *(row for row in context if row not in grounding)][:MAX_RECORDS]
        references = [*prior.get('source_refs', []), *(ref for row in context for ref in row['source_refs'])]
        refs = distinct_source_refs(references)
        binding = dict(family_id=service.family_id,child_id=child_id,source_refs=refs)
        expected = self._preparation_brief(brief)
        def current():
            if not service.repo.status(service.family_id)['consent']:
                return False
            if child_id:
                service.repo.person(service.family_id,child_id,'CHILD')
            with service.repo.transaction() as connection:
                if refs and not valid_sources(connection,service.family_id,refs):
                    return False
            selection = {'id':brief.get('starter_id') or brief.get('conundrum_id')}
            if brief.get('conundrum_id') and not brief.get('starter_id'):
                selection.update(approach=brief['approach'],setting=brief['setting'])
            chosen = self.prepare_starter(selection,child_id=child_id)
            return self._preparation_brief(chosen) == expected
        return dict(context=context,binding=binding,is_current=current,target_child_id=child_id)

    def available_starter_ids(self, starter_ids, *, child_id):
        from .inquiry import valid_sources

        service = self.context_service
        if service.recording_test:
            raise ContextError('The recording trial does not have family starter choices.')
        with service.repo.transaction() as connection:
            service.repo._family(connection, service.family_id)
            service.repo._person(connection, service.family_id, child_id, 'CHILD')
            checks = {}

            def sources_current(refs):
                key = frozenset((item['source_id'], item['revision']) for item in refs)
                if key not in checks:
                    checks[key] = bool(valid_sources(connection, service.family_id, refs, child_id=child_id))
                return checks[key]

            available = set()
            for starter_id in starter_ids:
                try:
                    self.session_starters.prepare({'id': starter_id}, child_id=child_id, sources_current=sources_current)
                except ValueError:
                    continue
                available.add(starter_id)
            return available

    def prepare_starter(self, selection, *, child_id=None):
        from .inquiry import valid_plan_sources
        from .saved_plans import saved_selector

        if saved_selector(selection):
            brief, binding = self.context_service.plans.resolve(selection, child_id)
            # The DB is authoritative for every SP_ lookup, even while its brief is
            # cached for the existing workshop's source-aware revision and preparation.
            with self.session_starters.lock:
                self.session_starters._store(brief['starter_id'], brief, binding)
            return deepcopy(brief)

        def sources_current(refs):
            if self.context_service.recording_test:
                return False
            repo = self.context_service.repo
            family = self.context_service.family_id
            with repo.transaction() as connection:
                repo._family(connection, family)
                repo._person(connection, family, child_id, 'CHILD')
                expected = (self.session_starters.rows.get(selection['id']) or {}).get('workbench_ref')
                return valid_plan_sources(connection, family, child_id, refs, expected)

        return self.session_starters.prepare(selection, child_id=child_id, sources_current=sources_current)

    def export_recording(self,session_id):
        if self.finished_recording and self.completed and session_id == self.completed[0]:
            export = deepcopy(self.finished_recording)
            if 'guided_pilot' in export and self.review and self.review['session_id'] == session_id:
                export['guided_pilot']['session_review_status'] = self.review['status']
            return export
        if not (self.context_service.recording_test or self.context_service.family_voice):
            raise ValueError('This export is only available in the isolated recording trial.')
        engine=self.current(session_id)
        if self.live:raise ValueError('Stop recording before exporting the transcript.')
        failed=any(op.get('error_code') or op.get('state') not in ('PROCESSING_FINISHED',) for op in self.audio_operations)
        from ..ede.learning import public_learning_history
        if self.coaching_jobs:self.coaching_jobs.pump(self.now())
        cadence = self.coaching_jobs.cadence if self.coaching_jobs else None
        provider = getattr(engine.reasoner, 'provider', None)
        lookup = engine.research
        export = dict(schema_version='recording.review.v1',session_id=session_id,
            session_brief=deepcopy(engine.state.session_brief),
            provider=self.transcribe.mode,status='INCOMPLETE' if failed else 'COMPLETE',
            turns=deepcopy(list(engine.state.turns.values())),events=deepcopy(engine.state.events),
            operations=deepcopy(self.audio_operations),provider_readiness=self.speech_readiness(engine.state.language),
            last_stream=deepcopy(self.closed_stream[1]['stream']) if self.closed_stream else None,
            coaching=dict(mode=engine.reasoner.mode,
                public_fact_lookup=dict(enabled=engine.state.workspace_lookup_enabled is True,
                    automatic_calls=lookup.auto_calls if lookup else 0, manual_calls=lookup.manual_calls if lookup else 0,
                    status=engine.state.research_status.get('status')),
                health=self.coaching_health(),
                pending=bool(self.coaching_jobs and (self.coaching_jobs.future or self.coaching_jobs.pending)),
                transcript_policy='SONIOX_NATIVE_CONFIDENCE_ADULT_TRIAL' if engine.state.controls.get('soniox_native_confidence_trial') else 'EXISTING_STRICT_POLICY',
                decisions=deepcopy(engine.state.decisions),
                displays=deepcopy(engine.state.display_history),
                dispatch_slots=[dispatch_slot(slot) for slot in (cadence.slots if cadence else ())],
                scope_checks=[dict(slot_id=slot['slot_id'], **deepcopy(check))
                              for slot in (cadence.slots if cadence else ())
                              for check in slot.get('scope_checks', ())],
                presentation_events=deepcopy(engine.state.presentation_events),
                invalidations=deepcopy(engine.state.invalidations),
                learning_revision=engine.state.learning_revision,
                learning_history=public_learning_history(engine.state.learning_history),
                speaker_attributions=deepcopy(self.speakers.context_attributions),
                model_telemetry=deepcopy(getattr(provider, 'telemetry', [])[getattr(self,'_telemetry_start',0):]),
                timing_scope='SERVER_SESSION_CLOCK; AUDIO_OFFSETS_ARE_SAMPLE_CLOCK_NOT_VERIFIED_WALL_TIME'),
            raw_audio_included=False,human_review='NOT_REVIEWED',quality='NOT_MEASURED')
        if self.pilot_session:
            coaching = export['coaching']
            visible = {card['display_id'] for card in coaching['displays']
                       if card.get('rendered_by') == 'BROWSER' and not card.get('invalidated')
                       and card.get('automatic') and card.get('guidance')}
            observations = [dict(review, display_id=opportunity.get('display_id'))
                            for opportunity in coaching['learning_history'] if not opportunity.get('invalidated')
                            for review in opportunity['reviews']]
            export['guided_pilot'] = dict(self.pilot_session,
                browser_rendered_ids=sorted(visible),
                parent_use_evidence_ids=sorted({item['display_id'] for item in observations
                                               if item['display_id'] in visible and item['parent_use_turn_ids']}),
                follow_up_observations=observations,
                parent_use_without_evidence='UNKNOWN',
                session_review_status='NOT_REQUESTED' if self.review_allowed else 'NOT_OFFERED')
        return export

    def __init__(self,service,**kwargs):
        super().__init__(**kwargs);self.context_service=service;self.context_session=None
        self._saved_turns={};self._saved_checkpoint=None;self._pack_key=None;self._erased_turns=set()
        self.pending_context_version=None
        self.review_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='agora-session-review')
        self.review_allowed = False
        self.review = None
        self.finished_recording = None
        self.pilot_session = None
        if self.can_review() and not hasattr(self.reasoner, '_execution_lock'):
            self.reasoner._execution_lock = RLock()

    def can_review(self):
        return (hasattr(getattr(self.reasoner, 'provider', None), 'request')
                and getattr(self.transcribe, 'mode', None) != 'XAI_MOONSHINE_COMPARISON')

    def begin_context(self,payload):
        from .planning_voice import stop_planning_voice
        stop_planning_voice(self.context_service)
        from .saved_plans import saved_selector
        saved = saved_selector(payload.get('starter'))
        vault=self.context_service.vault
        # Finish any disk scan already underway before starting the live clock.
        # Acquire this before a saved-plan transaction, in the same order as sync.
        with vault.lock if vault else nullcontext():
            if saved and not self.context_service.recording_test:
                return self.context_service.plans.start(self, payload, saved)
            return self._begin_context(payload)

    def repeat_plan_start(self):
        state = self.engine.state
        return dict(session_id=state.session_id, topic=state.topic, language=state.language, session_brief=deepcopy(state.session_brief),
                    opening_guide=self.live_opening(self.engine), input_kind=self.input_kind,
                    stt_mode=getattr(self.transcribe,'mode',STT_MODE), coach_mode=self.engine.reasoner.mode,
                    role_source=ROLE_SOURCE, preparation=self.preparation_status(), diagnostics=self.diagnostics(state.session_id),
                    child_id=self.context_session['child_id'],context_consent_active=True, text_retention='TRANSCRIPT_30_DAYS_THEN_SESSION_DIGEST',
                    session_review_available=self.review_allowed, already_started=True)

    def _begin_context(self,payload,*,language=None):
        service=self.context_service
        if service.recording_test:
            if payload.get('input_kind')!='ADULT_AUDIO': raise ContextError('Start a conversation using this PC microphone.')
            language = language or service.language
            readiness = self.speech_readiness(language)
            if not readiness['enabled']:
                raise SpeechUnavailable(readiness['message'],code='AUDIO_READINESS_REQUIRED')
            result=super().begin(payload.get('adult_script_consent'),'ADULT_AUDIO','가족 대화' if language=='ko' else 'Live conversation',
                coaching_enabled=payload.get('share_recording_transcript') is True,
                conundrum=payload.get('conundrum'),starter=payload.get('starter'),language=language)
            self.invalidate_review()
            self.finished_recording = None
            self.review_allowed = payload.get('share_session_review') is True and self.can_review()
            if self.transcribe.mode == 'SONIOX_STT_LIVE_SERVICE' and (self.review_allowed or self.coaching_jobs):
                self.engine.controls(soniox_native_confidence_trial=True)
            if result['coach_mode']=='REAL_LLM':
                self._telemetry_start=len(getattr(getattr(self.reasoner,'provider',None),'telemetry',[]))
                if self.transcribe.mode=='SONIOX_STT_LIVE_SERVICE':
                    self.coaching_jobs.quiet_ms=120
                self.engine.state.context_note=(
                    'This is an adult-only live rehearsal. PARENT is the facilitation role '
                    'and CHILD is the learner role if identifiable from the exchange. These roles do not '
                    'describe age or kinship. Use neutral wording and address the facilitator only '
                    'when that facilitation role is supported by the exchange. '
                    'Native word-score eligibility in this adult rehearsal is experimental, not calibrated accuracy. '
                    'Do not guess roles just to generate a card.')
            return dict(result, session_review_available=self.review_allowed)
        people=service.repo.listing(service.family_id)['people']
        parent=payload.get('parent_id') or next(p['id'] for p in people if p['kind']=='PARENT')
        children=[p['id'] for p in people if p['kind']=='CHILD']
        child=None if payload.get('parent_only') else payload.get('child_id') or (children[0] if len(children)==1 else None)
        language=service.language
        topic=payload.get('topic') or ('함께 탐구하기' if language=='ko' else TOPIC)
        source_id=payload.get('from_source_id')
        if source_id:
            original=service.repo.source(service.family_id,source_id);topic=payload.get('topic') or original['text'][:500]
            if not child and not payload.get('parent_only') and original['subject_id'] in children:child=original['subject_id']
        if payload.get('input_kind')=='ADULT_AUDIO':
            readiness=self.speech_readiness(language)
            if not readiness['enabled']:
                raise SpeechUnavailable(readiness['message'],code=readiness.get('code','AUDIO_READINESS_REQUIRED'))
        if payload.get('input_kind')=='ADULT_AUDIO' and child and payload.get('child_assent') is not True:
            raise ContextError('Confirm that the child agrees to take part before starting audio.')
        family_audio = service.family_voice and payload.get('input_kind') == 'ADULT_AUDIO'
        preferences = service.repo.recording_choices(service.family_id) if family_audio and service.uses_recording_preferences else None
        share_coaching = payload.get('share_recording_transcript', preferences is not None) is True
        share_review = payload.get('share_session_review', preferences is not None) is True
        if preferences is not None:
            share_coaching = share_coaching and preferences['coaching']
            share_review = share_review and preferences['review']
        coaching_enabled = not family_audio or share_coaching
        if (payload.get('conundrum') or payload.get('starter')) and (payload.get('parent_only') or source_id or payload.get('project_id')):
            raise ContextError('Choose a starting point separately from a resumed project or parent-only conversation.')
        original_reasoner=self.reasoner
        attribution_only=bool(service.family_voice and payload.get('input_kind')=='ADULT_AUDIO' and
                              not coaching_enabled and hasattr(original_reasoner,'for_attribution'))
        try:
            if attribution_only:self.reasoner=original_reasoner.for_attribution()
            result=super().begin(payload.get('adult_script_consent'),payload.get('input_kind','SYNTHETIC_TEXT'),topic,
                                conundrum=payload.get('conundrum'),starter=payload.get('starter'),
                                starter_child_id=child,coaching_enabled=coaching_enabled or attribution_only,
                                language=language)
        finally:self.reasoner=original_reasoner
        self.engine.state.live_guidance_requested = coaching_enabled
        if attribution_only:result['coach_mode']='TRANSCRIPT_ATTRIBUTION_ONLY'
        self.invalidate_review()
        self.finished_recording = None
        self.pilot_session = None
        self.review_allowed = (not payload.get('parent_only') and self.can_review() and
            (result['input_kind']=='SYNTHETIC_TEXT' or family_audio and share_review))
        if service.family_voice and result['input_kind']=='ADULT_AUDIO':
            self.engine.state.workspace_lookup_enabled=bool(coaching_enabled and
                payload.get('allow_knowledge_lookup') is True
                and getattr(original_reasoner,'search_provider',None))
            if service.guided_pilot:
                # Only the live guidance differs between the two conditions.
                self.parent_chat = None
            self.engine.controls(soniox_native_confidence_trial=True)
            self.engine.state.context_note=(
                'This is a consented family conversation. The parent facilitates and the child owns the thinking. '
                'Native word scores are uncalibrated eligibility evidence, not a measured accuracy guarantee. '
                'Do not infer voice identity from a name in the discussion. Preserve uncertain attribution.')
        topic=result['topic']
        self._saved_turns={};self._saved_checkpoint=None;self._pack_key=None;self._erased_turns=set()
        try:
            brief=self.engine.state.session_brief or {}
            binding=self.session_starters.dependencies.get(brief.get('starter_id'))
            if brief.get('origin')=='FAMILY_CONTINUATION' and binding and binding['source_refs']:
                source_id=binding['source_refs'][0]['source_id']
            service.repo.begin(service.family_id,result['session_id'],parent,child,topic,source_id,payload.get('project_id'))
            references = [*(binding or {}).get('source_refs', []),
                *((self.active_preparation or {}).get('binding') or {}).get('source_refs', [])]
            if references:
                refs = distinct_source_refs(references)
                service.repo.bind_session_sources(service.family_id,result['session_id'],refs)
            self.context_session=service.repo.session(service.family_id,result['session_id'])
            if child and self.engine.state.fast_live:
                self.engine.state.child_age = service.repo.child_age(service.family_id, child)
            if service.guided_pilot and result['input_kind']=='ADULT_AUDIO':
                self.pilot_session = dict(
                    condition='LIVE_GUIDANCE' if coaching_enabled else 'PREPARE_AND_REVIEW',
                    started_at=self.context_session['created_at'],
                    starter_id=(self.engine.state.session_brief or {}).get('starter_id'),
                    opening_available=bool((result.get('opening_guide') or {}).get('opening')),
                    preparation_at_start=result['preparation']['status'], review_offered=self.review_allowed)
            self.engine.state.conversation_mode='PARENT_REFLECTION' if payload.get('parent_only') else 'GUIDED'
            if payload.get('parent_only'):
                self.engine.state.stack_enabled = False
            self.engine.state.private_terms=[p['name'] for p in people]
            self.engine.controls(context_consent_active=True)
            self._pin_context();self.persist()
        except Exception:
            self.forget();raise
        return dict(result,child_id=child,context_consent_active=True,text_retention='TRANSCRIPT_30_DAYS_THEN_SESSION_DIGEST',
                    session_review_available=self.review_allowed)

    def ingest(self,session_id,payload,*,include_diagnostics=True):
        if isinstance(payload,dict) and payload.get('source')=='AUTHORED_PRACTICE':
            raise ContextError('This session accepts your recording or manual input.')
        if isinstance(payload,dict) and payload.get('turn_id') in self._erased_turns:raise ContextError('SOURCE_DELETED')
        return super().ingest(session_id,payload,include_diagnostics=include_diagnostics)

    def add_audio(self,session_id,speaker,audio):
        raise SpeechUnavailable('Use live listening for a session or the separate parent voice-note recorder.')

    def persist(self):
        if not self.engine or not self.context_session: return
        service=self.context_service;state=self.engine.state
        if not service.repo.status(service.family_id)['consent']: return
        parent_speakers={t.get('speaker_id') for t in state.turns.values() if t['speaker']=='PARENT'}
        child_speakers={t.get('speaker_id') for t in state.turns.values() if t['speaker']=='CHILD'}
        policy=NATIVE_POLICY if state.controls.get('soniox_native_confidence_trial') else None
        commands=[]
        for turn in state.turns.values():
            if turn['transcript_status'] not in ('FINAL','CORRECTED'): continue
            subject=self.context_session['parent_id'] if turn['speaker']=='PARENT' and len(parent_speakers)<=1 else (
                self.context_session['child_id'] if turn['speaker']=='CHILD' and len(child_speakers)<=1 else None)
            key=(turn['transcript_version'],subject,turn['speaker'],turn.get('speaker_id'),policy)
            if self._saved_turns.get(turn['turn_id'])==key: continue
            timestamp=(datetime.fromisoformat(self.context_session['created_at'])+timedelta(milliseconds=turn['start_ms'])).isoformat()
            service.repo.put_source(service.family_id,external_key=state.session_id+':'+turn['turn_id'],
                text_value=turn['text'],kind='TRANSCRIPT',subject_id=subject,session_id=state.session_id,
                occurred_at=timestamp,data=dict(deepcopy(turn),**({'evidence_policy':policy} if policy else {})),
                queue=turn['transcript_status']=='CORRECTED')
            self._saved_turns[turn['turn_id']]=key
            if subject and parent_memory_command(turn):
                commands.append(turn)
        for command in commands:
            spoken_highlight(service,state,command)
        # A partial word changes state.version but is intentionally not durable.
        # Finals/corrections, participation controls, decisions and delivery ACKs
        # still checkpoint immediately. UI polling must not serialize the entire
        # session just because an unfinished word or speaking flag changed.
        checkpoint=(tuple((t['turn_id'],t['transcript_version']) for t in state.turns.values()
                          if t['transcript_status']!='PARTIAL'),
            tuple((key,value) for key,value in state.controls.items()
                  if key not in ('child_is_speaking','asr_reliability')),
            state.topic,state.context_note,state.conversation_mode,state.app_user_speaker_id,
            state.learning_revision,state.presentation_revision,len(state.presentation_events),len(state.decisions),
            state.family_context_version)
        if self._saved_checkpoint!=checkpoint:
            omitted={'family_context','context_source_manifest','historical_evidence','family_context_version',
                     'child_brief','topic_links','topic_restrictions',
                     'project_context','turns','events'}
            payload={f.name:deepcopy(getattr(state,f.name)) for f in fields(state) if f.name not in omitted}
            payload['turns']={key:deepcopy(turn) for key,turn in state.turns.items() if turn['transcript_status'] in ('FINAL','CORRECTED')}
            payload['events']=[deepcopy(event) for event in state.events if event['event_type'] not in ('TRANSCRIPT_PARTIAL','TRANSCRIPT_RETRACTED')]
            payload['pinned_pack']=dict(version=state.family_context_version,records=state.family_context,
                source_manifest=state.context_source_manifest,evidence=state.historical_evidence,
                child_brief=state.child_brief,topic_links=state.topic_links,topic_restrictions=state.topic_restrictions,
                project_context=state.project_context,repository_version=self._pack_key)
            service.repo.checkpoint(service.family_id,state.session_id,payload)
            self._saved_checkpoint=checkpoint

    def _pin_context(self):
        service=self.context_service
        brief=self.engine.state.session_brief or {}
        binding=self.session_starters.dependencies.get(brief.get('starter_id'))
        preferred=(binding or {}).get('source_refs') or self.context_session.get('starting_source_refs') or ()
        topic=brief.get('opening') or self.engine.state.topic
        narrow_context=bool((service.vault and not service.family_voice) or self.context_session.get('project_id'))
        narrow=None
        if narrow_context:
            from .inquiry import live_context
            narrow=live_context(service.repo,service.family_id,self.context_session,None,
                              preferred_source_refs=preferred,
                              inquiry_topic=topic,
                              soniox_trial=self.engine.state.controls.get('soniox_native_confidence_trial',False))
        elif brief.get('topics'):
            topic=' '.join([topic or '',*brief['topics']])
        pack=service.pack(self.context_session['child_id'],topic,self.engine.state.session_id,
                          self.context_session['parent_id'],preferred_source_refs=preferred,project_pack=narrow,
                          workbench_ref=brief.get('workbench_ref'))
        self.engine.set_family_context(pack)
        self._pack_key=pack['repository_version']
        self.pending_context_version=None

    def refresh_context(self):
        """Privacy check only. General memory changes wait for the next session."""
        if not self.engine or not self.context_session or self.context_session['id']!=self.engine.state.session_id: return
        service=self.context_service
        status=service.repo.status(service.family_id)
        if not status['consent']:
            self.engine.controls(context_consent_active=False)
            return
        if status['version']==self._pack_key:
            return
        self._pack_key=self.pending_context_version=status['version']
        state=self.engine.state
        refs=distinct_source_refs([*self.context_session.get('starting_source_refs',[]),
            *(r for entry in [*state.context_source_manifest,*state.topic_restrictions] for r in entry['source_refs'])])
        if refs:
            from .models import sources
            from sqlalchemy import select
            with service.repo.transaction() as conn:
                current=dict(conn.execute(select(sources.c.id,sources.c.revision).where(
                    sources.c.family_id==service.family_id,sources.c.deleted.is_(False),
                    sources.c.id.in_([r['source_id'] for r in refs]))).all())
                # An edited/dismissed inference can keep its original transcript
                # intact. Its separate parent-authored decision must survive restart.
                decisions=conn.execute(select(sources.c.data).where(sources.c.family_id==service.family_id,
                    sources.c.subject_id==self.context_session['child_id'],sources.c.deleted.is_(False),
                    sources.c.data['origin'].as_string()=='FAMILY_NOTEBOOK',
                    sources.c.data['replaces'].as_string().is_not(None))).scalars()
                withdrawn={r['source_id'] for entry in decisions for r in entry.get('source_refs',())}
            removed={r['source_id'] for r in refs if current.get(r['source_id'])!=r['revision']}
            removed.update(r['source_id'] for r in refs if r['source_id'] in withdrawn)
            if removed:
                self.forget_sources(removed)

    def forget_sources(self, source_ids, *, turn_id=None):
        if not self.engine or not self.context_session:
            return
        starting_refs=self.context_session.get('starting_source_refs') or []
        lost_start=any(r['source_id'] in source_ids for r in starting_refs)
        if lost_start:
            self.context_session['starting_source_refs']=[]
        changed=self.engine.forget_family_sources(source_ids, turn_id=turn_id, lost_start=lost_start, now_ms=self.now())
        if changed and self.coaching_jobs:
            self.coaching_jobs.discard_context_work()

    def current(self,session_id):
        engine=super().current(session_id)
        self.refresh_context()
        return engine

    def decision(self,engine):
        self.persist()
        return super().decision(engine)

    def view(self,*args,**kwargs):
        result=super().view(*args,**kwargs);self.persist();return result

    def acknowledge_render(self,*args,**kwargs):
        result=super().acknowledge_render(*args,**kwargs);self.persist();return result

    def diagnostics(self,*args,**kwargs):
        result=super().diagnostics(*args,**kwargs)
        if not self.context_service.recording_test:
            result['retention']['text']='TRANSCRIPT_30_DAYS_THEN_SESSION_DIGEST'
        result['speech_providers']['readiness']=self.speech_readiness(self.engine.state.language)
        return result

    def apply_model_speakers(self,candidate):
        changed=super().apply_model_speakers(candidate)
        if changed: self.persist()
        return changed

    def restore(self,sid):
        # An idle runtime can be swept. Finish reading and installing its saved
        # context before the worker checks whether the conversation is active.
        with self.context_service.repo.plan_transaction():
            return self._restore(sid)

    def _restore(self,sid):
        if self.engine and self.phase=='live': raise ContextError('END_ACTIVE_SESSION_FIRST')
        row=self.context_service.repo.session(self.context_service.family_id,sid)
        if row['status']!='LIVE' or not row['checkpoint']: raise ContextError('SESSION_NOT_RESUMABLE')
        payload=row['checkpoint'];state=ConversationState(sid)
        for f in fields(state):
            if f.name in payload: setattr(state,f.name,deepcopy(payload[f.name]))
        if ('live_guidance_requested' not in payload and self.context_service.family_voice
                and state.controls.get('soniox_native_confidence_trial') and not state.stack_enabled):
            # Older voice checkpoints do not distinguish role-only from non-stack
            # coaching. Keep them readable without granting new live processing.
            state.live_guidance_requested = False
        if (state.session_brief or {}).get('session_preparation'):
            # A process restart cannot restore the transient dispatch guard.
            state.session_brief=self._preparation_brief(state.session_brief)
        state.clear_card('SERVER_RESTART');state.interaction_context=None;state.version+=1
        state.invalidate_learning('SERVER_RESTART')
        reasoner = self.reasoner if state.live_guidance_requested else None
        self.engine=Engine(state,reasoner or DisabledReasoner(),require_render_ack=True,stack_enabled=True)
        self._restored_metrics_incomplete = True
        provider = getattr(self.engine.reasoner, 'provider', None)
        self._telemetry_start = len(getattr(provider, 'telemetry', ()))
        self._provider_calls_start = getattr(provider, 'calls', 0)
        # A checkpoint does not carry the in-memory permission to send private chat.
        self.parent_chat = None
        self.invalidate_review()
        self.finished_recording = None
        self.pilot_session = None
        self.review_allowed = (state.conversation_mode=='GUIDED' and self.can_review()
            and all(turn.get('input_kind')=='SYNTHETIC_TEXT' for turn in state.turns.values()))
        self.context_session=row;self.phase='live';self.started=monotonic()-max((t['end_ms'] for t in state.turns.values()),default=0)/1000
        self.input_kind='SYNTHETIC_TEXT';self._saved_turns={};self._saved_checkpoint=None;self._pack_key=None
        pinned=payload.get('pinned_pack')
        if pinned:
            self.engine.set_family_context(pinned)
            self.pending_context_version=None
            self._pack_key=pinned.get('repository_version')
            self.refresh_context()
        else:
            self._pin_context()  # Older live checkpoints have no saved selection.
        if self.engine.reasoner.mode=='REAL_LLM':
            self.coaching_jobs=CoachingJobs(self.engine,self.apply_model_speakers,self.speakers.public)
        return dict(session_id=sid,language=state.language,child_id=row['child_id'],context_consent_active=True,
                    restored=True,microphone='OFF',diagnostics=self.diagnostics(sid),
                    session_review_available=self.review_allowed)

    def invalidate_review(self, session_id=None):
        if self.finished_recording and (session_id is None or self.finished_recording['session_id']==session_id):
            self.finished_recording=None
        if self.review and (session_id is None or self.review['session_id'] == session_id):
            record, self.review = self.review, None
            if record.get('future'):
                record['future'].cancel()

    def session_review(self, session_id):
        record = self.review
        if not record or record['session_id'] != session_id:
            return dict(status='UNAVAILABLE')
        if not self.context_service.recording_test and not self.context_service.repo.status(self.context_service.family_id)['consent']:
            self.invalidate_review(session_id)
            return dict(status='UNAVAILABLE')
        if record['status'] == 'AVAILABLE':
            record['status'] = 'PENDING'
            record['future'] = self.review_worker.submit(self._run_session_review, record, record.pop('packet'))
        if record['status'] == 'PENDING' and record['future'].done():
            try:
                sections = record['future'].result()
                record.update(status='READY' if sections else 'INSUFFICIENT_EVIDENCE', sections=sections)
            except (ProviderError, ValueError) as error:
                record['status'] = 'FAILED'
                if str(error) in ('SESSION_DOLLAR_CAP','INVALID_SESSION_REVIEW_EVIDENCE',
                                  'INVALID_FACILITATION_EXCHANGE','SESSION_REVIEW_VERSION_MISMATCH'):
                    record['error'] = str(error)
            finally:
                record.pop('future')
        public = {key: deepcopy(value) for key, value in record.items()
                  if key not in ('packet', 'future', 'lock', 'follow_up_sources')}
        if follow_up_refs(record):
            public['can_plan_follow_up'] = True
        return public

    def _run_session_review(self, record, packet):
        # Share the live provider's budget and wait for any in-flight call to finish.
        with record['lock']:
            if self.review is not record:
                return {}
            from ..ede.usage_cost import measure_session
            with measure_session(record['session_id']):
                return generate_review(self.reasoner.provider, packet)

    def control(self,sid,action):
        if action == 'discard':
            result = super().control(sid, action)
            self.invalidate_review(sid)
            self.finished_recording = None
            return result
        if action != 'end' or not self.engine:
            return super().control(sid,action)
        engine = self.current(sid)
        if self.live:
            try:
                self.finish_stream(sid,self.live.stream_id)
            except SpeechUnavailable:
                # The capture adapter has already released the failed stream.
                if not self.context_session:
                    raise
        if (self.context_service.recording_test and self.review_allowed) or self.context_service.family_voice:
            self.finished_recording = self.export_recording(sid)
        if self.context_session:
            self.persist()
            payload = self.context_service.repo.session(self.context_service.family_id,sid)['checkpoint']
            from ..coaching_health import session_metrics
            with engine.lock:
                metrics = session_metrics(self, self.now())
            self.context_service.repo.checkpoint(self.context_service.family_id,sid,
                {**payload, 'beta_metrics': metrics}, status='ENDED')
        result = super().control(sid,action)
        if self.context_session and self.last_coaching_health is not None:
            self.last_coaching_health['beta_metrics'] = metrics
        if (self.review_allowed and engine.state.controls['consent_active']
                and not engine.state.controls['safety_event']):
            packet = review_input(engine.state)
            usable = sum(turn['usable_evidence'] for turn in packet['transcript'])
            self.review = dict(session_id=sid, status='AVAILABLE' if usable >= 2 else 'INSUFFICIENT_EVIDENCE',
                               usable_turns=usable, completed_turns=len(packet['transcript']),
                               incomplete_recording=bool(self.finished_recording and
                                                         self.finished_recording['status'] == 'INCOMPLETE'))
            if usable >= 2:
                self.review.update(packet=packet, lock=self.reasoner._execution_lock,
                                   follow_up_sources=follow_up_sources(self.context_service,
                                                                        self.context_session, engine.state))
            result['session_review_available'] = True
        return result

    def forget(self):
        self.release_suspended()
        self.parent_chat = None
        self.discard_session_preparation()
        self.invalidate_review()
        self.finished_recording = None
        self.pilot_session = None
        self.review_allowed = False
        self.last_coaching_health=None
        if self.coaching_jobs: self.coaching_jobs.close();self.coaching_jobs=None
        if self.live: self.live.release();self.live=None
        if self.engine: self.engine.close()
        self.engine=None;self.context_session=None;self.phase='idle';self.completed=None;self.speakers.clear()
        self.closed_stream=None;self.audio_operations=[];self._saved_turns={};self._saved_checkpoint=None;self._pack_key=None
