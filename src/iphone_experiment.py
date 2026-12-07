"""Private LAN adapter for one adult-read English session. Audio and turns stay in RAM."""

import argparse
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from functools import partial
from hashlib import sha256
from io import BytesIO
from ipaddress import ip_address, ip_network
from itertools import islice
import json
import os
from pathlib import Path
from secrets import compare_digest
import sys
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4
import wave

from .ede.engine import Engine
from .ede.guided_reasoner import DisabledReasoner, GUIDED_SCHEMA
from .ede.learning import public_learning_history
from .ede.state import ConversationState, participation_active
from .ede.session_language import session_language
from .session_preparation import material_version, opening_guide
from .guided_events import EVENT_SCHEMA, SCHEMA_VERSION, event_from_turn, validate_event
from .live_transcription import IDLE_SECONDS, MAX_CHUNK_BYTES, SAMPLE_RATE, LiveTranscription
from .speakers import SessionSpeakers
from .coaching_jobs import CoachingJobs
from .guided_limits import MAX_SESSION_TURNS, MAX_SESSION_EVENTS, MAX_CAPTURES
from .http_utils import discard_small_request_body
from .friend_invite import PILOT_PAGE
from .parent_chat import ChatError, ParentChat, ask as ask_parent_chat
from .speech_errors import SpeechUnavailable


LOCAL = Path(__file__).resolve().parents[1] / ".local"
MODEL_PATH = LOCAL / "iphone-models" / "vosk-model-small-en-us-0.15"
SPEAKER_MODEL_PATH = LOCAL / "iphone-models" / "vosk-model-spk-0.4"
MAX_AUDIO_BYTES = 2_000_000
MAX_TURN_MS = 20_000
TOPIC = "What if everyone in a Minecraft village could make their own money?"
ROLE_SOURCE = "MANUAL_INPUT"
STT_MODE = "VOSK_LOCAL_EN_US"
WEB = Path(__file__).resolve().parents[1] / "web"
COMPANION_RECORDING_ROUTES = frozenset({
    '/preparation/status',
    '/prepare', '/start', '/control', '/session/view', '/session/review', '/session/review/plan',
    '/session/chat', '/recording/export',
    '/stream/start', '/stream/chunk', '/stream/finish', '/stream/cancel', '/diagnostics',
    '/guidance/rendered', '/speakers/assign', '/correct', '/family/library',
    '/family/coaching-readiness', '/family/coaching-status', '/family/audio-readiness',
    '/family/recording-readiness',
})


def wav_duration_ms(audio):
    try:
        with wave.open(BytesIO(audio)) as recording:
            rate = recording.getframerate()
            if recording.getnchannels() != 1 or recording.getsampwidth() != 2 or not 8000 <= rate <= 48000:
                raise ValueError("Expected mono 16-bit PCM audio at 8–48 kHz.")
            frames = recording.getnframes()
            duration = round(frames * 1000 / rate)
            if not 200 <= duration <= MAX_TURN_MS or len(recording.readframes(frames)) != frames * 2:
                raise ValueError("Record one complete turn between 0.2 and 20 seconds.")
            return duration
    except (wave.Error, EOFError, ZeroDivisionError) as exc:
        raise ValueError("The microphone did not produce a readable WAV turn.") from exc


class LocalEnglishSpeech:
    mode = STT_MODE
    confidence_kind = 'VOSK_WORD_CONFIDENCE_UNCALIBRATED'

    def readiness(self):
        return dict(enabled=True,provider=self.mode,message='English audio is transcribed on this PC.')

    def __init__(self):
        if not (MODEL_PATH / "am" / "final.mdl").is_file():
            raise SpeechUnavailable("Install the local English speech model first. See docs/IPHONE_EXPERIMENT.md.")
        dependencies = LOCAL / "iphone-python"
        if dependencies.is_dir():
            sys.path.append(str(dependencies))
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel

            SetLogLevel(-1)
            self.model = Model(str(MODEL_PATH))
            self.recognizer = KaldiRecognizer
            self.speaker_model = None
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            raise SpeechUnavailable("Could not initialize the local English speech model.") from exc

    def __call__(self, audio):
        started = monotonic()
        try:
            with wave.open(BytesIO(audio)) as recording:
                decoder = self.recognizer(self.model, recording.getframerate())
                decoder.SetWords(True)
                segments = []
                while chunk := recording.readframes(4000):
                    if decoder.AcceptWaveform(chunk):
                        segments.append(json.loads(decoder.Result()))
                segments.append(json.loads(decoder.FinalResult()))
        except (OSError, RuntimeError, ValueError, wave.Error) as exc:
            raise SpeechUnavailable("Local English transcription failed. Try a short turn again.") from exc
        confidences = [word["conf"] for segment in segments for word in segment.get("result", [])]
        return {
            "text": " ".join(segment["text"] for segment in segments if segment.get("text")),
            "confidence": sum(confidences) / len(confidences) if confidences else 0.0,
            "transcription_ms": round((monotonic() - started) * 1000),
            "words": [word for segment in segments for word in segment.get("result", [])],
        }

    def open_stream(self):
        decoder = self.recognizer(self.model, SAMPLE_RATE)
        decoder.SetWords(True)
        decoder.SetPartialWords(True)
        return decoder

    def open_speaker_stream(self):
        if not (SPEAKER_MODEL_PATH / "final.ext.raw").is_file():
            raise SpeechUnavailable("Install vosk-model-spk-0.4 to use automatic speakers.")
        if self.speaker_model is None:
            try:
                from vosk import SpkModel
                self.speaker_model = SpkModel(str(SPEAKER_MODEL_PATH))
            except Exception as exc:
                raise SpeechUnavailable("Could not load the local speaker model.") from exc
        decoder = self.open_stream()
        decoder.SetSpkModel(self.speaker_model)
        return decoder


