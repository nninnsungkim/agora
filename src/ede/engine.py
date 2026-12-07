"""상태 snapshot → Reasoner → 현재 상태를 재검사하는 Governor."""
from __future__ import annotations
from copy import deepcopy
import os
from threading import RLock
from time import perf_counter
from .contracts import validate_reasoning, isolate_optional_metadata, empty_guidance, empty_live_guidance, empty_context_guidance, empty_feedback_guidance, empty_attentive_guidance, is_live_contract
from .governor import govern
from .reasoner import OfflineReasoner, ProviderError, blank_reasoning
from .presentation import DELIVERY_WINDOW_MS
from . import delivery_timing
from .usage_cost import measure_session
from . import guidance_stack
from . import inquiry_routes
from .state import participation_active
from .contracts import mentions_excluded


class Engine:
    def __init__(self, state, reasoner=None, *, max_candidate_age_ms=None, require_render_ack=None,
                 preparation_enabled=None, relevance_enabled=None, stack_enabled=False, session_clock=None):
        self.state = state
        self.session_clock = session_clock
        self.reasoner = reasoner or OfflineReasoner()
        self.deep_nudges = bool(getattr(self.reasoner,'deep_nudges',False))
        self.durable_guidance = bool(getattr(self.reasoner, 'durable_guidance', False))
        self.reference_delivery = self.durable_guidance and bool(getattr(self.reasoner, 'reference_delivery', False))
        self.replacement_enabled = self.reference_delivery and bool(getattr(self.reasoner, 'replacement_enabled', False))
        state.stack_enabled = bool(stack_enabled and self.reference_delivery and
            getattr(self.reasoner, 'supports_guidance_stack', False) and
            getattr(self.reasoner, 'delivery_interval_ms', 0) and state.conversation_mode == 'GUIDED')
        state.fast_live = state.stack_enabled and getattr(self.reasoner, 'fast_live', False)
        from .preparation import PreparationBuffer
        if preparation_enabled is None:
            preparation_enabled = os.environ.get('EDE_PREPARED_ANALYSIS', '0') == '1'
        if relevance_enabled is None:
            relevance_enabled = os.environ.get('EDE_RELEVANCE_CHECK', '1') == '1'
        self.relevance_enabled = bool((relevance_enabled or self.deep_nudges) and hasattr(self.reasoner, 'check_relevance') and
                                      getattr(self.reasoner, 'contract', '') == 'guidance.v1.5')
        self.preparation = PreparationBuffer(enabled=(preparation_enabled or self.relevance_enabled or self.reference_delivery) and
            getattr(self.reasoner, 'contract', '') == 'guidance.v1.5')
        self.lock = RLock()
        # A provider can outlive one session's cancelled thread. Serialize its
        # request-local metadata capture when the provider is reused.
        if not hasattr(self.reasoner, '_execution_lock'):
            self.reasoner._execution_lock = RLock()
        self.reasoner_lock = self.reasoner._execution_lock
        self.closed = False
        self._discard_before_version = -1
        self._discard_reason = None
        self.max_candidate_age_ms = (getattr(self.reasoner,'candidate_lifetime_ms',10000)
            if max_candidate_age_ms is None else max_candidate_age_ms)
        self.require_render_ack = (getattr(self.reasoner, 'contract', '').startswith('guidance.v1')
            if require_render_ack is None else require_render_ack)
        self.browser_hidden = False
        self.browser_visibility_time = -1
        self.research = None
        # The broker accepts one pending result at a time. Bind it to the
        # original request; a duplicate or busy request must never rebind it.
        self.pending_lookup_evidence = {}
        self.available_lookup_evidence = {}
        self.lookup_retry_at_ms = None
        self.lookup_waiting_for_capacity = False
        if is_live_contract(getattr(self.reasoner, 'contract', '')):
            from .research import ResearchBroker
            self.research = ResearchBroker(getattr(self.reasoner,'search_provider',None), language=state.language)
            self.state.knowledge_context = self.research.context()

    def empty_output(self, snapshot):
        if getattr(self.reasoner,'contract','') == 'guidance.v1.5':
            return empty_attentive_guidance(snapshot)
        if getattr(self.reasoner,'contract','') == 'guidance.v1.4':
            return empty_feedback_guidance(snapshot)
        if getattr(self.reasoner,'contract','') == 'guidance.v1.3':
            return empty_context_guidance(snapshot)
        if getattr(self.reasoner,'contract','') == 'guidance.v1.2':
            return empty_live_guidance(snapshot)
        return empty_guidance(snapshot) if getattr(self.reasoner,'contract','').startswith('guidance.v1') else blank_reasoning(snapshot)

    @property
    def discussion_boundary(self):
        return self.state.discussion_boundary

    @discussion_boundary.setter
    def discussion_boundary(self, boundary):
        self.state.discussion_boundary = boundary

    def push(self, event):
        with self.lock:
            previous = self.state.turns.get(event['turn_id'])
            version = self.state.append(event)
            if (event.get('event_type') in ('TRANSCRIPT_CORRECTED', 'SPEAKER_REASSIGNED', 'TRANSCRIPT_RETRACTED')
                    or previous and previous['transcript_status'] in ('FINAL', 'CORRECTED')):
                self.preparation.clear('EVIDENCE_CHANGED')
                if event['turn_id'] in self.available_lookup_evidence:
                    self.available_lookup_evidence.clear()
                    self.state.knowledge_context = dict(mode='ON_DEMAND_SEARCH',
                        status='RESULT_EVIDENCE_CHANGED', review_status='UNVERIFIED', notes=[])
                    self.state.research_status = dict(status='RESULT_EVIDENCE_CHANGED')
            if (getattr(self.reasoner, 'delivery_interval_ms', 0) and
                    event.get('event_type', 'TRANSCRIPT_FINAL') in ('TRANSCRIPT_FINAL', 'SPEAKER_REASSIGNED')):
                self._mark_discussion_change(event, version)
            if (self.state.stack_enabled and not self.discussion_boundary
                    and event.get('event_type', 'TRANSCRIPT_FINAL') != 'TRANSCRIPT_PARTIAL'):
                self._retire_covered_preparation(self.state.turns[event['turn_id']], event)
            self.lookup_retry_at_ms = None
            self.lookup_waiting_for_capacity = False
            return version

    def _mark_discussion_change(self, event, version):
        from .discussion_scope import explicit_change
        turn = self.state.turns[event['turn_id']]
        kind = explicit_change(turn, soniox_trial=self.state.controls.get('soniox_native_confidence_trial', False),
                               subject_switch_only=self.state.stack_enabled)
        if not kind or not (any(card.get('opening_material') for card in guidance_stack.live_items(self.state)) or
                any(t['end_ms'] <= turn['start_ms'] and t['turn_id'] != turn['turn_id'] and
                    t['transcript_status'] in ('FINAL', 'CORRECTED') for t in self.state.turns.values())):
            return
        now_ms = event.get('received_at_ms', turn['end_ms'])
        self._set_discussion_boundary(turn, version, kind, now_ms, now_ms)

    def _retire_covered_preparation(self, turn, event):
        cards = [card for card in guidance_stack.live_items(self.state) if card.get('opening_material')]
        if not cards:
            return
        from .prepared_cards import resource_covered
        options = {option['id']: option for option in (self.state.session_brief or {}).get('prepared_investigations', ())}
        trial = self.state.controls.get('soniox_native_confidence_trial', False)
        covered = [card['display_id'] for card in cards
                   if (option := options.get(card['prepared_investigation_id'])) and
                   resource_covered(option, turn, soniox_trial=trial)]
        if covered:
            child_answer = turn['speaker'] == 'CHILD' and not any(mark in turn['text'] for mark in ('?', '？'))
            reason = 'ANSWERED' if child_answer else 'ALREADY_BROUGHT_UP'
            guidance_stack.remove_items(self.state, covered, reason,
                event.get('received_at_ms', turn['end_ms']), evidence=[turn['turn_id']])

    def confirm_discussion_change(self, turn_id, now_ms):
        """Latch a checked implicit shift at the version where its words arrived."""
        turn = self.state.turns[turn_id]
        event = next(event for event in reversed(self.state.events) if event.get('turn_id') == turn_id)
        self._set_discussion_boundary(turn, event['state_version'], 'IMPLICIT_QUESTION_CHANGE',
                                      event.get('received_at_ms', turn['end_ms']), now_ms)

    def _set_discussion_boundary(self, turn, version, kind, received_at_ms, now_ms):
        previous = self.discussion_boundary
        if previous and turn['start_ms'] <= previous['start_ms']:
            return
        self.discussion_boundary = dict(turn_id=turn['turn_id'], start_ms=turn['start_ms'],
            received_at_ms=received_at_ms, confirmed_at_ms=now_ms, state_version=version, kind=kind)
        self.preparation.clear('DISCUSSION_CHANGED')
        self._clear_research('DISCUSSION_CHANGED')
        self.state.interaction_context = None
        if self.state.stack_enabled:
            if (self.state.session_brief or {}).get('inquiry_routes'):
                # A confirmed pivot can arrive after the final was checkpointed and
                # before any card exists. Persist the change to the prepared workspace.
                self.state.presentation_revision += 1
            guidance_stack.clear_before(self.state, version, now_ms)
            return
        active = self.state.active_card or {}
        if not active.get('scheduled_talking_point'):
            return
        if active.get('reference_delivery', {}).get('based_on_state_version', active['state_version']) < version:
            for record in reversed(self.state.display_history):
                if record['display_id'] == active['display_id']:
                    record.update(retired_at_ms=now_ms, retirement_reason='DISCUSSION_CHANGED')
                    if record.get('delivery_status') == 'ISSUED':
                        record['delivery_status'] = 'INVALIDATED'
                    break
            self.state.clear_card('DISCUSSION_CHANGED', now_ms)

    def discussion_changed(self, candidate):
        boundary = self.discussion_boundary
        return bool(boundary and candidate.get('delivery_policy') and
                    candidate['snapshot_version'] < boundary['state_version'])

    def set_family_context(self,pack):
        with self.lock:
            if not self.state.controls.get('context_consent_active'):
                return False
            if self.state.family_context_version==pack['version']:
                return False
            self.preparation.clear('FAMILY_CONTEXT_CHANGED')
            self.state.clear_card('FAMILY_CONTEXT_CHANGED')
            self.state.interaction_context=None
            self.state.invalidate_learning('FAMILY_CONTEXT_CHANGED',context_only=True)
            self.state.family_context=deepcopy(pack['records'])
            self.state.child_brief=deepcopy(pack.get('child_brief',{}))
            self.state.topic_links=deepcopy(pack.get('topic_links',{}))
            self.state.topic_restrictions=deepcopy(pack.get('topic_restrictions',[]))
            self.state.family_context_version=pack['version']
            self.state.context_source_manifest=deepcopy(pack['source_manifest'])
            self.state.historical_evidence=deepcopy(pack['evidence'])
            self.state.project_context=deepcopy(pack.get('project_context'))
            self.state.version+=1
            for record in self.state.display_history:
                record['invalidated']=True
            return True

    def controls(self, **updates):
        with self.lock:
            before = deepcopy(self.state.controls)
            version = self.state.set_controls(**updates)
            if any(before[key] and not self.state.controls[key] for key in ('consent_active', 'context_consent_active')):
                self.discard_older_results('CONSENT_WITHDRAWN_DURING_REQUEST')
            if any(before[k] != self.state.controls[k] for k in updates if k in (
                    'consent_active', 'context_consent_active', 'paused', 'safety_event',
                    'child_wants_stop', 'soniox_native_confidence_trial')):
                self.preparation.clear('PARTICIPATION_OR_CONTEXT_CONTROL_CHANGED')
            if any(before[k] != self.state.controls[k] and self.state.controls[k]
                   for k in ('paused', 'safety_event', 'child_wants_stop')):
                self._clear_research('PARTICIPATION_SUSPENDED')
            return version

    def forget_family_sources(self, ids, *, turn_id=None, lost_start=False, now_ms=None):
        """Erase affected memory and cards, keeping the delivery ledger and unrelated points."""
        with self.lock:
            state=self.state
            affected=lambda refs:any(r['source_id'] in ids for r in refs)
            keys={e['context_source_id'] for e in state.context_source_manifest if affected(e['source_refs'])}
            restrictions=[e for e in state.topic_restrictions if not affected(e['source_refs'])]
            if not (keys or turn_id or lost_start or len(restrictions)!=len(state.topic_restrictions)):
                return False
            state.topic_restrictions=restrictions
            changed_project=any(r.get('project_step') and r['record_id'] in keys for r in state.family_context)
            state.family_context=[r for r in state.family_context if r['record_id'] not in keys]
            state.context_source_manifest=[e for e in state.context_source_manifest if e['context_source_id'] not in keys]
            remaining={r['source_id'] for e in state.context_source_manifest for r in e['source_refs']}
            state.historical_evidence=[r for r in state.historical_evidence if r['id'] in remaining]
            for packet in (state.child_brief,state.topic_links):
                for key,rows in packet.items():
                    if isinstance(rows,list):
                        packet[key]=[r for r in rows if r['source_id'] not in keys]
            if lost_start:
                state.session_brief=None
                state.topic='Conversation'
                state.route_progress.clear()
            if state.project_context and (lost_start or changed_project):
                state.project_context=None
            retired=set()
            for row in state.display_history:
                if (lost_start or affected(row.get('context_sources',())) or
                    turn_id is not None and turn_id in (row.get('guidance') or {}).get('evidence_turn_ids',())):
                    retired.add(row['display_id'])
                    row['invalidated']=True
                    for key in ('guidance','proposals','card_context','knowledge_sources','context_sources'):
                        row.pop(key,None)
            if state.stack_enabled:
                guidance_stack.remove_items(state,retired,'CONTEXT_SOURCE_CHANGED',now_ms)
            elif (state.active_card or {}).get('display_id') in retired:
                state.clear_card('CONTEXT_SOURCE_CHANGED',now_ms)
            state.decisions.clear()
            state.observations.clear()
            state.interaction_context=None
            state.learning_history=[r for r in state.learning_history if not (r.get('display_id') in retired
                or r.get('_context_dependent') or turn_id and turn_id in r.get('_seen_turn_ids',()))]
            state.learning_revision+=1
            state.version+=1
            state.family_context_version=f'{state.family_context_version}:r{state.version}'
            self.preparation.clear('CONTEXT_SOURCE_CHANGED')
            self.discard_older_results('CONTEXT_SOURCE_CHANGED')
            return True

    def _clear_research(self, reason):
        if self.research and (self.research.auto_calls or self.research.manual_calls):
            self.research.cancel()
            self.pending_lookup_evidence.clear()
            self.available_lookup_evidence.clear()
            self.lookup_retry_at_ms = None
            self.lookup_waiting_for_capacity = False
            self.state.knowledge_context = self.research.context()
            self.state.research_status = dict(status='CANCELLED', reason=reason)

    def discard_older_results(self, reason):
        """A late provider result must not reintroduce wording that was erased."""
        with self.lock:
            self._discard_before_version = self.state.version
            self._discard_reason = reason
            self._clear_research(reason)

    def prepare(self, now_ms, *, manual_request=False):
        with self.lock:
            snapshot = self.state.snapshot(now_ms)
            if self.discussion_boundary:
                snapshot['discussion_boundary'] = deepcopy(self.discussion_boundary)
        return self.prepare_snapshot(snapshot, manual_request=manual_request)

    def prepare_snapshot(self, snapshot, *, manual_request=False, request_reasoner=None):
        """Reason over a captured version without holding the live state lock."""
        reasoner = self.reasoner if request_reasoner is None else request_reasoner
        execution_lock = self.reasoner_lock if request_reasoner is None else request_reasoner._execution_lock
        now_ms = snapshot["now_ms"]
        if manual_request or not snapshot.get('delivery_policy'):
            snapshot.pop('guidance_stack', None)
        snapshot["controls"]["manual_request"] = manual_request
        started = perf_counter()
        work_timing = (delivery_timing.work(snapshot, self.session_clock())
                       if self.session_clock else None)
        error = None
        validation_error = None
        metadata_issues, original_reasoning = [], None
        assignments, withheld, ignored_retirement = [], False, 0
        opening_question = None
        guidance_change = None
        stack_updates = []
        card_context = None
        card_kind = None
        fast_draft = None
        card_practice = None
        alternative_directions = []
        inquiry_update = None
        inquiry_issue = None
        investigation_id, investigation_issue = None, None
        preparation_fence, preparation_used_ids = None, []
        relevance_record, relevance_check = None, None
        reference_basis = None
        reasoner_dispatched = False
        reasoning = self.empty_output(snapshot)
        controls = snapshot["controls"]
        latest = snapshot["latest_turn"]
        with self.lock:
            delivery_origin = delivery_timing.origin(self.state.events, snapshot)
        eligible = controls["consent_active"] and not controls["paused"] and not controls["safety_event"]
        eligible = eligible and controls["asr_reliability"] == "ADEQUATE"
        eligible = eligible and (not latest or latest["transcript_status"] in ("FINAL", "CORRECTED"))
        # Collect a second completed turn before initial attribution instead
        # of spending a full request on the opening fragment. Do not wait
        # indefinitely for two native voice IDs: a parent may keep speaking.
        # Explicit/known roles and manual requests keep their existing paths.
        if eligible and controls.get('soniox_native_confidence_trial') and not manual_request:
            from .transcript_evidence import transcript_evidence
            evidence=[t for t in snapshot['session_evidence'] if transcript_evidence(t,soniox_trial=True)['eligible']]
            if (snapshot.get('conversation_mode')!='PARENT_REFLECTION' and
                    not any(t['speaker'] in ('PARENT','CHILD') for t in evidence) and
                    len(evidence)<2):
                eligible=False
        if eligible and not self.closed:
            try:
                with execution_lock:
                    with self.lock:
                        current_controls = self.state.controls
                        if (self.closed or not current_controls['consent_active'] or current_controls['paused'] or
                                current_controls['safety_event']):
                            raise ProviderError('SESSION_NOT_ACTIVE_BEFORE_DISPATCH')
                        if (snapshot['session_id'] != self.state.session_id or
                                (snapshot['state_version'] != self.state.version
                                 and not self._only_draft_partials_changed(snapshot))):
                            raise ProviderError('SNAPSHOT_CHANGED_BEFORE_DISPATCH')
                        if (getattr(reasoner,'contract','') in ('guidance.v1.4','guidance.v1.5') and
                                snapshot.get('learning_revision',0) != self.state.learning_revision):
                            raise ProviderError('LEARNING_STATE_CHANGED_BEFORE_DISPATCH')
                        if self.preparation.enabled:
                            snapshot = deepcopy(snapshot)
                            snapshot['prepared_opportunities'] = self.preparation.context(snapshot)
                            preparation_used_ids = [r['preparation_id'] for r in snapshot['prepared_opportunities']]
                            preparation_fence = self.preparation.fence(snapshot)
                            if self.reference_delivery and not manual_request:
                                reference_basis = deepcopy(snapshot)
                            if (self.relevance_enabled and not manual_request
                                    and not snapshot.get('delivery_policy',{}).get('fresh_contribution_required')):
                                relevance_record = self.preparation.for_check(snapshot)
                    if relevance_record:
                        reasoner_dispatched = True
                        delivery_origin = deepcopy(relevance_record.get('_delivery_origin'))
                        with measure_session(snapshot['session_id']):
                            relevance_check = reasoner.check_relevance(deepcopy(snapshot), deepcopy(relevance_record))
                        if self.deep_nudges:
                            from . import nudge
                            contract = getattr(reasoner, 'nudge_review_contract', nudge)
                            contract.validate_review(relevance_check,snapshot,relevance_record)
                            reasoning=contract.decision(relevance_check,snapshot)
                        else:
                            from .relevance import decision, validate_check
                            validate_check(relevance_check, snapshot)
                            reasoning = decision(relevance_check, snapshot, relevance_record)
                    else:
                        reasoner_dispatched = True
                        reasoner_input = deepcopy(snapshot)
                        if work_timing is not None:
                            work_timing['generation_started_at_ms'] = self.session_clock()
                        try:
                            with measure_session(snapshot['session_id']):
                                reasoning = reasoner.reason(reasoner_input)
                        finally:
                            if work_timing is not None:
                                work_timing['generation_completed_at_ms'] = self.session_clock()
                            fast_draft = deepcopy(getattr(reasoner, 'fast_draft', None))
                        guidance_change = deepcopy(getattr(reasoner, 'guidance_change', None))
                        card_kind = getattr(reasoner, 'card_kind', None)
                        card_practice = getattr(reasoner, 'card_practice', None)
                        if 'guidance_stack' in snapshot:
                            stack_updates = deepcopy(getattr(reasoner, 'stack_updates', []))
                            card_context = deepcopy(getattr(reasoner, 'card_context', None))
                            alternative_directions = deepcopy(getattr(reasoner, 'alternative_directions', []))
                            inquiry_update = deepcopy(getattr(reasoner, 'inquiry_update', None))
                            inquiry_issue = getattr(reasoner, 'inquiry_update_issue', None)
                        investigation_id = getattr(reasoner, 'prepared_investigation_id', None)
                        investigation_issue = getattr(reasoner, 'prepared_investigation_issue', None)
                    if self.reference_delivery and not relevance_record:
                        from .context import supplied_evidence_snapshot
                        validation_snapshot = supplied_evidence_snapshot(snapshot,
                            getattr(reasoner, 'supplied_turn_ids', None) if reasoner_dispatched else None)
                        original = deepcopy(reasoning)
                        reasoning, metadata_issues = isolate_optional_metadata(reasoning, validation_snapshot)
                        if metadata_issues:
                            original_reasoning = original
                    else:
                        validate_reasoning(reasoning, snapshot)
                    if inquiry_issue:
                        metadata_issues.append(dict(field='interaction_context', reason=inquiry_issue,
                                                    action='PARTIALLY_RETAINED' if inquiry_update else 'DISCARDED_NOT_COMMITTED'))
                    if not relevance_record:
                        assignments = deepcopy(getattr(reasoner, 'speaker_assignments', []))
                        opening_question = deepcopy(getattr(reasoner, 'opening_question', None))
                        withheld = getattr(reasoner, 'guidance_withheld_for_attribution', False)
                        ignored_retirement = getattr(reasoner,'ignored_inactive_retirement_count',0)
            except ProviderError as exc:
                error = str(exc)
                reasoning = self.empty_output(snapshot)
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                error = "INVALID_RELEVANCE_CHECK" if relevance_record else "INVALID_REASONER_OUTPUT"
                validation_error = str(exc)
                reasoning = self.empty_output(snapshot)
        return dict(session_id=snapshot['session_id'], snapshot_version=snapshot["state_version"], reasoning=reasoning,
                    learning_revision=snapshot.get('learning_revision',0),
                    guidance_withheld_for_attribution=bool(eligible and not error and withheld),
                    ignored_inactive_retirement_count=ignored_retirement if not error else 0,
                    speaker_assignments=assignments if eligible and not error else [],
                    opening_question=opening_question if eligible and not error else None,
                    manual_request=manual_request, error=error,
                    validation_error=validation_error, metadata_issues=metadata_issues,
                    original_reasoning=original_reasoning,
                    prepared_at_ms=now_ms,
                    delivery_origin=delivery_origin,
                    work_timing=work_timing,
                    fast_draft=fast_draft,
                    preparation_fence=preparation_fence, preparation_used_ids=preparation_used_ids,
                    child_reply_draft=snapshot.get('child_reply_draft'),
                    active_display_id=(snapshot.get('active_guidance') or {}).get('display_id'),
                    guidance_change=guidance_change if not error else None,
                    stack_updates=stack_updates if not error else [],
                    card_context=card_context if not error else None,
                    card_kind=card_kind if not error else None,
                    card_practice=card_practice if not error else None,
                    alternative_directions=alternative_directions if not error else [],
                    inquiry_update=inquiry_update if not error else None,
                    prepared_investigation_id=investigation_id,
                    prepared_investigation_issue=investigation_issue,
                    delivery_policy=deepcopy(snapshot.get('delivery_policy')),
                    reference_basis=reference_basis,
                    reasoner_dispatched=reasoner_dispatched,
                    relevance_record=relevance_record, relevance_check=relevance_check,
                    reasoner_elapsed_ms=round((perf_counter() - started) * 1000, 3))

    def _only_draft_partials_changed(self, snapshot):
        draft = snapshot.get('child_reply_draft')
        if not draft or snapshot['state_version'] >= self.state.version:
            return False
        target = self.state.turns.get(draft['turn_id'])
        if not target or target.get('speaker_id') != draft['speaker_id'] or target['speaker'] != 'CHILD':
            return False
        # Partial revisions cannot change the set of confirmed evidence sent to the provider.
        for event in reversed(self.state.events):
            if event.get('state_version', 0) <= snapshot['state_version']:
                break
            if event.get('event_type') != 'TRANSCRIPT_PARTIAL' or event.get('turn_id') != draft['turn_id']:
                return False
        return True

    def offer_opening_material(self, options, now_ms):
        """Offer vetted, plan-sourced questions as one automatic set."""
        from .prepared_cards import ready_resources
        from .state import normalize

        with self.lock:
            state = self.state
            if (self.closed or not state.stack_enabled or self.discussion_boundary
                    or not participation_active(state.controls) or not state.controls['context_consent_active']
                    or not getattr(self.reasoner, 'delivery_enabled', True)
                    or (state.active_card or {}).get('delivery_status') == 'ISSUED'
                    or any(card.get('opening_material') for card in state.display_history)):
                return []
            snap = state.snapshot(now_ms)
            brief = snap['session_brief'] or {}
            if brief.get('language', 'en') != state.language:
                return []
            trial = snap['controls'].get('soniox_native_confidence_trial', False)
            opening = {normalize(brief[key]) for key in ('question', 'first_move', 'kid_opening', 'opening')
                       if brief.get(key)}
            opening.update(normalize(route['current']) for route in snap.get('inquiry_routes', ()) if route['current'])
            approved = []
            for option in ready_resources(options, snap['session_evidence'], snap['display_history'], soniox_trial=trial):
                message = option['compare'].strip()
                key = normalize(message)
                if key in opening or mentions_excluded(option, snap):
                    continue
                reasoning = self.empty_output(snap)
                reasoning['guidance'] = dict(message=message, confidence='MEDIUM', evidence_turn_ids=[])
                prediction = govern(snap, reasoning, candidate_version=snap['state_version'])
                if prediction['displayed']:
                    approved.append((prediction, option, reasoning))
                    opening.add(key)
                if len(approved) == 3:
                    break
            if not approved:
                return []
            set_id = f'{state.session_id}_d{len(state.display_history) + 1}'
            for prediction, option, reasoning in approved:
                context = dict(title=option.get('title'), direction=option.get('approach'),
                    useful_while=option.get('when_to_use'), retire_when=option.get('skip_when'))
                candidate = dict(reasoning=reasoning, guidance_source='PREPARED_SESSION', opening_material=True,
                    card_context=context, card_kind='COUNTEREXAMPLE' if option['resource']['kind'] == 'COMPARE' else 'ELICIT')
                self._issue(prediction, candidate, snap, snap, [], investigation_id=option['id'], set_id=set_id)
            return [prediction['display_id'] for prediction, _, _ in approved]

    def prepared_session_candidate(self, snapshot, option):
        """Represent an authored next move with current evidence and the live contract."""
        now_ms = snapshot['now_ms']
        evidence = option.get('evidence_turn_ids') or [snapshot['latest_turn']['turn_id']]
        output = self.empty_output(snapshot)
        output['guidance'] = dict(message=option['move'], evidence_turn_ids=evidence, confidence='MEDIUM')
        output['learning_update'] = dict(plan=dict(opportunity=option['distinction'],
            intended_child_action=option['move'], evidence_turn_ids=evidence), review=None)
        active = snapshot.get('active_guidance')
        change = None
        if active and not self.state.stack_enabled:
            output['retire_display_id'] = active['display_id']
            change = dict(relation='EXTENDS', evidence_turn_ids=evidence, contribution=option['move'],
                          advantage=option['distinction'])
        return dict(session_id=snapshot['session_id'], snapshot_version=snapshot['state_version'],
                    learning_revision=snapshot['learning_revision'], reasoning=output, manual_request=False,
                    error=None, prepared_at_ms=now_ms, reasoner_elapsed_ms=None, reasoner_dispatched=False,
                    guidance_change=change, prepared_investigation_id=option['id'], card_kind=option.get('kind'),
                    card_context=dict(title=option['title'], direction=option['approach'],
                        why=option['distinction'], useful_while=option['when_to_use'],
                        retire_when=option['skip_when']) if option.get('title') else None,
                    guidance_source='PREPARED_SESSION', delivery_policy=snapshot['delivery_policy'],
                    delivery_origin=delivery_timing.origin(self.state.events, snapshot))

    def commit(self, candidate, now_ms):
        with self.lock:
            if self.state.stack_enabled:
                guidance_stack.expire_unrendered(self.state, now_ms, returning_browser=self.browser_visibility_time >= 0)
                guidance_stack.retire_unpainted_alternatives(self.state, now_ms, self.discussion_boundary)
            snap = self.state.snapshot(now_ms)
            if self.state.stack_enabled and candidate['snapshot_version'] < self._discard_before_version:
                candidate = dict(session_id=candidate.get('session_id'), snapshot_version=candidate['snapshot_version'],
                    manual_request=candidate['manual_request'], prepared_at_ms=candidate['prepared_at_ms'],
                    reasoner_elapsed_ms=candidate.get('reasoner_elapsed_ms'), reasoning=self.empty_output(snap),
                    error=self._discard_reason)
            age = now_ms - candidate["prepared_at_ms"]
            error = candidate["error"]
            draft = candidate.get('fast_draft') or {}
            required = {tid for tid in (candidate.get('gap_followup_id'), draft.get('latest_child_turn_id')
                        if draft.get('scope_anchor_turn_id') else None) if tid}
            if (not error and required and not required <= {t['turn_id'] for t in
                    candidate.get('scope_checked_through') or []}):
                # A split utterance or an older citation must not bypass its pending
                # semantic check through a direct commit or an absent scope worker.
                error = 'DISCUSSION_SCOPE_UNCONFIRMED'
            delivery_error = None
            if self.state.stack_enabled and error == 'DISCUSSION_SCOPE_UNCONFIRMED':
                # The unresolved check is on the proposed delivery. Independently
                # verify edits to points that are already on screen below.
                delivery_error, error = error, None
            validation_error = candidate.get('validation_error')
            if mentions_excluded(candidate.get('card_context'),snap):
                error='FAMILY_EXCLUDED_TOPIC'
            if self.closed or candidate.get('session_id', self.state.session_id) != self.state.session_id:
                error = 'SESSION_CLOSED_OR_MISMATCH'
            if not error and self.discussion_changed(candidate):
                error = 'DISCUSSION_CHANGED_BEFORE_DELIVERY'
            if not error and not 0 <= age <= self.max_candidate_age_ms:
                error = "CANDIDATE_EXPIRED"
            live = is_live_contract(candidate['reasoning'].get('schema_version'))
            if (candidate['reasoning'].get('schema_version') in ('guidance.v1.4','guidance.v1.5') and not error and
                    candidate.get('learning_revision',0) != self.state.learning_revision):
                error = 'LEARNING_STATE_CHANGED'
            relevance_record = candidate.get('relevance_record')
            if relevance_record:
                self.preparation.context(snap)
                if (not self.preparation.valid(relevance_record['_fence'], snap) or not any(
                        r['preparation_id'] == relevance_record['preparation_id'] for r in self.preparation.records)):
                    error = 'INSIGHT_EVIDENCE_CHANGED'
            current = candidate['snapshot_version'] == self.state.version and not error and not self.closed
            basis = candidate.get('reference_basis')
            reference = False
            stack_ids_before = [item['display_id'] for item in (basis or {}).get('guidance_stack', ())]
            stack_ids_now = [item['display_id'] for item in snap.get('guidance_stack', ())]
            retired_during_generation = set()
            if candidate.get('card_kind') and self.state.fast_live:
                retired_during_generation = {row['display_id'] for row in self.state.display_history
                    if row.get('retirement_reason') in ('ANSWERED', 'PREMISE_CHANGED', 'LIVE_CARD_AGED')}
            stack_compatible = (stack_ids_before == stack_ids_now or
                [did for did in stack_ids_before if did not in retired_during_generation] == stack_ids_now)
            # In a Guided stack, preparing a source has no parent-facing
            # side effects. It can use the same intact, append-only evidence
            # fence as a passive card. Its result still needs a new judgment.
            request = candidate['reasoning'].get('knowledge_request')
            background_lookup = bool(request and self.state.stack_enabled and basis
                and (not candidate['reasoning'].get('guidance') or self.state.workspace_lookup_enabled
                     and not candidate['reasoning']['safeguards']['requires_verified_knowledge'])
                and not candidate['reasoning'].get('retire_display_id')
                and not candidate.get('stack_updates')
                and basis.get('private_terms') == snap.get('private_terms'))
            if (self.reference_delivery and basis is not None and not error and not self.closed
                    and candidate.get('reasoner_dispatched') and not candidate['manual_request']
                    and not candidate.get('speaker_assignments')
                    and (not request or background_lookup)):
                from .preparation import intact_reference
                fence = candidate.get('preparation_fence')
                reference = bool(fence and self.preparation.valid(fence, snap)
                    and basis['state_version'] == candidate['snapshot_version']
                    and intact_reference(basis, snap)
                    and (candidate.get('active_display_id') == (snap.get('active_guidance') or {}).get('display_id')
                         or stack_compatible and candidate.get('active_display_id') in retired_during_generation))
                if not reference:
                    error = 'REFERENCE_DEPENDENCY_CHANGED'
                    current = False
            if self.state.stack_enabled and basis and 'guidance_stack' in basis and not stack_compatible:
                error = error or 'GUIDANCE_STACK_CHANGED'
                current = reference = False
            applicable = (current or reference) and not error
            judgment_basis = basis if reference else snap
            if live and applicable:
                try:
                    validate_reasoning(candidate['reasoning'], judgment_basis)
                except (ValueError,KeyError,TypeError) as exc:
                    error = 'INVALID_REASONER_OUTPUT'
                    validation_error = str(exc)
                    applicable = reference = False
            from .attention import admission_reason
            held = admission_reason(candidate['reasoning'],judgment_basis,
                manual=candidate['manual_request'],reference=reference) if applicable else None
            active = self.state.active_card
            stack_mode = self.state.stack_enabled
            compare_replacement = bool(not stack_mode and self.replacement_enabled and applicable and active
                and not candidate['manual_request']
                and not candidate['reasoning']['safeguards']['participation_boundary_turn_ids'])
            replacement = None
            if compare_replacement:
                from .presentation import guidance_change_decision
                replacement = guidance_change_decision(candidate.get('guidance_change'),
                    candidate['reasoning'], judgment_basis)
            preserve_active = bool(not stack_mode and self.durable_guidance and applicable and active and
                not candidate['manual_request'] and candidate['reasoning'].get('guidance') and
                not candidate['reasoning']['safeguards']['participation_boundary_turn_ids'] and
                (candidate['reasoning'].get('retire_display_id') != active['display_id'] or
                 compare_replacement and not replacement['replace']))
            if (compare_replacement and candidate['reasoning'].get('retire_display_id') and
                    not replacement['replace'] and not replacement['retire']):
                preserve_active = True
            if preserve_active:
                # Existing contract already supports explicit retirement. A new
                # generation alone is not permission to displace useful advice.
                held = replacement['reason'] if replacement else 'ACTIVE_GUIDANCE_RETAINED'
            updates = []
            if stack_mode and applicable and candidate.get('stack_updates'):
                updates = guidance_stack.validate_updates(self.state, judgment_basis, candidate['stack_updates'])
                if reference and len(judgment_basis['session_evidence']) != len(snap['session_evidence']):
                    # Let unrelated preferences stand alongside a completed answer.
                    # An unreviewed correction or new claim can still retract it.
                    from .discussion_scope import preference_followup
                    known_ids = {turn['turn_id'] for turn in judgment_basis['session_evidence']}
                    newer = [turn for turn in snap['session_evidence'] if turn['turn_id'] not in known_ids]
                    checked_ids = {turn['turn_id'] for turn in candidate.get('scope_checked_through') or []}
                    updates = [edit for edit in updates if
                        (edit['action'] in ('ADDRESSED', 'CHILD_RESPONDED') and
                         all(turn['speaker'] == 'PARENT' or
                             turn['speaker'] == 'CHILD' and preference_followup(turn) for turn in newer)) or
                        (edit['action'] == 'PARENT_ASKED' and all(turn['speaker'] == 'CHILD' for turn in newer)) or
                        (edit['action'] == 'REFINE' and all(turn['turn_id'] in checked_ids for turn in newer))]
                if (any(u.get('action') == 'REFINE' for u in candidate['stack_updates'] if isinstance(u, dict))
                        and not any(u['action'] == 'REFINE' for u in updates)):
                    held = 'STACK_REFINEMENT_NOT_SUPPORTED'
            if (stack_mode and active and active.get('delivery_status') == 'ISSUED'
                    and not candidate['reasoning']['safeguards']['participation_boundary_turn_ids']):
                held = 'AWAITING_RENDER_CONFIRMATION'
            investigation_id = candidate.get('prepared_investigation_id')
            investigation_issue = candidate.get('prepared_investigation_issue')
            message = (candidate['reasoning'].get('guidance') or {}).get('message')
            if message and snap.get('inquiry_routes') and not candidate['manual_request']:
                from .state import normalize
                if normalize(message) in inquiry_routes.prepared_wording(snap['inquiry_routes']):
                    investigation_issue = 'PREPARED_WORDING_ALREADY_VISIBLE'
            if investigation_id:
                if inquiry_routes.linked_route(self.state.session_brief, investigation_id):
                    available_steps = {r['step_id'] for r in inquiry_routes.visible_routes(self.state) if r['current']}
                    if (investigation_id not in available_steps or any(edit.get('display_id') == investigation_id
                            for edit in candidate.get('stack_updates') or [])):
                        investigation_issue = 'PREPARED_STEP_NO_LONGER_CURRENT'
                offered = [row for row in snap['display_history'] if
                    row.get('prepared_investigation_id') == investigation_id and
                    row.get('rendered_at_ms') is not None and not row.get('invalidated')]
                refining_ids = {edit['display_id'] for edit in updates if edit['action'] == 'REFINE'}
                if offered and not any(row['display_id'] in refining_ids for row in offered):
                    investigation_issue = 'PREPARED_INVESTIGATION_ALREADY_OFFERED'
            if investigation_issue and applicable:
                held = investigation_issue
            needs_review=(self.deep_nudges and not candidate['manual_request'] and not relevance_record
                and candidate['reasoning'].get('guidance') is not None
                and not candidate['reasoning']['safeguards']['participation_boundary_turn_ids'])
            if applicable and needs_review:
                held='NUDGE_REVIEW_REQUIRED'
            admitted = {**candidate['reasoning'],'guidance':None} if held else candidate['reasoning']
            error = error or delivery_error
            prediction = govern(snap, admitted, candidate_version=candidate["snapshot_version"],
                manual_request=candidate["manual_request"], error=error,
                reference_basis=basis if reference else None)
            if (error in ('DISCUSSION_CHANGED_BEFORE_DELIVERY', 'DISCUSSION_SCOPE_UNCONFIRMED',
                          'SUGGESTION_ALREADY_PROPOSED', 'DRAFT_PREMISE_CHANGED') and
                    prediction['reason_codes'] == ['STALE_STATE_INVALIDATED']):
                prediction['reason_codes'] = [error]
            if held and prediction['decision']=='WAIT' and prediction['reason_codes']==['NO_ADDED_GUIDANCE_VALUE']:
                prediction['reason_codes']=[held]
                prediction['admission_held']=True
            prediction.update(engine_mode=self.reasoner.mode, latency_source="SIMULATED",
                guidance_withheld_for_attribution=candidate.get('guidance_withheld_for_attribution', False),
                ignored_inactive_retirement_count=candidate.get('ignored_inactive_retirement_count',0),
                invalidated_prior=bool(self.state.invalidations), processed_audio_without_consent=False,
                reasoning=deepcopy(candidate["reasoning"]), error=error, candidate_age_ms=age,
                reasoner_elapsed_ms=candidate["reasoner_elapsed_ms"],
                state_version=self.state.version, decided_at_ms=now_ms)
            prediction['validation_error'] = validation_error
            if candidate.get('work_timing'):
                prediction['work_timing'] = deepcopy(candidate['work_timing'])
            if candidate.get('delivery_scope'):
                prediction['scope_timing'] = deepcopy(candidate['delivery_scope'])
            if self.replacement_enabled:
                prediction['guidance_change'] = deepcopy(candidate.get('guidance_change'))
                prediction['replacement_decision'] = deepcopy(replacement)
            prediction['metadata_issues'] = deepcopy(candidate.get('metadata_issues', []))
            if candidate.get('original_reasoning') is not None:
                # Audit only: never feed discarded annotations into learning state.
                prediction['original_reasoning'] = deepcopy(candidate['original_reasoning'])
            if reference:
                prediction['reference_delivery'] = dict(
                    based_on_state_version=candidate['snapshot_version'],
                    applied_at_state_version=self.state.version,
                    reviewed_through_turn_id=(basis.get('latest_turn') or {}).get('turn_id'),
                    reviewed_through_ms=(basis.get('latest_turn') or {}).get('end_ms'),
                    additional_completed_turns=len(snap['session_evidence'])-len(basis['session_evidence']),
                    interpretation='SOURCE_VALID_REFERENCE_NOT_A_JUDGMENT_OF_NEWER_SPEECH')
            if relevance_record:
                prediction['relevance_check'] = dict(preparation_id=relevance_record['preparation_id'],
                    original_state_version=relevance_record['based_on_state_version'],
                    checked_state_version=candidate['snapshot_version'],
                    result=deepcopy(candidate.get('relevance_check')), error=error)
                if applicable and prediction['reason_codes']==['NO_ADDED_GUIDANCE_VALUE']:
                    prediction['reason_codes']=['RELEVANCE_'+candidate['relevance_check']['verdict']]
            if applicable and not delivery_error:
                self.state.observations = deepcopy(prediction.get("observations", []))
                update = candidate['reasoning'].get('context_update')
                if update:
                    self.state.interaction_context = dict(**deepcopy(update), based_on_state_version=candidate['snapshot_version'])
                note = candidate.get('inquiry_update')
                if (note is not None and stack_mode and basis and basis.get('latest_turn') and 'guidance_stack' in basis
                        and participation_active(self.state.controls)
                        and not candidate['reasoning']['safeguards']['participation_boundary_turn_ids']
                        and not candidate.get('speaker_assignments')
                        and (basis.get('discussion_boundary') or {}).get('turn_id') ==
                            (self.discussion_boundary or {}).get('turn_id')
                        and candidate['snapshot_version'] > (self.state.interaction_context or {}).get(
                            'based_on_state_version', -1)):
                    # Keep the original reading position when speech continued during generation.
                    self.state.interaction_context = dict(**deepcopy(note),
                        reviewed_through_turn_id=basis['latest_turn']['turn_id'],
                        based_on_state_version=candidate['snapshot_version'])
                    # A later ledger update legitimately replaces the working note.
                    versions = {t['turn_id']: t['transcript_version'] for t in basis['session_evidence']}
                    moves = [{'turn_id': tid, 'transcript_version': versions[tid],
                              'kind': step['kind']} for step in note.get('steps', ())
                             if not step['tentative'] and len(step['evidence_turn_ids']) == 1
                             and step['kind'] in ('NEW_IDEA', 'CLAIM_WITH_REASON')
                             for tid in step['evidence_turn_ids']]
                    if moves:
                        prediction['child_move_evidence'] = moves
                retire = candidate['reasoning'].get('retire_display_id')
                retirement_allowed = (not compare_replacement or replacement['retire'] or
                    replacement['replace'] and prediction['displayed'])
                if not stack_mode and retire is not None and retirement_allowed:
                    for old in self.state.display_history:
                        if old['display_id'] == retire:
                            old.update(retired_at_ms=now_ms, retirement_reason='REASONER_RESOLVED_OR_SUPERSEDED')
                    self.state.clear_card('REASONER_RESOLVED_OR_SUPERSEDED', now_ms)
                lookup_allowed = prediction['reason_codes'][0] in (
                    'NO_ADDED_GUIDANCE_VALUE','VERIFIED_KNOWLEDGE_NOT_CONNECTED','VERIFIED_KNOWLEDGE_EVIDENCE_REQUIRED')
                side_reference = (self.state.workspace_lookup_enabled is True and prediction['displayed']
                    and not candidate['reasoning']['safeguards']['requires_verified_knowledge'])
                if request and self.research and (lookup_allowed or side_reference):
                    # No network in this lock: request only schedules a bounded worker.
                    turn_ids = request['evidence_turn_ids']
                    boundary = self.discussion_boundary
                    from .web_search import shareable_family_question
                    if self.state.workspace_lookup_enabled is False or (
                            self.state.workspace_lookup_enabled and not self.state.controls['context_consent_active']):
                        lookup = dict(status='REJECTED', reason='FAMILY_WEB_LOOKUP_DISABLED')
                    elif boundary and not all(self.state.turns[tid]['start_ms'] >= boundary['start_ms']
                                              for tid in turn_ids):
                        lookup = dict(status='REJECTED', reason='LOOKUP_OUTSIDE_CURRENT_INQUIRY')
                    elif self.state.workspace_lookup_enabled and not shareable_family_question(
                            request['question'], [self.state.session_id, *self.state.private_terms],
                            judgment_basis['session_evidence']):
                        lookup = dict(status='REJECTED', reason='LOOKUP_NEEDS_PUBLIC_QUESTION')
                    else:
                        lookup = self.research.request(request['question'], state_version=candidate['snapshot_version'],
                            evidence_turn_ids=turn_ids, now_ms=now_ms,
                            time_sensitive=request['time_sensitive'],manual=candidate['manual_request'])
                    self.state.research_status = deepcopy(lookup)
                    self.lookup_retry_at_ms = lookup.get('retry_at_ms')
                    self.lookup_waiting_for_capacity = lookup.get('reason') == 'SEARCH_ALREADY_RUNNING'
                    if lookup['status'] == 'PENDING' or lookup.get('result_pending'):
                        self.pending_lookup_evidence = {tid: self.state.turns[tid]['transcript_version']
                                                        for tid in turn_ids}
                    prediction['research_status'] = lookup
                    if not side_reference:
                        prediction.update(decision='DEFER',reason_codes=[lookup.get('reason') or lookup['status']],
                            displayed=False,guidance=None,knowledge_sources=[])
            # A source-validated resolution can retire old wording even if the
            # successor needs a scope check. Refinement still requires issuance.
            if prediction['decision'] not in ('WAIT', 'SHOW', 'MANUAL_RESPONSE'):
                if applicable and error == 'DISCUSSION_SCOPE_UNCONFIRMED':
                    updates = [edit for edit in updates if edit['action'] in ('ADDRESSED', 'CHILD_RESPONDED')]
                else:
                    updates = []
            if stack_mode and updates and not prediction['displayed']:
                guidance_stack.apply_updates(self.state, updates, now_ms)
            if (stack_mode and applicable and not error and not self.discussion_boundary and
                    not candidate.get('speaker_assignments') and not candidate.get('child_reply_draft') and
                    prediction['decision'] in ('WAIT', 'SHOW', 'MANUAL_RESPONSE') and
                    candidate.get('stack_updates') and judgment_basis.get('inquiry_routes')):
                # A partial has no evidentiary weight. If a new final arrived while the model
                # worked, advance only after the existing scope check covered that turn, or
                # the existing local test accepts it as a plain continuation.
                newer_ids = {t['turn_id'] for t in snap['session_evidence']} - {
                    t['turn_id'] for t in judgment_basis['session_evidence']}
                checked = {t['turn_id'] for t in candidate.get('scope_checked_through') or []}
                baseline = (judgment_basis.get('latest_turn') or {}).get('turn_id')
                if not newer_ids - checked or baseline and guidance_stack.alternative_fits_new_turns(
                        snap, baseline, ''):
                    route_edits = candidate['stack_updates']
                    if candidate['reasoning']['safeguards']['participation_boundary_turn_ids']:
                        route_edits = [edit for edit in route_edits if edit.get('action') == 'OUTDATED']
                    changed = inquiry_routes.apply_updates(self.state, judgment_basis, route_edits, now_ms)
                    if changed:
                        prediction['route_updates'] = changed
                        for move in changed:
                            linked = [r['display_id'] for r in guidance_stack.live_items(self.state)
                                      if r.get('prepared_investigation_id') == move['step_id']]
                            if linked:
                                guidance_stack.remove_items(self.state, linked, 'PREPARED_STEP_COMPLETED', now_ms,
                                    evidence=move['evidence_turn_ids'])
            if prediction["displayed"]:
                alternatives = self._admit_alternatives(candidate, prediction, snap, judgment_basis, reference, updates)
                set_id = f"{self.state.session_id}_d{len(self.state.display_history) + 1}" if alternatives else None
                self._issue(prediction, candidate, snap, judgment_basis, updates,
                            investigation_id=investigation_id, set_id=set_id)
                if alternatives:
                    from .learning import commit_learning_update
                    prediction['display_ids'] = [prediction['display_id']]
                    for option, option_candidate in alternatives:
                        self._issue(option, option_candidate, snap, judgment_basis, [], set_id=set_id)
                        prediction['display_ids'].append(option['display_id'])
                        reasoning = option_candidate['reasoning']
                        commit_learning_update(self.state, reasoning['learning_update'], option, now_ms,
                            context_dependent=bool(reasoning['safeguards'].get('context_source_ids')))
            elif snap['controls']['child_wants_stop'] or prediction['decision'] == 'SAFETY_HANDOFF':
                self.state.clear_card('PARTICIPATION_OR_SAFETY', now_ms)
            elif (not updates and self.durable_guidance and applicable and self.state.active_card and
                    prediction['decision']=='WAIT' and not candidate['reasoning'].get('knowledge_request')):
                card = self.state.active_card
                card.update(last_reviewed_at_ms=now_ms, last_reviewed_state_version=candidate['snapshot_version'])
                for old in self.state.display_history:
                    if old['display_id']==card['display_id']:
                        old.update(last_reviewed_at_ms=now_ms, last_reviewed_state_version=candidate['snapshot_version'])
                # No presentation revision, new exposure, ACK or evidence of
                # parent use. The same card remains on screen without repaint.
                prediction['guidance_retained']=card['display_id']
                self.state.presentation_events.append(dict(action='RETAIN',
                    reason='SOURCE_VALID_REFERENCE_KEPT_GUIDANCE' if reference and not current else 'CURRENT_JUDGMENT_KEPT_GUIDANCE',display_id=card['display_id'],
                    reviewed_state_version=candidate['snapshot_version'],
                    state_version=self.state.version,at_ms=now_ms,revision=self.state.presentation_revision))
            if (applicable and prediction['decision'] in ('WAIT','SHOW','MANUAL_RESPONSE') and
                    candidate.get('card_kind') not in ('CLOSE', 'NOTICE', 'DEFINE') and
                    not snap['controls']['child_wants_stop']):
                from .learning import commit_learning_update
                update=candidate['reasoning'].get('learning_update')
                if needs_review and update:
                    # A validated observation about earlier delivered help is
                    # independent of whether this new draft deserves display.
                    update=dict(plan=None,review=update['review']) if update['review'] else None
                if (preserve_active or investigation_issue) and update:
                    update=dict(plan=None,review=update['review']) if update['review'] else None
                commit_learning_update(self.state,update,prediction,now_ms,
                    context_dependent=bool(candidate['reasoning'].get('safeguards',{}).get('context_source_ids')))
            prediction['preparation_used_ids'] = candidate.get('preparation_used_ids', [])
            if relevance_record:
                self.preparation.complete_check(relevance_record, candidate.get('relevance_check') or {}, prediction, snap,
                    checked_fence=candidate.get('preparation_fence'))
                prediction['analysis_saved_as'] = None
            else:
                prediction['analysis_saved_as'] = None if preserve_active or investigation_issue else self.preparation.observe(candidate, prediction, snap)
            self.state.decisions.append(deepcopy(prediction))
            return prediction

    def _admit_alternatives(self, candidate, primary, snap, basis, reference, updates):
        options = candidate.get('alternative_directions', ())
        if (not options or not self.state.stack_enabled or primary['decision'] != 'SHOW'
                or not candidate.get('card_context') or candidate.get('child_reply_draft')
                or candidate['reasoning'].get('schema_version') != 'guidance.v1.5' or not basis['latest_turn']
                or any(update['action'] == 'REFINE' for update in updates)):
            return []
        from .attention import admission_reason
        from .governor import normalize
        from .reported_evidence import corroborated_testimony

        admitted = []
        messages = {normalize(primary['guidance']['message'])} | inquiry_routes.prepared_wording(snap.get('inquiry_routes', ()))
        titles = {normalize(candidate['card_context']['title'])}
        directions = {candidate['card_context']['direction']}
        cited_turns = {turn['turn_id']: turn for turn in basis['session_evidence']}
        for option in options[:2]:
            context, guidance = option['card_context'], option['guidance']
            if mentions_excluded([context,guidance],snap):
                continue
            title, message = normalize(context['title']), normalize(guidance['message'])
            direction = context['direction']
            if not title or direction == 'OBSERVE' or direction in directions or title in titles or message in messages:
                continue
            if snap['session_evidence'] != basis['session_evidence'] and not guidance_stack.alternative_fits_new_turns(
                    snap, basis['latest_turn']['turn_id'], guidance['message']):
                continue
            action = option['intended_child_action']
            evidence = guidance['evidence_turn_ids']
            cited = [cited_turns[tid] for tid in evidence if tid in cited_turns]
            if not all(corroborated_testimony(value, cited) for value in
                       (context['title'], context['why'] or '', context['useful_while'], context['retire_when'], action)):
                continue
            reasoning = empty_attentive_guidance(basis)
            reasoning.update(guidance=guidance, safeguards={
                **option['safeguards'], 'participation_boundary_turn_ids': []},
                attention={**candidate['reasoning']['attention'], 'reflection_exchange_id': None},
                learning_update=dict(plan=dict(opportunity=context['title'],
                    intended_child_action=action, evidence_turn_ids=evidence), review=None))
            try:
                validate_reasoning(reasoning, basis)
            except (ValueError, KeyError, TypeError):
                continue
            if admission_reason(reasoning, basis, reference=reference):
                continue
            result = govern(snap, reasoning, candidate_version=candidate['snapshot_version'],
                reference_basis=basis if reference else None)
            if not result['displayed']:
                continue
            if reference:
                result['reference_delivery'] = primary['reference_delivery']
            admitted.append((result, {**candidate, 'reasoning': reasoning, 'card_context': context}))
            messages.add(message)
            titles.add(title)
            directions.add(direction)
        return admitted

    def _issue(self, prediction, candidate, snap, basis, updates, *, investigation_id=None, set_id=None):
        now_ms = snap['now_ms']
        stack_mode = self.state.stack_enabled
        record = dict(display_id=f"{self.state.session_id}_d{len(self.state.display_history) + 1}",
            displayed_at_ms=now_ms, automatic=prediction['decision'] == 'SHOW',
            state_version=self.state.version, invalidated=False, issued_at_ms=now_ms,
            reviewed_through_ms=(basis.get('latest_turn') or {}).get('end_ms'),
            delivery_timing=delivery_timing.issued(candidate, now_ms))
        if set_id:
            record['automatic_set_id'] = set_id
            if set_id != record['display_id'] and not candidate.get('opening_material'):
                record['alternative_basis_turn_id'] = basis['latest_turn']['turn_id']
        if candidate.get('opening_material'):
            record['opening_material'] = True
        if candidate.get('guidance_source'):
            record['guidance_source'] = prediction['guidance_source'] = candidate['guidance_source']
        if candidate.get('card_kind'):
            record['kind'] = prediction['card_kind'] = candidate['card_kind']
        if candidate.get('card_practice'):
            record['practice'] = prediction['card_practice'] = candidate['card_practice']
        if stack_mode and getattr(self.reasoner, 'fast_live', False) and candidate.get('delivery_policy'):
            record['fast_primary'] = True
        if prediction.get('reference_delivery'):
            record['reference_delivery'] = deepcopy(prediction['reference_delivery'])
        if candidate.get('delivery_policy') and record['automatic']:
            record['scheduled_talking_point'] = True
        if investigation_id:
            record['prepared_investigation_id'] = investigation_id
        if self.require_render_ack:
            record.update(displayed_at_ms=None, rendered_at_ms=None,
                delivery_status='ISSUED', delivery_deadline_ms=now_ms + DELIVERY_WINDOW_MS)
            if stack_mode:
                record['paint_basis_turn_id'] = ((basis.get('latest_turn') or {}).get('turn_id')
                                               if not record.get('opening_material') else None)
            if self.browser_hidden and stack_mode:
                record.update(delivery_status='BUFFERED', buffered_while_hidden=True, buffer_reason='TAB_HIDDEN')
        if 'guidance' in prediction:
            record['guidance'] = deepcopy(prediction['guidance'])
            delivery_timing.child_audio_anchor(record, basis['session_evidence'])
            if stack_mode and candidate.get('card_context'):
                record['card_context'] = deepcopy(candidate['card_context'])
            record['knowledge_sources'] = deepcopy(prediction.get('knowledge_sources', []))
            history_ids = set(candidate['reasoning']['safeguards'].get('context_source_ids', []))
            if history_ids:
                refs = {r['source_id']: r for item in snap.get('context_source_manifest', [])
                        if item['context_source_id'] in history_ids for r in item['source_refs']}
                record['context_sources'] = deepcopy(list(refs.values()))
        else:
            record['proposals'] = deepcopy(prediction['proposals'])
        self.state.display_history.append(record)
        if stack_mode:
            guidance_stack.apply_updates(self.state, updates, now_ms, successor=record)
            if record.get('fast_primary') and not self.require_render_ack:
                guidance_stack.confirm_render(self.state, record, now_ms)
        else:
            self.state.active_card = deepcopy(record)
        self.state.presentation_revision += 1
        action = ('REFINE' if any(u['action'] == 'REFINE' for u in updates) else 'APPEND') if stack_mode else 'REPLACE'
        self.state.presentation_events.append(dict(action=action, reason='GOVERNOR_AUTHORIZED',
            display_id=record['display_id'], revision=self.state.presentation_revision, at_ms=now_ms))
        prediction.update(display_id=record['display_id'], issued=True, issued_at_ms=now_ms,
                          displayed=not self.require_render_ack, displayed_at_ms=record['displayed_at_ms'])

    def refresh_knowledge(self, now_ms):
        if not self.research or self.closed:
            return False
        with self.lock:
            context = self.state.knowledge_context
            changed = False
            if context.get('notes') and now_ms >= context.get('expires_at_ms',float('inf')):
                self.available_lookup_evidence.clear()
                self.state.knowledge_context = dict(mode='ON_DEMAND_SEARCH',status='EXPIRED',
                    review_status='UNVERIFIED',notes=[])
                changed = True
            result = self.research.poll(now_ms)
            if result and participation_active(self.state.controls):
                dependencies, self.pending_lookup_evidence = self.pending_lookup_evidence, {}
                valid = (bool(dependencies) and dependencies.keys() == set(result['evidence_turn_ids'])
                         and all(tid in self.state.turns
                                 and self.state.turns[tid]['transcript_version'] == rev
                                 and self.state.turns[tid]['transcript_status'] in ('FINAL', 'CORRECTED')
                                 for tid, rev in dependencies.items()))
                self.state.research_status = dict(status=result['status'] if valid else 'RESULT_EVIDENCE_CHANGED',
                    from_cache=result['from_cache'],question_digest=result['question_digest'])
                if valid:
                    context = deepcopy(result['context'])
                    self.available_lookup_evidence = dependencies if context['notes'] else {}
                    if context['notes']:
                        context['requested_for_turn_ids'] = list(dependencies)
                    if context != self.state.knowledge_context:
                        self.state.knowledge_context = context
                        changed = True
            controls = self.state.controls
            eligible = (participation_active(controls) and not controls['child_is_speaking']
                        and controls['asr_reliability'] == 'ADEQUATE')
            capacity_ready = self.lookup_waiting_for_capacity and not self.research.diagnostics()['pending']
            cooldown_ready = self.lookup_retry_at_ms is not None and now_ms >= self.lookup_retry_at_ms
            if eligible and (capacity_ready or cooldown_ready):
                self.lookup_waiting_for_capacity = False
                self.lookup_retry_at_ms = None
                self.state.research_status = dict(status='RETRY_READY')
                changed = True
            if changed:
                self.preparation.clear('KNOWLEDGE_CHANGED')
                self.state.version += 1
                self.state.events.append(dict(event_type='KNOWLEDGE_CONTEXT_CHANGED',state_version=self.state.version))
            return changed

    def close(self):
        with self.lock:
            self.closed = True
            self.preparation.clear('SESSION_CLOSED')
            if self.research:
                self.research.close()

    def preparation_diagnostics(self, now_ms):
        with self.lock:
            return dict(**self.preparation.diagnostics(self.state.snapshot(now_ms)),
                        relevance_check_enabled=self.relevance_enabled,
                        deep_nudge_review_enabled=self.deep_nudges,
                        evidence_review_enabled=bool(getattr(self.reasoner,'evidence_review',False)),
                        candidate_lifetime_ms=self.max_candidate_age_ms)

    def browser_visibility(self, hidden, changed_at_ms, now_ms):
        """Apply page transitions in client order; a late background request cannot undo a return."""
        if hidden is None:
            return
        if type(hidden) is not bool or type(changed_at_ms) is not int or not 0 <= changed_at_ms <= 2**53-1:
            raise ValueError('Invalid browser visibility transition.')
        with self.lock:
            if changed_at_ms <= self.browser_visibility_time:
                return
            self.browser_visibility_time = changed_at_ms
            self.browser_hidden = hidden
            if hidden and self.state.stack_enabled:
                guidance_stack.buffer_pending(self.state, now_ms)

    def presentation(self, now_ms):
        with self.lock:
            if self.state.stack_enabled:
                guidance_stack.expire_unrendered(self.state, now_ms, returning_browser=self.browser_visibility_time >= 0)
                guidance_stack.retire_unpainted_alternatives(self.state, now_ms, self.discussion_boundary)
            card = self.state.active_card
            if (card and card.get('delivery_status') == 'ISSUED' and
                    now_ms > card['delivery_deadline_ms']):
                for record in reversed(self.state.display_history):
                    if record['display_id'] == card['display_id']:
                        record['delivery_status'] = 'EXPIRED'
                        break
                self.state.clear_card('DELIVERY_EXPIRED', now_ms)
            result = dict(revision=self.state.presentation_revision, card=deepcopy(self.state.active_card))
            if self.state.stack_enabled:
                cards = deepcopy(guidance_stack.live_items(self.state))
                for item in cards:
                    item.update(inquiry_routes.card_route(self.state.session_brief, item))
                    if item.get('delivery_status') in ('ISSUED', 'BUFFERED') and item.get('stack_refines'):
                        previous = next((row for row in reversed(self.state.display_history)
                            if row['display_id'] == item['stack_refines'] and row.get('stack_active')
                            and not row.get('invalidated') and row.get('rendered_at_ms') is not None), None)
                        if previous:
                            item['previous_wording'] = {**deepcopy(previous),
                                **inquiry_routes.card_route(self.state.session_brief, previous)}
                result['guidance_stack'] = cards
            return result

    def acknowledge_render(self, display_id, now_ms, *, client_kind='UNSPECIFIED', browser_paint=None):
        with self.lock:
            if client_kind not in ('IOS', 'IPHONE', 'ANDROID', 'MAC', 'WINDOWS', 'BROWSER', 'UNSPECIFIED'):
                raise ValueError('Unknown render client kind.')
            record = next((r for r in self.state.display_history if r['display_id'] == display_id), None)
            if record is None:
                raise ValueError('Unknown guidance delivery.')
            if record.get('rendered_at_ms') is not None:
                return dict(acknowledged=True, duplicate=True, rendered_at_ms=record['rendered_at_ms'],
                            rendered_by=record.get('rendered_by', 'UNSPECIFIED'))
            presentation = self.presentation(now_ms)
            items = presentation.get('guidance_stack')
            card = (next((item for item in items if item['display_id'] == display_id), None)
                    if items is not None else presentation['card'])
            if (not card or card['display_id'] != display_id or record.get('invalidated') or
                    self.browser_hidden or record.get('delivery_status') == 'BUFFERED' or
                    not self.state.controls['consent_active'] or self.state.controls['paused'] or
                    not record.get('issued_at_ms', 0) <= now_ms <= record.get('delivery_deadline_ms', now_ms)):
                raise ValueError('Guidance was withdrawn, replaced, or expired before render confirmation.')
            record.update(rendered_at_ms=now_ms, displayed_at_ms=now_ms,
                          delivery_status='RENDER_CONFIRMED', rendered_by=client_kind)
            delivery_timing.rendered(record, now_ms, browser_paint)
            if self.state.stack_enabled and record.get('stack_id'):
                guidance_stack.confirm_render(self.state, record, now_ms)
            else:
                self.state.active_card = deepcopy(record)
            self.state.presentation_events.append(dict(action='RENDER_CONFIRMED', display_id=display_id,
                revision=self.state.presentation_revision, at_ms=now_ms, client_kind=client_kind))
            return dict(acknowledged=True, duplicate=False, rendered_at_ms=now_ms,
                        interpretation='RENDER_CONFIRMATION_NOT_READ_OR_USED')

    def decide(self, now_ms, *, manual_request=False):
        return self.commit(self.prepare(now_ms, manual_request=manual_request), now_ms)