class Rehearsal:
    def __init__(self, transcribe=None, reasoner=None, *, timely_sessions=None, prepare_sessions=False):
        self.transcribe = transcribe
        self.engine = None
        self.completed = None
        self.phase = "idle"
        self.started = 0.0
        self.input_kind = None
        self.audio_operations = []
        self.live = None
        self.suspended_capture = None
        self.compact_stream_response = False
        self.closed_stream = None
        self.speakers = SessionSpeakers()
        self.reasoner = reasoner
        self.parent_chat = None
        self.coaching_jobs = None
        self.last_coaching_health = None
        from .session_starters import SessionWorkshop
        planning_limit = None if getattr(reasoner, 'fast_live', False) else 10
        self.session_starters = SessionWorkshop(getattr(reasoner, 'provider', None),
                                                timely_sessions=timely_sessions, max_attempts=planning_limit)
        from .session_preparation import SessionPreparation
        self.session_preparer = SessionPreparation(getattr(reasoner, 'provider', None) if prepare_sessions else None,
                                                  max_attempts=planning_limit)
        self.selected_preparation = None
        self.active_preparation = None

    def preparation_inputs(self, brief, *, child_id=None):
        return dict(context=(), binding=None, is_current=None, target_child_id=child_id)

    @staticmethod
    def _preparation_brief(brief):
        result = {key: value for key, value in (brief or {}).items()
                  if key not in ('prepared_investigations', 'session_preparation', 'plan_preparation', 'saved_plan')}
        saved = (brief or {}).get('saved_plan') or {}
        if saved.get('starter_id') and saved.get('content_revision') == result.get('content_revision'):
            # Saving a draft changes its start alias, not the preparation's
            # inputs. The original content revision and source guards still apply.
            result['starter_id'] = saved['starter_id']
        return result

    def warm_preparation(self, brief, *, context=(), binding=None, is_current=None, target_child_id=None):
        """Prepare only the chosen invitation, without waiting for the provider."""
        if self.phase == 'live':
            return self.preparation_status()
        previous = self.selected_preparation
        if (previous and previous['target_child_id'] == target_child_id and previous['binding'] == binding
                and self._preparation_brief(previous['brief']) == self._preparation_brief(brief)
                and self.preparation_status()['status'] != 'DISCARDED'):
            return self.preparation_status()
        identity = dict(source_scope=binding, child_id=target_child_id)
        token = self.session_preparer.start(brief, context=context, binding=identity, is_current=is_current)
        if (previous and previous['token'] != token and
                self.session_preparer.status(previous['token'])['status'] in ('QUEUED','WAITING_FOR_TOPIC')):
            self.session_preparer.discard(previous['token'])
        self.selected_preparation = dict(token=token, brief=deepcopy(brief),
            binding=deepcopy(binding), is_current=is_current, target_child_id=target_child_id, applied=False)
        if self.session_preparer.status(token)['status'] == 'WAITING_FOR_TOPIC':
            self.selected_preparation['awaiting_topic'] = True
        return self.preparation_status()

    def preparation_status(self):
        record = self.active_preparation if self.phase == 'live' else self.selected_preparation
        if not record:
            return dict(status='NOT_REQUESTED', in_use=False)
        return dict(self.session_preparer.status(record['token']), in_use=record['applied'])

    def speech_readiness(self, language, *, verify=False):
        provider = self.transcribe
        check = provider.verify_retention if verify and hasattr(provider, 'verify_retention') else provider.readiness
        if language == 'ko' and hasattr(provider, 'session_settings'):
            return check(language='ko')
        return check()

    def reviewed_preparation(self, brief, child_id):
        """Freeze only this selection's linked material. Caller rechecks refs at commit."""
        result = deepcopy(brief)
        refs = []
        material = result.get('prepared_investigations')
        if material:
            if not result.get('plan_preparation'):
                origin_id = result.get('starter_id') or result.get('conundrum_id')
                result['plan_preparation'] = dict(id=origin_id, version=material_version(material))
            return result, refs
        selection = self.selected_preparation
        if (self.phase == 'live' or not selection or selection['target_child_id'] != child_id
                or selection['brief'] != brief):
            return result, refs
        material = self.session_preparer.result(selection['token'])
        if material:
            current = selection['is_current']
            if current is not None and not current():
                raise ValueError('The family history behind this plan has changed.')
            result['prepared_investigations'] = material
            result['plan_preparation'] = dict(id=selection['token'], version=material_version(material))
            refs = deepcopy((selection['binding'] or {}).get('source_refs', []))
        return result, refs

    def live_opening(self, engine):
        state = engine.state
        if (engine.closed or engine.discussion_boundary or not participation_active(state.controls)
                or (getattr(self, 'context_session', None) and not state.controls['context_consent_active'])
                or self.preparation_status()['status'] == 'DISCARDED'):
            return None
        brief = state.session_brief or {}
        # Only the live brief carries material whose source bindings survived the
        # handoff. Never revive a discarded preview from the preparation cache.
        guide = opening_guide(brief, brief.get('prepared_investigations'))
        if guide and guide['follow_up']:
            from .ede.guidance_stack import opening_material_wording
            from .ede.state import normalize
            if normalize(guide['follow_up']) in opening_material_wording(state):
                guide['follow_up'] = None
        return guide

    def _remove_prepared_material(self, record):
        engine = self.engine
        if not engine or not record or not record.get('applied'):
            return
        with engine.lock:
            brief = engine.state.session_brief or {}
            if (brief.get('session_preparation') or {}).get('id') != record['token']:
                return
            ids = {item['id'] for item in brief.get('prepared_investigations', [])}
            engine.state.session_brief = self._preparation_brief(brief)
            engine.state.version += 1
            engine.discard_older_results('SESSION_PREPARATION_INVALIDATED')
            engine.preparation.clear('SESSION_PREPARATION_INVALIDATED')
            affected = set()
            for item in engine.state.display_history:
                origin = (item.get('reference_delivery') or {}).get('based_on_state_version',item.get('state_version',-1))
                if (item.get('prepared_investigation_id') in ids or
                        origin >= record.get('applied_version',float('inf'))):
                    affected.add(item['display_id'])
                    item['invalidated'] = True
                    for key in ('guidance','proposals','card_context','knowledge_sources','context_sources'):
                        item.pop(key,None)
                    if (not engine.state.stack_enabled and
                            (engine.state.active_card or {}).get('display_id') == item['display_id']):
                        engine.state.clear_card('SESSION_PREPARATION_INVALIDATED', self.now())
            if engine.state.stack_enabled and affected:
                from .ede.guidance_stack import remove_items
                remove_items(engine.state, affected, 'SESSION_PREPARATION_INVALIDATED', self.now())
            engine.state.learning_history = [item for item in engine.state.learning_history
                if item.get('display_id') not in affected and
                item.get('created_at_version',0) < record.get('applied_version',float('inf'))]
            engine.state.interaction_context = None
            engine.state.learning_revision += 1
            engine.state.decisions = [item for item in engine.state.decisions
                if item.get('state_version',0) < record.get('applied_version',float('inf'))]
            if self.coaching_jobs:
                self.coaching_jobs.discard_context_work()
        record['applied'] = False

    def discard_session_preparation(self):
        self._remove_prepared_material(self.active_preparation)
        self.session_preparer.clear()
        self.selected_preparation = self.active_preparation = None

    def poll_preparation(self):
        """Attach ready optional material at an idle point; preserve active advice."""
        record, engine = self.active_preparation, self.engine
        if not record or not engine or self.phase != 'live':
            return self.preparation_status()
        topic = record.get('topic_reference')
        if (engine.closed or not engine.state.controls['consent_active'] or
                topic and not self._topic_still_current(engine,topic) or
                engine.discussion_boundary or self._preparation_brief(engine.state.session_brief) !=
                self._preparation_brief(record['brief'])):
            self._remove_prepared_material(record)
            self.session_preparer.discard(record['token'])
            return self.preparation_status()
        if record.get('awaiting_topic'):
            state = engine.state
            if not participation_active(state.controls) or record.get('checked_topic_version') == state.version:
                return self.preparation_status()
            record['checked_topic_version'] = state.version
            from .session_preparation import substantive_topic_turn
            from .ede.contracts import reliable_turn
            trial = state.controls.get('soniox_native_confidence_trial',False)
            with engine.lock:
                turn = next((t for t in islice(state.dialogue_turns(reverse=True),12)
                             if reliable_turn(t,soniox_trial=trial) and substantive_topic_turn(t)),None)
            if turn:
                topic = (turn['turn_id'],turn['transcript_version'],turn['speaker'],turn['speaker_id'])
                parent_guard = record['is_current']
                def current():
                    return (participation_active(engine.state.controls) and self._topic_still_current(engine,topic)
                            and (parent_guard is None or parent_guard()))
                if self.session_preparer.start_from_turn(record['token'],turn,current):
                    record['topic_reference'] = topic
                    record.pop('awaiting_topic')
            return self.preparation_status()
        material = None
        if record['applied']:
            if monotonic()-record.get('validated_at',0) < 1:
                return self.preparation_status()
        else:
            if any(engine.state.controls[key] for key in ('paused', 'safety_event', 'child_wants_stop')):
                return self.preparation_status()
            jobs = self.coaching_jobs
            if jobs and (jobs.future or jobs.scope_probe or jobs.ready_candidate):
                return self.preparation_status()
            material = self.session_preparer.result(record['token'])
            if material is None:
                return self.preparation_status()
        current = record['is_current']
        try:
            valid = current is None or current()
        except (ValueError, KeyError):
            valid = False
        if not valid:
            self._remove_prepared_material(record)
            self.session_preparer.discard(record['token'])
            return self.preparation_status()
        record['validated_at'] = monotonic()
        if material is not None:
            with engine.lock:
                # Authored pools already belong to the original selected brief.
                if not engine.state.session_brief.get('prepared_investigations'):
                    engine.state.session_brief = dict(engine.state.session_brief,
                        prepared_investigations=material, session_preparation=dict(
                            id=record['token'], version=material_version(material), origin='LLM_OPTIONAL_PRESESSION_MATERIAL',
                            evidence_status='HYPOTHETICAL_NOT_OBSERVED_OR_VERIFIED'))
                    engine.state.version += 1
                    engine.preparation.clear('SESSION_PREPARATION_READY')
                    if self.coaching_jobs:
                        self.coaching_jobs.refresh_prepared_investigations()
                record['applied'] = True
                record['applied_version'] = engine.state.version
        return self.preparation_status()

    def prepare_starter(self, selection, *, child_id=None):
        return self.session_starters.prepare(selection)

    def _topic_still_current(self, engine, reference):
        if self.engine is not engine or self.phase != 'live' or engine.closed or engine.discussion_boundary:
            return False
        from .ede.contracts import reliable_turn
        with engine.lock:
            state = engine.state
            tid,revision,role,speaker = reference
            turn = state.turns.get(tid)
            return bool(state.controls['consent_active'] and turn and turn['transcript_version']==revision
                        and turn['speaker']==role and turn['speaker_id']==speaker
                        and reliable_turn(turn,soniox_trial=state.controls.get('soniox_native_confidence_trial',False)))

    def begin(self, consent, input_kind="ADULT_AUDIO", topic=TOPIC, *, coaching_enabled=True,
              conundrum=None, starter=None, starter_child_id=None, language='en'):
        language = session_language(language)
        if consent is not True:
            raise ValueError("Confirm development-input consent before starting.")
        if input_kind not in ("SYNTHETIC_TEXT", "ADULT_AUDIO"):
            raise ValueError("Choose synthetic text or adult development audio.")
        if conundrum is not None and starter is not None:
            raise ValueError('Choose one starting point.')
        brief = self.prepare_starter(starter if starter is not None else conundrum, child_id=starter_child_id)
        if brief:
            if language == 'ko' and not brief.get('saved_plan'):
                brief = dict(brief, language=language)
            topic = brief['title'] + (': ' + brief['question'] if brief.get('question') else '')
        if not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 500:
            raise ValueError("Provide a topic between 1 and 500 characters.")
        if self.engine and self.phase == "live":
            raise ValueError("End the active session before starting another.")
        state = ConversationState(uuid4().hex, topic=topic.strip(), language=language)
        state.session_brief = brief
        reasoner = self.reasoner if coaching_enabled else None
        self.engine = Engine(state, reasoner or DisabledReasoner(), require_render_ack=True, stack_enabled=True,
                             session_clock=self.now)
        provider=getattr(self.engine.reasoner,'provider',None)
        family = getattr(self, 'context_service', None)
        permitted = coaching_enabled and not getattr(self.engine.reasoner, 'attribution_only', False)
        self.parent_chat = ParentChat(provider if permitted and callable(getattr(provider, 'request', None)) else None,
                                      needs_family_consent=bool(family and not family.recording_test))
        self._telemetry_start=len(getattr(provider,'telemetry',[]))
        self._provider_calls_start=getattr(provider,'calls',0)
        self._restored_metrics_incomplete=False
        if self.engine.reasoner.mode == "REAL_LLM":
            self.coaching_jobs = CoachingJobs(self.engine, self.apply_model_speakers, self.speakers.public,
                on_idle=self.poll_preparation,
                quiet_ms=120 if (getattr(self.engine.reasoner,'contract','') in ('guidance.v1.2','guidance.v1.4','guidance.v1.5')
                    and not getattr(self.engine.reasoner,'context_enabled',False)) else 0)
        self.completed = None
        self.engine.controls(consent_active=True)
        self.started = monotonic()
        self.input_kind = input_kind
        self.audio_operations = []
        self.closed_stream = None
        self.speakers.clear()
        self.active_preparation = None
        if brief and coaching_enabled and getattr(self.engine.reasoner, 'delivery_enabled', True):
            selected = self.selected_preparation
            if (not selected or selected.get('target_child_id') != starter_child_id or
                    self._preparation_brief(selected['brief']) != self._preparation_brief(brief)):
                self.warm_preparation(brief, **self.preparation_inputs(brief, child_id=starter_child_id))
            if self.selected_preparation:
                self.active_preparation = dict(self.selected_preparation, applied=False)
        self.phase = 'live'
        if self.active_preparation:
            self.poll_preparation()
        from .live_coach_context import session_plan
        return dict(session_id=state.session_id, language=language, topic=state.topic, session_brief=state.snapshot(0)['session_brief'],
                    session_plan=session_plan(state.session_brief), opening_guide=self.live_opening(self.engine), stt_mode=getattr(self.transcribe,'mode',STT_MODE),
                    coach_mode=self.engine.reasoner.mode, role_source=ROLE_SOURCE,
                    input_kind=input_kind, preparation=self.preparation_status(), diagnostics=self.diagnostics(state.session_id))

    def current(self, session_id):
        if not self.engine or session_id != self.engine.state.session_id or self.phase != "live":
            raise ValueError("This session has ended. Start a new rehearsal.")
        return self.engine

    def now(self):
        return round((monotonic() - self.started) * 1000)

    def decision(self, engine):
        self.poll_preparation()
        if self.coaching_jobs:
            latest = engine.state.latest_turn()
            if latest is None:
                return dict(decision="DEFER", reason_codes=["NO_COMPLETED_TURN"], display_id=None, guidance=None)
            if (latest["transcript_status"] in ("FINAL", "CORRECTED") and
                    engine.state.controls["asr_reliability"] == "ADEQUATE"):
                self.coaching_jobs.submit(self.now())
                return dict(decision="DEFER", reason_codes=["STRUCTURED_REASONER_PENDING"], display_id=None, guidance=None)
            # Record the Governor's gate. The engine does not call the model for ineligible input.
        candidate = engine.prepare(self.now())
        decision = engine.commit(candidate, self.now())
        keys = ("decision", "reason_codes", "display_id", "guidance", "knowledge_sources") if 'guidance' in decision else (
            "decision", "reason_codes", "display_id", "proposals")
        return {key: decision.get(key) for key in keys}

    def turn_evidence(self, turn):
        from .ede.transcript_evidence import transcript_evidence
        return transcript_evidence(turn, soniox_trial=bool(self.engine and
            self.engine.state.controls.get('soniox_native_confidence_trial')))

    def turn_view(self, turn):
        evidence = self.turn_evidence(turn)
        return dict(deepcopy(turn), id=turn['turn_id'], reliable=evidence['eligible'],
                    transcription_evidence=evidence)

    def coaching_health(self):
        from .coaching_health import summary
        return summary(self)

    def view(self, session_id, since_revision=None, *, include_turns=False, verify_display_id=None,
             include_diagnostics=True, include_history=True, include_parent_chat=False,
             browser_hidden=None, visibility_time_ms=None, verify_display_ids=None):
        engine = self.current(session_id)
        if verify_display_ids is not None and (
                not isinstance(verify_display_ids, list) or len(verify_display_ids) > 10 or
                any(not isinstance(i, str) or not 1 <= len(i) <= 160 for i in verify_display_ids)):
            raise ValueError('Invalid list of guidance delivery IDs.')
        engine.browser_visibility(browser_hidden, visibility_time_ms, self.now())
        self.poll_stream()
        self.poll_preparation()
        if self.coaching_jobs:
            self.coaching_jobs.pump(self.now())
        last = engine.state.decisions[-1] if engine.state.decisions else {}
        paced = bool(self.coaching_jobs and self.coaching_jobs.cadence)
        with engine.lock:
            now = self.now()
            presentation = engine.presentation(now)
            current_card = presentation.get('card') or {}
            ready_to_paint = not paced or self.coaching_jobs.check_active_presentation(now)
            buffered_ids = []
            if verify_display_ids and browser_hidden is False and not engine.browser_hidden and ready_to_paint:
                from .ede.guidance_stack import claim_buffered
                candidates = [card['display_id'] for card in presentation.get('guidance_stack', ())
                              if card.get('buffered_while_hidden') and card['display_id'] in verify_display_ids
                              and (not paced or self.coaching_jobs.buffered_point_current(card))]
                buffered_ids = claim_buffered(engine.state, candidates, now)
                if buffered_ids:
                    presentation = engine.presentation(now)
                    current_card = presentation.get('card') or {}
            stack = presentation.pop('guidance_stack', None)
            live_cards = [current_card] if stack is None else stack
            if include_turns:
                from .live_coach_context import workspace_context
                parent_workspace = workspace_context(engine, live_cards, now)
                current_opening = self.live_opening(engine)
            visible_ids = {card.get('display_id') for card in live_cards}
            for card in live_cards:
                if card.get('previous_wording'):
                    visible_ids.add(card['previous_wording']['display_id'])
        if since_revision == presentation['revision'] and verify_display_id is None and not verify_display_ids:
            presentation = dict(revision=presentation['revision'], unchanged=True)
        result = dict(schema_version='guided.view.v1', session_id=session_id, language=engine.state.language,
            server_now_ms=self.now(),
            state_version=engine.state.version, coach_mode=engine.reasoner.mode,
            paused=engine.state.controls['paused'], presentation=presentation,
            status=dict({key: last.get(key) for key in ('decision', 'reason_codes', 'error')},
                pending=bool(self.coaching_jobs and (self.coaching_jobs.future or self.coaching_jobs.pending
                    or self.coaching_jobs.ready_candidate or self.coaching_jobs.scope_probe)),
                research_pending=bool(engine.research and engine.research.diagnostics()['pending'])))
        result['session_preparation'] = self.preparation_status()
        if result['paused'] and getattr(self.transcribe,'mode',None)=='SONIOX_STT_LIVE_SERVICE':
            result['speaker_context_held']=self.suspended_capture is not None
        if stack is not None:
            result['guidance_stack'] = stack
        if include_diagnostics:
            result['coaching_health'] = self.coaching_health()
        if paced:
            result['waitable_coach_work'] = bool(self.coaching_jobs.view_futures())
            result['prepared_release_in_ms'] = self.coaching_jobs.release_in(now)
            result['verify_scheduled_display'] = True
            set_id = current_card.get('automatic_set_id')
            issued_ids = [card['display_id'] for card in live_cards if set_id and not card.get('buffered_while_hidden') and
                          card.get('automatic_set_id') == set_id and card.get('delivery_status') == 'ISSUED']
            if ready_to_paint and not engine.browser_hidden and verify_display_id is not None and (
                    (verify_display_id == current_card.get('display_id') and not current_card.get('buffered_while_hidden'))
                    or verify_display_id in issued_ids):
                result['verified_display_id'] = verify_display_id
                if issued_ids:
                    result['verified_display_ids'] = issued_ids
            if include_diagnostics:
                result['delivery_cadence']=dict(interval_ms=self.coaching_jobs.cadence.interval_ms,
                    next_due_at_ms=self.coaching_jobs.cadence.deadline,
                    slots=deepcopy(self.coaching_jobs.cadence.slots[-6:]))
                if self.coaching_jobs.recent_null is not None:
                    result['delivery_cadence']['identical_live_waits_reused'] = self.coaching_jobs.recent_null.hits
        if buffered_ids:
            result['verified_display_ids'] = list(dict.fromkeys(result.get('verified_display_ids', []) + buffered_ids))
        latest = engine.state.latest_turn()
        if latest:
            result['status']['transcription_evidence'] = self.turn_evidence(latest)
            result['status']['role_pending'] = latest['speaker'] not in ('PARENT','CHILD')
        if include_turns:
            from .ede.presentation import guidance_glance
            result['workspace_context'] = parent_workspace
            if paced and getattr(self.coaching_jobs, 'fast_live', False):
                result['live_card_first'] = True
            result['opening_guide'] = current_opening
            consent = engine.state.controls['consent_active']
            delivered = [record for record in engine.state.display_history
                if record.get('rendered_at_ms') is not None and not record.get('invalidated')][-20:] if consent else []
            result['guidance_glance'] = guidance_glance(engine.state, current_card)
            result['has_earlier_cards'] = any(record.get('guidance') and
                record['display_id'] not in visible_ids for record in delivered)
            if include_history:
                result['delivered_cards'] = deepcopy(delivered)
            # A durable talking point can cite speech older than the transcript
            # window. Send only those current sources, not the whole session.
            evidence_ids = dict.fromkeys(tid for card in live_cards
                for wording in (card, card.get('previous_wording') or {})
                for tid in (wording.get('guidance') or {}).get('evidence_turn_ids', []))
            evidence_turns = (engine.state.turns.get(turn_id) for turn_id in evidence_ids)
            result['guidance_evidence'] = [
                {field: turn[field] for field in ('turn_id', 'transcript_version', 'transcript_status', 'speaker', 'text')}
                for turn in sorted((turn for turn in evidence_turns if turn and
                    turn['transcript_status'] in ('FINAL', 'CORRECTED')), key=lambda turn: turn['start_ms'])
            ] if consent else []
            visible_turns = list(islice((turn for turn in reversed(engine.state.turns.values())
                                       if turn['transcript_status'] != 'RETRACTED'), 16))
            result['turns'] = [{field: turn[field] for field in
                                ('turn_id', 'transcript_version', 'transcript_status', 'speaker', 'speaker_id', 'text')}
                               for turn in reversed(visible_turns)]
        if hasattr(self.transcribe, 'comparison_view'):
            result['comparison'] = self.transcribe.comparison_view(session_id)
        if include_parent_chat:
            with engine.lock:
                if self.parent_chat:
                    self.parent_chat.sync(engine)
                    result['parent_chat'] = self.parent_chat.view()
                else:
                    result['parent_chat'] = dict(enabled=False, revision=0, pending=False, messages=[])
        return result

    def acknowledge_render(self, session_id, display_id, client_kind='UNSPECIFIED', browser_paint=None):
        if not isinstance(display_id, str) or not 1 <= len(display_id) <= 160:
            raise ValueError('Provide a guidance delivery ID.')
        engine = self.current(session_id)
        with engine.lock:
            record = next((row for row in reversed(engine.state.display_history)
                           if row['display_id'] == display_id), None)
            if (record and record.get('buffered_while_hidden') and record.get('rendered_at_ms') is None
                    and self.coaching_jobs and self.coaching_jobs.cadence
                    and not self.coaching_jobs.buffered_point_current(record)):
                raise ValueError('Conversation changed before the queued point appeared.')
            return engine.acknowledge_render(display_id, self.now(), client_kind=client_kind, browser_paint=browser_paint)

    def diagnostics(self, session_id):
        if session_id is None and self.engine:
            session_id = self.engine.state.session_id
        engine = self.current(session_id)
        self.poll_stream()
        if self.coaching_jobs:
            self.coaching_jobs.pump(self.now())
        snapshot = engine.state.snapshot(self.now())
        return dict(schema_version=SCHEMA_VERSION, session_id=session_id, state_version=engine.state.version,
                    server_now_ms=self.now(),
                    presentation=engine.presentation(self.now()),
                    presentation_events=deepcopy(engine.state.presentation_events),
                    input_kind=self.input_kind,
                    stt_mode="NOT_USED_SYNTHETIC_TEXT" if self.input_kind == "SYNTHETIC_TEXT" else getattr(self.transcribe,'mode',STT_MODE),
                    speech_providers=dict(live=getattr(self.transcribe,'mode',STT_MODE),
                        file=getattr(self.transcribe,'mode',STT_MODE),
                        live_confidence_kind=getattr(self.transcribe,'confidence_kind','VOSK_WORD_CONFIDENCE_UNCALIBRATED'),
                        file_confidence_kind=getattr(self.transcribe,'confidence_kind','VOSK_WORD_CONFIDENCE_UNCALIBRATED'),
                        file_endpoint_scope='COMPLETE_WAV_TURNS_ONLY', live_accuracy='NOT_ESTABLISHED'),
                    coach_mode=engine.reasoner.mode,
                    turns=[self.turn_view(turn) for turn in engine.state.turns.values()],
                    events=deepcopy(engine.state.events[-200:]),
                    context=dict(topic=snapshot["active_topic"], tracks=snapshot["tracks"],
                                 final_turn_ids=[turn["turn_id"] for turn in snapshot["session_evidence"]],
                                 eligible_evidence_turn_ids=[turn["turn_id"] for turn in snapshot["session_evidence"]
                                     if self.turn_view(turn)["reliable"] and turn["speaker"] in ("PARENT", "CHILD")],
                                 pending_parent_question=snapshot["pending_parent_question"],
                                 question_detection="QUESTION_MARK_HEURISTIC",
                                 observations=snapshot["observations"],
                                 semantic_context_status='EVIDENCE_LINKED' if snapshot['interaction_context'] else 'EMPTY',
                                 interaction=snapshot['interaction_context'],parent_voice=snapshot['parent_voice'],
                                 learning_revision=snapshot['learning_revision'],
                                 learning_history=public_learning_history(snapshot['learning_history']),
                                 family_context_count=len(snapshot["family_context"])),
                    last_decision=deepcopy(engine.state.decisions[-1]) if engine.state.decisions else None,
                    input_status=(dict(decision='DEFER',reason_codes=['SEGMENT_NOT_FINAL'],
                                       turn_id=snapshot['latest_turn']['turn_id'],input_gate_only=True)
                        if snapshot['latest_turn'] and snapshot['latest_turn']['transcript_status']=='PARTIAL' else None),
                    decision_timeline=[dict(decision=decision['decision'],reason_codes=decision['reason_codes'],
                        state_version=decision['state_version'],decided_at_ms=decision.get('decided_at_ms'),
                        message=(decision.get('guidance') or {}).get('message') if decision.get('issued') else None)
                        for decision in engine.state.decisions[-20:]],
                    invalidations=deepcopy(engine.state.invalidations),
                    audio_operations=deepcopy(self.audio_operations),
                    live_stream=self.live.status() if self.live else None,
                    speakers=self.speakers.public(),
                    knowledge=dict(mode=snapshot['knowledge_context']['mode'],
                                   status=snapshot['knowledge_context']['status'],
                                   available_source_ids=[n['source_id'] for n in snapshot['knowledge_context']['notes']]),
                    research=engine.research.diagnostics() if engine.research else dict(mode='NOT_CONFIGURED'),
                    preparation=engine.preparation_diagnostics(snapshot['now_ms']),
                    retention=dict(text="SESSION_MEMORY", audio="NO_SESSION_AUDIO_STORAGE",
                                   physical_erasure="NOT_VERIFIED",
                                   external_provider="OPENAI_TEXT_ONLY" if engine.reasoner.mode == 'REAL_LLM' else 'NOT_USED',
                                   external_provider_retention="NOT_VERIFIED" if engine.reasoner.mode == 'REAL_LLM' else 'NOT_APPLICABLE'))

    def ingest(self, session_id, payload, *, include_diagnostics=True):
        engine = self.current(session_id)
        # Retries of an accepted event must not add a revision or another coaching set.
        if isinstance(payload, dict) and isinstance(payload.get("event_id"), str):
            old = next((event for event in engine.state.events if event.get("event_id") == payload["event_id"]), None)
            if old:
                original = {key: old[key] for key in EVENT_SCHEMA["properties"]}
                if original != payload:
                    raise ValueError("This event ID has already been used with different content.")
                result=dict(duplicate_event=True)
                if include_diagnostics:result['diagnostics']=self.diagnostics(session_id)
                return result
        previous = engine.state.turns.get(payload.get("turn_id")) if isinstance(payload, dict) else None
        event = validate_event(payload, session_id, previous)
        if event["input_kind"] != self.input_kind:
            raise ValueError("The event input kind differs from this session.")
        if len(engine.state.events) >= MAX_SESSION_EVENTS or (not previous and len(engine.state.turns) >= MAX_SESSION_TURNS):
            raise ValueError("The development session is full. End it before starting another.")
        engine.push(dict(event,received_at_ms=self.now()))
        latest = engine.state.latest_turn()
        engine.controls(asr_reliability="ADEQUATE" if latest and self.turn_view(latest)["reliable"] else "INSUFFICIENT")
        # Partial text is input state, not a coaching attempt. Preserve every
        # validated event/version and live transcript update, but do not build
        # model snapshots, checkpoint history or append empty decisions per word.
        # Completed/corrected/reassigned/retracted evidence keeps the full path;
        # every proposed card still goes through the unchanged Governor.
        decision = (dict(decision='DEFER', reason_codes=['SEGMENT_NOT_FINAL'],
                         display_id=None, guidance=None)
                    if event['event_type']=='TRANSCRIPT_PARTIAL' else self.decision(engine))
        result = dict(turn=self.turn_view(engine.state.turns[event["turn_id"]]),**decision)
        if include_diagnostics:result['diagnostics']=self.diagnostics(session_id)
        return result

    def start_stream(self, session_id, stream_id, speaker, *, compact_response=False):
        engine = self.current(session_id)
        if self.input_kind != "ADULT_AUDIO" or not participation_active(engine.state.controls):
            raise ValueError("Start or resume an adult-audio session before streaming.")
        if not isinstance(stream_id, str) or not 1 <= len(stream_id) <= 40 or speaker not in ("PARENT", "CHILD", "UNKNOWN", "AUTO"):
            raise ValueError("Provide a capture ID and the role being read.")
        if self.live:
            if (self.live.stream_id == stream_id and self.live.speaker == speaker
                    and self.compact_stream_response == compact_response):
                return dict(stream=self.live.status())
            raise ValueError("Finish the current capture before changing roles.")
        if self.closed_stream and self.closed_stream[0] == stream_id:
            raise ValueError("This capture has finished. Use a new capture ID.")
        if len(self.audio_operations) >= MAX_CAPTURES:
            raise ValueError("The development session has reached its capture limit.")
        try:
            if engine.state.language == 'ko' and (
                    getattr(self.transcribe, 'mode', '') != 'SONIOX_STT_LIVE_SERVICE'
                    or not getattr(self.transcribe, 'key', True)):
                raise SpeechUnavailable('한국어 음성 세션에는 Soniox 연결이 필요합니다.', code='KOREAN_SONIOX_REQUIRED')
            if self.transcribe is None:
                self.transcribe = LocalEnglishSpeech()
            custom=hasattr(self.transcribe,'open_capture')
            if not custom and not hasattr(self.transcribe, "open_stream"):
                raise SpeechUnavailable("The selected speech adapter does not support streaming.")
            if not custom and speaker == "AUTO" and not hasattr(self.transcribe, "open_speaker_stream"):
                raise SpeechUnavailable("The selected speech adapter does not support automatic speakers.")
            parked=self.suspended_capture
            if parked and (parked.session_id!=session_id or parked.speaker!=speaker or not parked.keep_suspended()):
                self.release_suspended()
                parked=None
            if parked:
                parked.resume(stream_id,self.now())
                self.audio_operations[-1]['application_reference']='RELEASED'
                self.live,self.suspended_capture=parked,None
            elif custom:
                options = {'language': 'ko'} if engine.state.language == 'ko' else {}
                self.live=self.transcribe.open_capture(session_id,stream_id,speaker,self.now(),self.speakers,**options)
            else:
                decoder = self.transcribe.open_speaker_stream() if speaker == "AUTO" else self.transcribe.open_stream()
        except SpeechUnavailable as exc:
            self.audio_operations.append(dict(operation_id=stream_id, received_bytes=0, audio_ms=0,
                state="OPEN_BLOCKED", request_buffer="NO_CHUNK_RECEIVED", received_at_ms=self.now(),
                raw_audio_retained_by_session=False, physical_erasure="NOT_VERIFIED", error_code=exc.code))
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            raise SpeechUnavailable("Could not initialize the live speech decoder.") from exc
        if not custom:
            self.live = LiveTranscription(decoder, session_id, stream_id, speaker, self.now(), self.speakers)
        self.compact_stream_response = compact_response
        self.closed_stream = None
        self.audio_operations.append(dict(operation_id=stream_id, received_bytes=0, audio_ms=0,
            state="STREAMING", request_buffer="NO_CHUNK_RECEIVED", received_at_ms=self.now(),
            raw_audio_retained_by_session=False, physical_erasure="NOT_VERIFIED"))
        engine.controls(child_is_speaking=speaker == "CHILD")
        result = dict(stream=self.live.status())
        if not self.compact_stream_response:
            result['diagnostics'] = self.diagnostics(session_id)
        return result

    def assign_speaker(self, session_id, speaker_id, role):
        engine = self.current(session_id)
        if self.live or engine.state.controls["paused"]:
            raise ValueError("Finish capture and resume before assigning detected speakers.")
        self.speakers.validate_assignment(speaker_id, role)
        turns = [t for t in engine.state.turns.values() if t.get("speaker_id") == speaker_id
                 and t["transcript_status"] in ("FINAL", "CORRECTED")]
        if len(engine.state.events) + len(turns) * 2 >= MAX_SESSION_EVENTS:
            raise ValueError("The development session is full. Start another session.")
        self.speakers.assign(speaker_id, role)
        updates = []
        for turn in turns:
            updates.append(self.ingest(session_id, event_from_turn(session_id, turn, event_id=uuid4().hex,
                event_type="SPEAKER_REASSIGNED", speaker=role, role_source="PARENT_CORRECTION")))
        return dict(updates=updates, diagnostics=self.diagnostics(session_id))

    def apply_model_speakers(self, candidate):
        engine = self.engine
        if not engine or engine.state.controls['paused'] or not engine.state.controls['consent_active']:
            return False
        assignments = candidate.get('speaker_assignments', [])
        if candidate['snapshot_version'] != engine.state.version:
            fence=candidate.get('preparation_fence')
            snapshot=engine.state.snapshot(self.now())
            if (candidate.get('error') or not fence or not engine.preparation.valid(fence,snapshot) or
                    any(engine.state.turns.get(item['turn_id'],{}).get('speaker') not in ('OTHER','UNKNOWN')
                        or engine.state.turns.get(item['turn_id'],{}).get('role_source')=='PARENT_CORRECTION'
                        for item in assignments)):
                return False
            # Initial role evidence remains usable after append-only speech.
            # This applies attribution only, never the old coaching decision.
            candidate['initial_attribution_survived_new_speech']=True
        turn_updates, roles = {}, {}
        for item in assignments:
            tid, sid, role = item['turn_id'], item['speaker_id'], item['role']
            turn = engine.state.turns.get(tid)
            if not turn or turn['transcript_status'] not in ('FINAL','CORRECTED') or role not in ('PARENT','CHILD','OTHER'):
                raise ValueError('INVALID_SPEAKER_ATTRIBUTION')
            self.speakers.validate_assignment(sid, role)
            if sid in roles and roles[sid] != role:
                raise ValueError('CONFLICTING_SPEAKER_ROLES')
            roles[sid] = role
            turn_updates[tid] = sid
        events = []
        for tid, turn in engine.state.turns.items():
            sid = turn_updates.get(tid, turn.get('speaker_id'))
            role = roles.get(sid, turn['speaker'])
            if turn['transcript_status'] not in ('FINAL','CORRECTED') or (
                    sid == turn.get('speaker_id') and role == turn['speaker']):
                continue
            events.append(validate_event(event_from_turn(engine.state.session_id, turn, event_id=uuid4().hex,
                event_type='SPEAKER_REASSIGNED', speaker=role, speaker_id=sid, role_source='PROVIDER'),
                engine.state.session_id, turn))
        if not events:
            return False
        if len(engine.state.events)+len(events)+1 >= MAX_SESSION_EVENTS:
            raise ValueError('SESSION_EVENT_LIMIT')
        for sid, role in roles.items():
            self.speakers.assign(sid, role)
        for event in events:
            engine.push(event)
        self.speakers.context_attributions.extend(dict(item, applied_at_version=engine.state.version) for item in assignments)
        self.speakers.context_attributions = self.speakers.context_attributions[-80:]
        latest = engine.state.snapshot(self.now())['latest_turn']
        engine.controls(asr_reliability='ADEQUATE' if latest and self.turn_view(latest)['reliable'] else 'INSUFFICIENT')
        return True

    def live_capture(self, session_id, stream_id):
        self.current(session_id)
        if not self.live or self.live.stream_id != stream_id:
            raise ValueError("This capture is closed. Start a new capture.")
        return self.live

    def stream_update(self, session_id, event):
        if isinstance(event,list):
            return [item for value in event for item in self.stream_update(session_id,value)]
        if not event:
            return []
        engine = self.current(session_id)
        engine.controls(child_is_speaking=event["speaker"] == "CHILD" and event["event_type"] == "TRANSCRIPT_PARTIAL")
        result = self.ingest(session_id, event, include_diagnostics=False)
        if self.coaching_jobs and event['event_type'] == 'TRANSCRIPT_RETRACTED':
            self.coaching_jobs.retract_preparation(event['turn_id'])
        return [result]

    def _prepare_live_speech(self):
        jobs = self.coaching_jobs
        if not jobs or not jobs.prepares_from_speech:
            return
        preparation_hint = getattr(self.live, 'preparation_hint', None)
        hint = preparation_hint() if preparation_hint else None
        stable = getattr(self.live, 'stable_preview', None)
        if stable:
            hint = stable
        if not hint:
            return
        turn_id, prefix = hint
        turn = self.engine.state.turns.get(turn_id)
        if turn:
            now = self.now()
            if jobs.pace_model_calls and jobs.holds_opening_topic(self.preparation_status(), now):
                return
            jobs.prepare_from_speech(turn, prefix, now)

    def poll_stream(self):
        if getattr(self,'_polling_live',False) or not self.live or not hasattr(self.live,'poll_events'): return
        self._polling_live=True
        try:
            for event in self.live.poll_events(): self.stream_update(self.live.session_id,event)
            # A provider can confirm tokens without changing the visible preview.
            self._prepare_live_speech()
        except SpeechUnavailable as exc:
            self.engine.controls(asr_reliability='INSUFFICIENT')
            self.audio_operations[-1]['error_code']=exc.code
            self.cancel_stream(self.live.session_id,self.live.stream_id,'PROVIDER_FAILED')
        finally: self._polling_live=False

    def stream_chunk(self, session_id, stream_id, sequence, audio):
        # The terminal packet may be retried after its socket was already flushed.
        if self.closed_stream and self.closed_stream[0] == stream_id and len(self.closed_stream) == 3:
            self.current(session_id)
            if self.closed_stream[2] == (sequence, sha256(audio).digest()):
                return dict(stream=deepcopy(self.closed_stream[1]['stream']), capture_limit_reached=True,
                            duplicate_chunk=True)
        live = self.live_capture(session_id, stream_id)
        duplicate, digest = live.validate_chunk(sequence, audio)
        if duplicate:
            return dict(deepcopy(live.last_response), duplicate_chunk=True)
        operation = self.audio_operations[-1]
        started = monotonic()
        try:
            event = live.accept(audio)
            updates = self.stream_update(session_id, event)
            self._prepare_live_speech()
        except Exception as exc:
            self.engine.controls(asr_reliability='INSUFFICIENT')
            operation['error_code']=getattr(exc,'code','ASR_PROCESSING_FAILED')
            self.cancel_stream(session_id, stream_id, "PROCESSING_FAILED")
            raise
        live.next_sequence += 1
        live.last_digest = digest
        stream = live.status()
        operation.update(received_bytes=operation["received_bytes"] + len(audio),
                         audio_ms=stream["audio_ms"], request_buffer="PROCESSING")
        if getattr(live,'limit_reached',False):
            final=self.finish_stream(session_id,stream_id)
            operation['stop_reason']='CAPTURE_LIMIT_REACHED'
            self.closed_stream=(*self.closed_stream,(sequence,digest))
            response=dict(stream=final['stream'], capture_limit_reached=True)
            if not self.compact_stream_response:
                response.update(updates=updates+final['updates'], view=self.view(session_id))
            return response
        response = dict(stream=stream)
        if not self.compact_stream_response:
            response.update(updates=updates, view=self.view(session_id))
        elif self.coaching_jobs:
            # Wake the normal, verified view when a card changes. Keep the
            # acknowledgement small and leave the card itself on /session/view.
            response['presentation_revision'] = self.engine.state.presentation_revision
        response['transcription_ms'] = round((monotonic() - started) * 1000)
        live.last_response = deepcopy(response)
        return response

    def finish_stream(self, session_id, stream_id, *, pause=False):
        self.current(session_id)
        if self.closed_stream and self.closed_stream[0] == stream_id:
            return dict(deepcopy(self.closed_stream[1]), duplicate_finish=True)
        live = self.live_capture(session_id, stream_id)
        retain = pause and callable(getattr(live,'suspend',None))
        try:
            if retain:
                try:event=live.suspend()
                except SpeechUnavailable:
                    # Recover any trailing final words through the normal close protocol.
                    # The next socket must acquire fresh identities.
                    retain=False
                    event=live.finish()
            else:event=live.finish()
            updates = self.stream_update(session_id, event)
        except Exception as exc:
            self.engine.controls(asr_reliability='INSUFFICIENT')
            self.audio_operations[-1]['error_code']=getattr(exc,'code','ASR_PROCESSING_FAILED')
            self.cancel_stream(session_id, stream_id, "PROCESSING_FAILED")
            raise
        if self.engine.state.controls["child_is_speaking"]:
            self.engine.controls(child_is_speaking=False)
        response = dict(stream=live.status(), updates=updates, finished=True)
        self.audio_operations[-1].update(state="PROCESSING_FINISHED", processing_finished_at_ms=self.now(),
                                         application_reference="RELEASED")
        if retain:
            self.suspended_capture=live
            self.audio_operations[-1]['application_reference']='MIC_RELEASED_SOCKET_SUSPENDED'
        else:live.release()
        self.live = None
        self.closed_stream = (stream_id, deepcopy(response))
        response["diagnostics"] = self.diagnostics(session_id)
        return response

    def cancel_stream(self, session_id, stream_id, state="CANCELLED"):
        self.current(session_id)
        if not self.live:
            if self.suspended_capture and self.suspended_capture.stream_id==stream_id:
                self.release_suspended()
            return dict(cancelled=True)
        live = self.live_capture(session_id, stream_id)
        event = live.retract()
        live.release()
        self.live = None
        self.audio_operations[-1].update(state=state, processing_finished_at_ms=self.now(),
                                         application_reference="RELEASED")
        self.engine.controls(child_is_speaking=False)
        if event:
            try:
                self.stream_update(session_id, event)
            except ValueError:
                self.audio_operations[-1]["transcript_cleanup"] = "STALE_OR_FULL_EVENT_STATE"
        return dict(cancelled=True, diagnostics=self.diagnostics(session_id))

    def release_suspended(self):
        if self.suspended_capture:
            self.suspended_capture.release()
            self.suspended_capture=None
            if self.audio_operations:
                self.audio_operations[-1]['application_reference']='RELEASED'

    def expire_stream(self):
        if self.suspended_capture:
            controls=self.engine.state.controls if self.engine else {}
            if (not controls.get('consent_active') or controls.get('child_wants_stop') or controls.get('safety_event')
                    or not self.suspended_capture.keep_suspended()):
                self.release_suspended()
        if self.live and monotonic() - self.live.last_activity > IDLE_SECONDS:
            self.cancel_stream(self.live.session_id, self.live.stream_id, "IDLE_EXPIRED")

    def add_audio(self, session_id, speaker, audio):
        engine = self.current(session_id)
        if engine.state.language == 'ko':
            raise SpeechUnavailable('한국어 음성은 세션의 실시간 마이크를 사용해 주세요.', code='KOREAN_SONIOX_REQUIRED')
        if self.live:
            raise ValueError("Finish the active live capture before uploading a WAV turn.")
        if engine.state.controls["paused"]:
            raise ValueError("Resume the session before reading a turn.")
        if self.input_kind != "ADULT_AUDIO":
            raise ValueError("Audio is disabled in a synthetic-text session.")
        if speaker not in ("PARENT", "CHILD", "UNKNOWN"):
            raise ValueError("Choose the role you are reading before speaking.")
        if len(engine.state.turns) >= MAX_SESSION_TURNS or len(self.audio_operations) >= MAX_CAPTURES:
            raise ValueError("The development session is full. End it before starting another.")
        duration = wav_duration_ms(audio)
        received_at = self.now()
        operation = dict(operation_id=uuid4().hex, received_bytes=len(audio), audio_ms=duration,
                         state="PROCESSING", request_buffer="CALLER_OWNED",
                         received_at_ms=received_at,
                         raw_audio_retained_by_session=False, physical_erasure="NOT_VERIFIED")
        self.audio_operations.append(operation)
        try:
            if self.transcribe is None:
                self.transcribe = LocalEnglishSpeech()
            result = self.transcribe(audio)
            text = result["text"]
            if not text:
                engine.controls(asr_reliability="INSUFFICIENT")
                response = dict(turn=None, **self.decision(engine))
            else:
                previous = next(reversed(engine.state.turns.values()), None)
                start = max(previous["end_ms"] if previous else 0, received_at - duration)
                words = []
                for word in result.get("words", []):
                    word_start = round(received_at - duration + word["start"] * 1000)
                    word_end = round(received_at - duration + word["end"] * 1000)
                    words.append(dict(text=word["word"], start_ms=max(start, min(received_at, word_start)),
                                      end_ms=max(start, min(received_at, word_end)), confidence=word["conf"]))
                response = self.ingest(session_id, dict(schema_version=SCHEMA_VERSION, session_id=session_id,
                    event_id=uuid4().hex, event_type="TRANSCRIPT_FINAL", turn_id=uuid4().hex, transcript_version=1,
                    speaker=speaker, speaker_id=None, role_source="UNASSIGNED" if speaker == "UNKNOWN" else ROLE_SOURCE,
                    text=text, start_ms=start, end_ms=received_at, source=result.get('source',getattr(self.transcribe, 'mode', STT_MODE)), input_kind="ADULT_AUDIO",
                    timing_source="SERVER_ESTIMATE", asr_confidence=result["confidence"], speaker_confidence=None,
                    overlap_ms=None, word_timings=words))
            operation["state"] = "PROCESSING_FINISHED"
            response.update(confidence=result["confidence"], transcription_ms=result["transcription_ms"])
        except Exception as exc:
            operation["state"] = "PROCESSING_FAILED"
            operation['error_code']=getattr(exc,'code','ASR_PROCESSING_FAILED')
            engine.controls(asr_reliability='INSUFFICIENT')
            raise
        finally:
            operation["processing_finished_at_ms"] = self.now()
            operation["application_reference"] = "RELEASED"
            audio = None
        response["diagnostics"] = self.diagnostics(session_id)
        return response

    def correct(self, session_id, payload):
        engine = self.current(session_id)
        turn_id = payload.get("turn_id")
        text = payload.get("text")
        role = payload.get("speaker")
        if (not isinstance(turn_id, str) or turn_id not in engine.state.turns or not isinstance(text, str)
                or not 1 <= len(text.strip()) <= 1000 or role not in ("PARENT", "CHILD", "OTHER", "UNKNOWN")):
            raise ValueError("Provide a valid turn, role, and corrected transcript.")
        if engine.state.controls["paused"]:
            raise ValueError("Resume the session before correcting a turn.")
        turn = engine.state.turns[turn_id]
        if payload.get("transcript_version", turn["transcript_version"]) != turn["transcript_version"]:
            raise ValueError("This turn has changed. Refresh it before correcting.")
        return self.ingest(session_id, event_from_turn(session_id, turn, event_id=uuid4().hex,
            event_type="TRANSCRIPT_CORRECTED", speaker=role, text=text.strip(),
            source="PARENT_CORRECTED_TRANSCRIPT", role_source="PARENT_CORRECTION",
            asr_confidence=None, speaker_confidence=None, word_timings=[]))

    def control(self, session_id, action):
        if self.completed and session_id == self.completed[0]:
            if action == "end":
                return self.completed[1]
            if action == "discard":
                self.completed = None
                return dict(discarded=True)
        engine = self.current(session_id)
        if action in ("pause", "resume"):
            if action == "pause" and self.live:
                self.cancel_stream(session_id, self.live.stream_id)
            engine.controls(paused=action == "pause")
            return dict(paused=engine.state.controls["paused"])
        if action == "end":
            self.release_suspended()
            self.last_coaching_health=self.coaching_health()
            if self.live:
                self.live.release()
                self.live = None
            if hasattr(self.transcribe, 'clear_comparison'):
                self.transcribe.clear_comparison(session_id)
            self.closed_stream = None
            self.speakers.clear()
            if self.coaching_jobs:
                self.coaching_jobs.close()
                self.coaching_jobs = None
            self.session_preparer.clear()
            self.selected_preparation = self.active_preparation = None
            engine.controls(paused=True)
            engine.close()
            result = dict(ended=True)
            self.phase = "ended"
            self.parent_chat = None
            self.engine = None
            self.audio_operations = []
            self.completed = (session_id, result)
            return result
        raise ValueError("Unknown session control.")


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, rehearsal, token, **kwargs):
        self.rehearsal = rehearsal
        self.token = token
        super().__init__(*args, **kwargs)

    def setup(self):
        super().setup()
        self.connection.settimeout(18)

    def log_message(self, format, *args):
        pass

    def reply(self, status, payload, *, cookie=None):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        try:
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            # The local client can close the page while a view is in flight.
            self.close_connection = True

    def do_GET(self):
        if self.path.startswith('/workbench-preview?'):
            return self._serve_workbench_preview()
        if self.server.friend_invite:
            if self.path in ('/', PILOT_PAGE):
                self.path = '/library?companion=1'
            elif self.path in ('/diagnostics', '/event-schema', '/guidance-schema'):
                return self.reply(404, dict(error='This page is unavailable.'))
        if self.path == '/conundrums/catalog':
            from .conundrums import catalog
            return self.reply(200, catalog())
        if self.path == '/guidance-schema':
            return self.reply(200, getattr(self.rehearsal.reasoner,'output_schema',GUIDED_SCHEMA))
        if self.path == "/event-schema":
            return self.reply(200, EVENT_SCHEMA)
        assets = {"/diagnostics": ("guided.html", "text/html; charset=utf-8"),
                  "/agora-icon.svg": ("agora-icon.svg", "image/svg+xml"),
                  "/favicon.ico": ("favicon.ico", "image/x-icon"),
                  "/library": ("library.html", "text/html; charset=utf-8"),
                  "/library?experience=1": ("library.html", "text/html; charset=utf-8"),
                  "/library?companion=1": ("library.html", "text/html; charset=utf-8"),
                  "/companion.js": ("companion-dist/companion.js", "text/javascript; charset=utf-8"),
                  "/companion.css": ("companion-dist/companion.css", "text/css; charset=utf-8"),
                  "/live-coach.js": ("companion-dist/live-coach.js", "text/javascript; charset=utf-8"),
                  "/live-coach.css": ("companion-dist/live-coach.css", "text/css; charset=utf-8"),
                  "/live-coach-context.mjs": ("live-coach-context.mjs", "text/javascript; charset=utf-8"),
                  "/library.js": ("library.js", "text/javascript; charset=utf-8"),
                  "/pilot-text.mjs": ("pilot-text.mjs", "text/javascript; charset=utf-8"),
                  "/child-notebook.mjs": ("child-notebook.mjs", "text/javascript; charset=utf-8"),
                  "/memory-capture.mjs": ("memory-capture.mjs", "text/javascript; charset=utf-8"),
                  "/material-photo.mjs": ("material-photo.mjs", "text/javascript; charset=utf-8"),
                  "/library.css": ("library.css", "text/css; charset=utf-8"),
                  "/fonts/PretendardVariable-1.3.9.woff2": ("fonts/PretendardVariable-1.3.9.woff2", "font/woff2"),
                  "/library-audio.js": ("library-audio.js", "text/javascript; charset=utf-8"),
                  "/conundrums.js": ("conundrums.js", "text/javascript; charset=utf-8"),
                  "/coaching-timing.mjs": ("coaching-timing.mjs", "text/javascript; charset=utf-8"),
                  "/talking-point.mjs": ("talking-point.mjs", "text/javascript; charset=utf-8"),
                  "/experience.css": ("experience.css", "text/css; charset=utf-8"),
                  "/transcript-text.mjs": ("transcript-text.mjs", "text/javascript; charset=utf-8"),
                  "/pcm-worklet.js": ("pcm-worklet.js", "text/javascript; charset=utf-8"),
                  "/guided.js": ("guided.js", "text/javascript; charset=utf-8"),
                  "/guided.css": ("guided.css", "text/css; charset=utf-8"),
                  "/style.css": ("style.css", "text/css; charset=utf-8")}
        has_workbench = bool(getattr(self.server, 'workbench', None) or getattr(self.server, 'account_mode', False))
        if has_workbench:
            assets.update({'/workbench': ('workbench.html', 'text/html; charset=utf-8'),
                           '/workbench-gallery': ('workbench.html', 'text/html; charset=utf-8'),
                           '/workbench.js': ('companion-dist/workbench.js', 'text/javascript; charset=utf-8'),
                           '/workbench.css': ('companion-dist/workbench.css', 'text/css; charset=utf-8')})
        if self.path=='/live.mjs':
            body=(WEB.parent/'iphone-experiment'/'live.mjs').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/javascript');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
        if self.path not in assets:
            return self.reply(404, dict(error="Unknown development page."))
        filename, mime = assets[self.path]
        file = WEB / filename
        if not file.is_file():
            return self.reply(404, dict(error="The requested development asset has not been built."))
        body = file.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "public, max-age=31536000, immutable" if mime == "font/woff2" else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        policy = "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
        if has_workbench and filename in ('workbench.html', 'library.html'):
            policy += f"; frame-src {self._workbench_origin()}/workbench-preview"
        self.send_header("Content-Security-Policy", policy)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _workbench_origin(self):
        if getattr(self.server, 'account_mode', False):
            return self.server.workbench_origin
        return f'http://127.0.0.1:{self.server.server_port}'

    def _workbench_access(self, workbench):
        """Validate the account against the actual runtime, including on iframe GETs."""
        access = self.server.friend_invite
        if not workbench or not access:
            return bool(workbench)
        return (getattr(self.server, 'account_mode', False)
                and access.identify(self.headers) == workbench.family)

    def _serve_workbench_preview(self):
        from .family.repository import ContextError
        from .family.workbench_preview import preview_document

        workbench = getattr(self.server, 'workbench', None)
        if (not self._workbench_access(workbench) or self.headers.get('Sec-Fetch-Dest') != 'iframe'
                or self.headers.get('Host') != urlsplit(self._workbench_origin()).netloc):
            return self.reply(404, {'error': 'WORKBENCH_PREVIEW_NOT_FOUND'})
        ticket = self.path.removeprefix('/workbench-preview?ticket=')
        try:
            grant_hash = (self.server.friend_invite.child_grant_digest(self.headers)
                          if getattr(self.server, 'account_mode', False) else None)
            document = preview_document(workbench.preview_document(ticket, required_grant_hash=grant_hash),
                                        ticket).encode('utf-8')
        except (PermissionError, ContextError):
            return self.reply(404, {'error': 'WORKBENCH_PREVIEW_NOT_FOUND'})
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=()')
        self.send_header('Content-Security-Policy', "sandbox allow-scripts; default-src 'none'; "
                         "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
                         "media-src data: blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
        self.send_header('Content-Length', str(len(document)))
        self.end_headers()
        self.wfile.write(document)

    def do_POST(self):
        if self.path.startswith('/workbench/'):
            return self._workbench_post()
        invite = self.server.friend_invite
        if invite and self.path == '/pilot/accept':
            return self._accept_invite(invite)
        if invite:
            authorized = invite.authorized(self.headers)
        else:
            received_token = self.headers.get("X-Agora-Key", "")
            authorized = compare_digest(received_token.encode(), self.token.encode())
        if not authorized:
            discard_small_request_body(self)
            message = ('Open your Agora invitation in this browser.' if invite else
                       'The rehearsal connection key is invalid.')
            return self.reply(403, dict(error=message))
        if invite and self.path in ('/diagnostics', '/recording/diagnostics'):
            return self.reply(404, dict(error='This endpoint is unavailable.'))
        recording = self.server.companion_recording
        recording_request = self.path.startswith('/recording/') and self.path != '/recording/export'
        if recording_request:
            route = self.path.removeprefix('/recording')
            if not recording or route not in COMPANION_RECORDING_ROUTES:
                discard_small_request_body(self)
                return self.reply(404, dict(error='The recording endpoint is unavailable.'))
            self.path = route
            self.rehearsal = recording.rehearsal
        try:
            length = int(self.headers.get("Content-Length", "0"))
            limit = 256000
            if self.path in ("/audio",'/family/voice-note'):
                limit = MAX_AUDIO_BYTES
            elif self.path == "/stream/chunk":
                limit = MAX_CHUNK_BYTES
            elif self.path in ('/companion/reply','/family/memory/photo','/family/planning/material'):
                from .session_materials import MATERIAL_PHOTO_LIMIT
                limit = MATERIAL_PHOTO_LIMIT
            elif self.path == '/family/project/note':
                from .family.project_artifacts import REQUEST_LIMIT
                limit = REQUEST_LIMIT
            if not 1 <= length <= limit:
                return self.reply(413, dict(error="The rehearsal input is empty or too large."))
            body = bytearray(self.rfile.read(length))
            if len(body) != length:
                raise ValueError("The request body is incomplete.")
            if self.path == '/session/chat':
                data = ask_parent_chat(self.rehearsal, json.loads(body), self.server.request_lock)
                status = 200
            else:
                use_normal_poll = self.path == '/session/view' and self._wait_for_coaching_view(body) is False
                with self.server.request_lock:
                    status, data = self._dispatch_post(body, recording, recording_request)
                if use_normal_poll and status == 200:
                    data['waitable_coach_work'] = False
            return self.reply(status, data)
        except ChatError as exc:
            return self.reply(exc.status, dict(error=str(exc), code=exc.code))
        except ValueError as exc:
            return self.reply(400, dict(error=str(exc)))
        except SpeechUnavailable as exc:
            return self.reply(503, dict(error=str(exc),code=exc.code))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return

    def _wait_for_coaching_view(self, body):
        # Check the client's last snapshot under lock, wait without it, then let
        # the normal route recheck household access, session and display validity.
        packet = json.loads(body)
        if not isinstance(packet, dict) or packet.get('wait_for_coach') is not True:
            return
        with self.server.request_lock:
            app = self.rehearsal
            jobs = app.coaching_jobs
            if (not jobs or not jobs.cadence or not app.engine or app.engine.closed or
                    app.engine.state.session_id != packet.get('session_id') or
                    app.engine.state.version != packet.get('after_state_version') or
                    app.engine.state.presentation_revision != packet.get('after_presentation_revision')):
                return
            futures = jobs.view_futures()
            timeout = .2 if app.input_kind == 'ADULT_AUDIO' else .5
        return jobs.wait_for_view(futures, timeout)

    def _accept_invite(self, invite):
        cookie = None
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if (0 < size <= 128 and invite.same_origin_post(self.headers)
                    and self.headers.get_content_type() == 'application/json'):
                value = json.loads(self.rfile.read(size))
                if isinstance(value, dict):
                    cookie = invite.redeem(value.get('invite'))
        except (ValueError, TimeoutError, ConnectionError):
            pass
        if cookie is None:
            return self.reply(403, dict(error='This invitation has expired or was opened in another browser.'))
        return self.reply(200, dict(accepted=True), cookie=cookie)

    def _dispatch_post(self, body, recording, recording_request):
        if self.path in ("/audio", "/stream/chunk",'/family/voice-note'):
            previous_operations = len(self.rehearsal.audio_operations)
            try:
                if self.path=='/family/voice-note':
                    family=getattr(self.rehearsal,'context_service',None)
                    if not family: raise ValueError('Family Context is not configured.')
                    data=family.voice_note(body,self.headers.get('X-Agora-Subject'),self.headers.get('X-Agora-Note-Kind','VOICE_NOTE'))
                elif self.path == "/stream/chunk":
                    data = self.rehearsal.stream_chunk(self.headers.get("X-Agora-Session"),
                        self.headers.get("X-Agora-Stream"), int(self.headers.get("X-Agora-Sequence", "-1")), body)
                else:
                    data = self.rehearsal.add_audio(self.headers.get("X-Agora-Session"),
                                                  self.headers.get("X-Agora-Role"), body)
            finally:
                body[:] = b"\0" * len(body)
                body.clear()
                new_operation = len(self.rehearsal.audio_operations) > previous_operations
                live_operation = (self.rehearsal.audio_operations and self.path == "/stream/chunk" and
                                  self.rehearsal.audio_operations[-1]["operation_id"] == self.headers.get("X-Agora-Stream"))
                if new_operation or live_operation:
                    self.rehearsal.audio_operations[-1]["request_buffer"] = "CLEARED"
                    self.rehearsal.audio_operations[-1]["buffer_cleared_at_ms"] = self.rehearsal.now()
            if self.path == "/audio" or data.get("updates"):
                data["diagnostics"] = self.rehearsal.diagnostics(self.headers.get("X-Agora-Session"))
        else:
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object.")
            family=getattr(self.rehearsal,'context_service',None)
            if self.path in ('/family/planning/voice/open', '/family/planning/voice/close'):
                from .family.planning_voice import voice_request
                return 200, voice_request(family, payload, self.path, self.server.request_lock)
            if recording_request and self.path == '/prepare':
                data = recording.prepare(payload)
            elif recording_request and self.path == '/start':
                data = recording.start(payload)
            elif not recording_request and self.path == '/start' and recording and recording.rehearsal.phase == 'live':
                raise ValueError('End the current recording before starting another conversation.')
            elif self.path == '/conundrums/select':
                from .conundrums import catalog
                data = catalog(payload.get('interest', ''))
                data['generation'] = self.rehearsal.session_starters.status()
            elif self.path == '/session-ideas/recommend' and family:
                data = family.recommend_starters(payload.get('child_id'), today=payload.get('feed_request', ''))
            elif self.path == '/session-ideas/generate' and family:
                data = family.generate_starters(payload)
            elif self.path == '/session-ideas/generate':
                data = self.rehearsal.session_starters.generate(payload, active=self.rehearsal.phase=='live')
            elif self.path == '/session-ideas/topic':
                data = self.rehearsal.session_starters.use_topic(payload, active=self.rehearsal.phase=='live',
                    language=family.language if family else 'en')
            elif self.path in ('/companion/inbox', '/companion/reply'):
                companion = getattr(family, 'companion', None)
                if companion is None:
                    return 404, dict(error='The fictional companion pilot is not running.')
                if self.path.endswith('/inbox'):
                    data = companion.inbox(payload)
                else:
                    from .session_starters import temporarily_unlocked
                    data = companion.reply(payload, provider_window=partial(temporarily_unlocked, self.server.request_lock))
            elif self.path in ('/conundrums/prepare','/session-ideas/prepare'):
                child_id = payload.pop('child_id',None) if family else None
                data = self.rehearsal.prepare_starter(payload, child_id=child_id)
                if data:
                    self.rehearsal.warm_preparation(data,
                        **self.rehearsal.preparation_inputs(data, child_id=child_id))
            elif self.path == '/preparation/status':
                data = (recording.preview_status(payload['starter_id'])
                        if recording_request and 'starter_id' in payload else self.rehearsal.poll_preparation())
            elif self.path.startswith('/family/'):
                if not family: raise ValueError('Family Context is not configured on this server.')
                from .family.memory_inputs import highlight, review_note, photo_description
                actions={'/family/setup':family.onboard,'/family/library':lambda p:family.library(p.get('subject_id'),p.get('cursor'),p.get('limit',100)),
                    '/family/memory/highlight':lambda p:highlight(family,p),
                    '/family/memory/review':lambda p:review_note(family,p),
                    '/family/memory':family.notebook.read,'/family/memory/save':family.notebook.save,
                    '/family/language':family.set_language, '/family/child-age':family.set_child_age,
                    '/family/recording-preferences':family.save_recording_preferences,
                    '/family/plans/list':family.plans.listing, '/family/plans/open':family.plans.open,
                    '/family/plans/preview':family.plans.preview, '/family/plans/preparation':family.plans.preparation,
                    '/family/plans/from-source':family.plans.from_source,
                    '/family/planning/open':family.planning_dialogue.open,
                    '/family/planning/status':family.planning_dialogue.status,
                    '/family/planning/discard':family.planning_dialogue.discard,
                    '/family/plans/save':lambda p:family.plans.save(p, recording=recording),
                    '/family/source':family.read_source,
                    '/family/person':lambda p:family.repo.add_person(family.family_id,p.get('kind'),p.get('name'),p.get('person_id')),
                    '/family/coaching-readiness':lambda p:family.coaching_readiness(),
                    '/family/coaching-status':lambda p:self.rehearsal.coaching_health(),
                    '/family/audio-readiness':lambda p:self.rehearsal.speech_readiness(family.language,
                        verify=p.get('verify') is True),
                    '/family/note':family.note,'/family/delete':family.erase,'/family/search':family.ask,
                    '/family/inquiry':lambda p:family.projects.overview(p.get('child_id')),
                    '/family/project/start':family.projects.start,'/family/project/step':family.projects.record,
                    '/family/project/conversation-ideas':family.projects.conversation_ideas,
                    '/family/project/from-conversation':family.projects.start_from_conversation,
                    '/family/project/invitation':family.projects.invitation,
                    '/family/project/dismiss-offer':family.projects.dismiss_offer,
                    '/family/project/artifact':family.projects.artifact,
                    '/family/project/note':family.projects.add_note,
                    '/family/project/remove-step':family.projects.remove_step,
                    '/family/resume':lambda p:self.rehearsal.restore(p.get('session_id'))}
                if self.path == '/family/memory/photo':
                    from .session_starters import temporarily_unlocked
                    with temporarily_unlocked(self.server.request_lock):
                        return 200,photo_description(family,payload)
                if self.path == '/family/recording-readiness':
                    from .session_starters import temporarily_unlocked
                    with temporarily_unlocked(self.server.request_lock):
                        return 200, family.recording_readiness(payload)
                if self.path=='/family/export':
                    import base64
                    data=dict(zip_base64=base64.b64encode(family.export()).decode(),filename='little-agora-context.zip')
                elif self.path in ('/family/planning/turn','/family/planning/finish','/family/planning/material'):
                    from .session_starters import temporarily_unlocked
                    method = getattr(family.planning_dialogue, self.path.rsplit('/',1)[-1])
                    data = method(payload, provider_window=partial(temporarily_unlocked, self.server.request_lock))
                elif self.path == '/family/plans/revise':
                    from .session_starters import temporarily_unlocked
                    data=family.plans.revise(payload, provider_window=partial(temporarily_unlocked, self.server.request_lock))
                elif self.path in ('/family/project/directions', '/family/project/choose-direction'):
                    from .session_starters import temporarily_unlocked
                    action = (family.projects.directions if self.path.endswith('/directions') else
                              family.projects.choose_direction)
                    with temporarily_unlocked(self.server.request_lock):
                        data = action(payload)
                elif self.path in actions: data=actions[self.path](payload)
                else: return 404, dict(error='Unknown Family Context endpoint.')
                if self.path == '/family/library' and recording and not recording_request and data.get('companion_pilot'):
                    data['companion_recording'] = True
                workbench = getattr(self.server, 'workbench', None)
                if workbench and self.path == '/family/library':
                    data['workbench'] = True
                    if getattr(family,'desktop_rehearsal',False):
                        data['desktop_rehearsal'] = True
                    if getattr(family,'adult_codex_rehearsal',False):
                        data['adult_codex_rehearsal'] = True
                if workbench and self.path == '/family/setup' and data.get('deleted'):
                    workbench.clear()
                self.rehearsal.refresh_context()
            elif self.path == "/start" and family:
                data=self.rehearsal.begin_context(payload)
            elif self.path == "/start":
                data = self.rehearsal.begin(payload.get("adult_script_consent"),
                                            payload.get("input_kind", "ADULT_AUDIO"), payload.get("topic", TOPIC),
                                            conundrum=payload.get('conundrum'), starter=payload.get('starter'))
            elif self.path == "/events":
                if family and family.family_voice and self.rehearsal.input_kind=='ADULT_AUDIO':
                    raise ValueError('Voice transcripts arrive through Soniox. Use transcript correction to edit them.')
                data = self.rehearsal.ingest(payload.get("session_id"), payload)
            elif self.path == "/diagnostics":
                data = self.rehearsal.diagnostics(payload.get("session_id"))
            elif self.path == '/session/view':
                data = self.rehearsal.view(payload.get('session_id'), payload.get('since_revision'),
                                           include_turns=payload.get('include_turns') is True,
                                           verify_display_id=payload.get('verify_display_id'),
                                           verify_display_ids=payload.get('verify_display_ids'),
                                           browser_hidden=payload.get('browser_hidden'),
                                           visibility_time_ms=payload.get('visibility_time_ms'),
                                           include_diagnostics=payload.get('include_diagnostics') is not False,
                                           include_history=payload.get('include_history') is not False,
                                           include_parent_chat=payload.get('include_parent_chat') is True)
            elif self.path == '/recording/export' and family:
                data = self.rehearsal.export_recording(payload.get('session_id'))
            elif self.path == '/session/review' and family:
                data = self.rehearsal.session_review(payload.get('session_id'))
            elif self.path == '/session/review/plan' and family:
                from .family.review_plan import open_follow_up
                data = open_follow_up(self.rehearsal, payload)
            elif self.path == '/guidance/rendered':
                data = self.rehearsal.acknowledge_render(payload.get('session_id'), payload.get('display_id'),
                    payload.get('client_kind', 'UNSPECIFIED'), payload.get('browser_paint'))
            elif self.path == "/stream/start":
                data = self.rehearsal.start_stream(payload.get("session_id"), payload.get("stream_id"),
                    payload.get("speaker"), compact_response=payload.get("compact_response") is True)
            elif self.path == "/stream/finish":
                data = self.rehearsal.finish_stream(payload.get("session_id"), payload.get("stream_id"),
                                                    pause=payload.get('pause') is True)
            elif self.path == "/stream/cancel":
                data = self.rehearsal.cancel_stream(payload.get("session_id"), payload.get("stream_id"))
            elif self.path == "/speakers/assign":
                data = self.rehearsal.assign_speaker(payload.get("session_id"), payload.get("speaker_id"), payload.get("role"))
            elif self.path == "/correct":
                data = self.rehearsal.correct(payload.get("session_id"), payload)
            elif self.path == "/control":
                data = self.rehearsal.control(payload.get("session_id"), payload.get("action"))
            else:
                return 404, dict(error="Unknown rehearsal endpoint.")
        return 200, data

    def _workbench_post(self):
        workbench = getattr(self.server, 'workbench', None)
        if not self._workbench_access(workbench):
            return self.reply(404, {'error': 'WORKBENCH_UNAVAILABLE'})
        origin = self._workbench_origin()
        account_mode = getattr(self.server, 'account_mode', False)
        if (self.headers.get('Host') != urlsplit(origin).netloc
                or self.headers.get('Origin', None if account_mode else origin) != origin):
            return self.reply(403, {'error': 'WORKBENCH_ACCESS_REQUIRED'})
        route = self.path.removeprefix('/workbench/')
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 156000 or self.headers.get_content_type() != 'application/json':
                return self.reply(400, {'error': 'INVALID_WORKBENCH_MESSAGE'})
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError
            cookie = None
            if route in ('open', 'gallery/open', 'evidence/open', 'onboarding/view', 'onboarding/save'):
                received = self.headers.get('X-Agora-Key', '')
                if account_mode:
                    if self.server.friend_invite.child_grant_digest(self.headers) is not None:
                        raise PermissionError
                elif not compare_digest(received.encode(), self.token.encode()):
                    raise PermissionError
                if route.startswith('onboarding/'):
                    from .family.workbench_onboarding import parent_request
                    data = parent_request(workbench, route, payload)
                elif route == 'evidence/open':
                    data = workbench.open_evidence(payload)
                else:
                    data = workbench.open(payload.get('child_id')) if route == 'open' else workbench.open_gallery()
                    if account_mode and route == 'open':
                        cookie = self.server.friend_invite.child_cookie(self.headers, data['grant'])
            else:
                data = workbench.request(self.headers.get('X-Agora-Workbench', ''), route, payload)
            return self.reply(200, data, cookie=cookie)
        except PermissionError:
            return self.reply(403, {'error': 'WORKBENCH_ACCESS_REQUIRED'})
        except ValueError as exc:
            from .family.repository import ContextError
            return self.reply(400, {'error': str(exc) if isinstance(exc, ContextError)
                                    else 'INVALID_WORKBENCH_MESSAGE'})


def poll_household(request_lock, rehearsal, companion_recording):
    if not request_lock.acquire(blocking=False):
        return
    try:
        rehearsals = tuple(dict.fromkeys((rehearsal, companion_recording.rehearsal))) if companion_recording else (rehearsal,)
        for app in rehearsals:
            app.expire_stream()
            app.poll_stream()
            app.poll_preparation()
            jobs = app.coaching_jobs
            if jobs:
                if getattr(app, 'context_service', None) and jobs.future and jobs.future.done():
                    app.refresh_context()
                jobs.pump(app.now())
    finally:
        request_lock.release()


class GuidedServer(ThreadingHTTPServer):
    # The browser requests the entry modules concurrently through the HTTPS relay.
    request_queue_size = 64
    # A closing browser may still be flushing or cancelling its last capture.
    # The server owns those requests until their session updates are complete.
    daemon_threads = False

    def __init__(self, *args, **kwargs):
        # Read and write HTTP independently. Mutations and timed jobs still
        # share one lock so no view can interleave with consent or corrections.
        self.request_lock = Lock()
        super().__init__(*args, **kwargs)

    def service_actions(self):
        poll_household(self.request_lock, self.rehearsal, self.companion_recording)

    def server_close(self):
        super().server_close()
        if getattr(self, 'workbench', None):
            self.workbench.close()
        apps = [getattr(self,'rehearsal',None)]
        recording = getattr(self,'companion_recording',None)
        if recording:
            apps.append(recording.rehearsal)
        for app in apps:
            if app is not None:
                app.release_suspended()
                app.session_preparer.close()


def create_server(bind, port, token, rehearsal=None, *, recording=None, friend_invite=None, workbench=None):
    address = ip_address(bind)
    allowed = ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    if not any(address in ip_network(network) for network in allowed):
        raise ValueError("Bind to a specific private IPv4 address or localhost.")
    if not token:
        raise ValueError("Set an experiment connection key.")
    if workbench and (bind != '127.0.0.1' or friend_invite):
        raise ValueError('Workbench requires the local family host.')
    app = rehearsal or Rehearsal()
    if friend_invite and (not address.is_loopback or recording is not None
                          or not getattr(getattr(app, 'context_service', None), 'family_voice', False)):
        raise ValueError('Friend invites require an isolated family voice backend on loopback.')
    companion_recording = None
    if recording is not None:
        primary_family = getattr(app, 'context_service', None)
        adult_family = getattr(recording, 'context_service', None)
        if (not address.is_loopback or not getattr(primary_family, 'companion', None)
                or not getattr(adult_family, 'recording_test', False)
                or adult_family.repo is primary_family.repo
                or adult_family.repo.engine.url.get_backend_name() != 'sqlite'
                or adult_family.repo.engine.url.database != ':memory:'
                or getattr(recording.transcribe, 'mode', None) != 'SONIOX_STT_LIVE_SERVICE'):
            raise ValueError('Companion recording requires a separate in-memory Soniox rehearsal on localhost.')
        from .companion_recording import CompanionRecording
        companion_recording = CompanionRecording(app, recording)
    elif getattr(getattr(app, 'context_service', None), 'family_voice', False):
        if not address.is_loopback or not app.context_service.companion:
            raise ValueError('Family voice requires the local family companion.')
        from .companion_recording import CompanionRecording
        companion_recording = CompanionRecording(app, app)
    handler = partial(Handler, rehearsal=app, token=token)
    server = GuidedServer((bind, port), handler)
    server.friend_invite = friend_invite
    server.rehearsal = app
    server.companion_recording = companion_recording
    server.workbench = workbench
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--coach-provider", choices=("disabled", "openai"), default="disabled")
    parser.add_argument("--allow-paid-api", action="store_true")
    args = parser.parse_args()
    token = os.environ.get("AGORA_EXPERIMENT_TOKEN")
    if not token:
        parser.error("Set AGORA_EXPERIMENT_TOKEN before launching the rehearsal server.")
    reasoner = DisabledReasoner()
    if args.coach_provider == "openai":
        from .ede.guided_reasoner import GuidedReasoner
        reasoner = GuidedReasoner(allow_paid_api=args.allow_paid_api, max_calls=None, fast_live=True)
    with create_server(args.bind, args.port, token, Rehearsal(reasoner=reasoner, prepare_sessions=args.allow_paid_api)) as server:
        print(f"Agora rehearsal API: http://{args.bind}:{server.server_port}", flush=True)
        try:
            server.serve_forever(poll_interval=.05)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
