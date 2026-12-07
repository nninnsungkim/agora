"""Schedule the live coach and let a confirmed invalidation overtake obsolete work."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from threading import Lock
from copy import deepcopy
import re
from weakref import WeakSet

from .ede.contracts import reliable_turn
from .ede.fast_card import RecentNull, may_be_boundary
from .ede.child_signals import child_signal, immediate_move, revision_words
from .ede.attention import answers_prepared_lookup
from .ede.context import pending_learning_followup
from .ede.discussion_scope import (
    floor_handoff, needs_scope_judgment, parent_backchannel, scope_evidence_intact, scope_packet, scope_triggers,
    validate_scope, with_displayed_references,
)
from .ede.guidance_stack import live_items, remove_items
from .ede.prepared_cards import active_investigations, choose_investigation, cue_words, match_prefix
from .ede.state import participation_active
from .ede.usage_cost import measure_session


SCOPE_LEAD_MS = 3000
SCOPE_RELEASE_MS = 3000
MAX_SCOPE_CHECKS_PER_SLOT = 2
CHILD_REPLY_WAIT_MS = 8000
MIN_DRAFT_LEAD_MS = 2500
PREPARED_MIN_GAP_MS = 6000
EARLY_REQUEST_GAP_MS = 4500
ENDPOINT_BATCH_MS = 600
SHORT_OPEN_TURN_MS = 1000
RECENT_ENDPOINT_MS = 1500
CHILD_DRAFT_WINDOW_MS = 12000
LIVE_CARD_AGE_MS = 45000
PARENT_QUESTION_FRESH_MS = 2500
# An interrogative opening is only a floor signal. No partial words become evidence.
_PARENT_INTERROGATIVE = re.compile(
    r"^(?:(?:what|why|how|which|where|when|who)\s+(?:do|does|did|is|are|was|were|can|could|would|should|will)"
    r"|(?:can|could|would|did|do|are|will)\s+you)\b", re.IGNORECASE
)
LIVE_CARD_CHILD_TURNS = 4
_UNSURE_REPLY = re.compile(
    r"(?:(?:um+|erm+|uh+) )?(?:i (?:don't|do not) know|(?:i )?dunno|i(?:'m| am) not sure|not sure)"
    r"|(?:(?:음|어) )?(?:(?:그건|나도|저도) )?(?:잘 )?(?:모르겠어(?:요)?|몰라(?:요)?)"
)


class CoachingJobs:
    draft_during_child_turns = True

    def __init__(self, engine, on_candidate=None, speaker_context=None, *, quiet_ms=0, on_idle=None):
        self.engine = engine
        self.on_idle = on_idle
        self.fork_request = getattr(engine.reasoner, 'for_overlapping_generation', None)
        self.allow_overlap = bool(callable(self.fork_request) and engine.state.stack_enabled
                                  and getattr(engine.reasoner, 'opportunity_led', False)
                                  and getattr(engine.reasoner, 'delivery_interval_ms', 0)
                                  and not getattr(engine.reasoner, 'attribution_only', False))
        self.fast_live = bool(self.allow_overlap and getattr(engine.reasoner, 'fast_live', False))
        from .ede.live_turn_update import enabled as joint_state_enabled
        self.joint_live_state = self.fast_live and joint_state_enabled(engine.reasoner)
        self.pace_model_calls = bool(self.joint_live_state and getattr(engine.reasoner.provider, 'session_budget', None))
        self.next_routine_ms = 0
        self.routine_revision = 0
        self.ledger_pool = (ThreadPoolExecutor(max_workers=1, thread_name_prefix="agora-ledger")
                            if self.fast_live and not self.joint_live_state else None)
        self.ledger_future = None
        self.ledger_started_at = None
        self.ledger_basis = None
        self.ledger_discarded = False
        self.pool = ThreadPoolExecutor(max_workers=2 if self.allow_overlap else 1, thread_name_prefix="agora-coach")
        self.draining = WeakSet()
        self.active_turn_ids = frozenset()
        self.future = None
        self.view_waiter = Lock()
        self.pending = None
        self.closed = False
        self.active_meta = None
        self.on_candidate = on_candidate
        self.speaker_context = speaker_context
        self.last_submitted_version = None
        self.quiet_ms = quiet_ms
        self.pending_since_ms = None
        self.ready_at_ms = 0
        self.review_interval_ms = getattr(engine.reasoner, 'review_interval_ms', 0)
        self.last_started_at_ms = None
        interval=getattr(engine.reasoner,'delivery_interval_ms',0)
        from .coaching_cadence import CoachingCadence
        self.opportunity_led = bool(getattr(engine.reasoner, 'opportunity_led', False))
        self.cadence=CoachingCadence(interval, opportunity_led=self.opportunity_led) if interval else None
        self.last_completed_basis = None
        self.ready_candidate=None
        self.active_slot_id=None
        self.attribution_ready=False
        self.gated_version=None
        self.scope_probe=None
        self.active_scope=None
        self.stack_scopes={}
        self.speech_preparation = None
        self.prepared_checked_version = None
        self.endpoint_batch = None
        from .ede.partial_draft import PartialDraft
        self.partial_draft = PartialDraft()
        self.recent_null = RecentNull() if self.fast_live else None
        self.refresh_prepared_investigations()

    def view_futures(self):
        """Observation only: waiting for these existing jobs does not dispatch a job."""
        return tuple(f for f in (self.future, (self.scope_probe or {}).get('future')) if f and not f.done())

    def _card_transport(self, provider, now_ms):
        """Only a card call reaching the transport consumes the routine interval."""
        if not self.pace_model_calls:
            return provider
        from types import SimpleNamespace
        revision = self.routine_revision
        def started():
            with self.engine.lock:
                if not self.closed and self.routine_revision == revision:
                    self.next_routine_ms = max(self.next_routine_ms, now_ms + self.cadence.interval_ms)
        def request(packet, **options):
            return provider.request(packet, on_dispatch=started, **options)
        return SimpleNamespace(request=request)

    def wait_for_view(self, futures, timeout):
        # Keep at most one waiting reader per session, outside the mutation lock.
        if not futures:
            return True
        if not self.view_waiter.acquire(blocking=False):
            return False
        try:
            wait(futures, timeout=timeout, return_when=FIRST_COMPLETED)
            return True
        finally:
            self.view_waiter.release()

    def holds_opening_topic(self, preparation, now_ms):
        # Give an open invitation its first slot to acquire a topic. The slot deadline
        # is a backstop if the preparation heuristic misses a real participant idea.
        slot = self.cadence.slot if self.pace_model_calls else None
        return bool(slot and slot['slot_id'] == 1 and now_ms < slot['due_at_ms']
                    and isinstance(preparation, dict) and preparation.get('status') == 'WAITING_FOR_TOPIC')

    def _remaining_gap(self, now_ms):
        history = self.engine.state.display_history
        if not history:
            return 0
        last_card = history[-1]
        last_display = last_card.get('rendered_at_ms') or last_card['issued_at_ms']
        return max(0, last_display + PREPARED_MIN_GAP_MS - now_ms)

    @staticmethod
    def _record_draft(slot, candidate, reason, now_ms, *, display_id=None):
        """Attribute a terminal decision without keeping words or an additional transcript."""
        if not slot or not candidate or not candidate.get('fast_draft'):
            return
        work = candidate.get('work_timing') or {}
        entries = slot.setdefault('fast_draft_outcomes', [])
        entries.append(dict(work_id=work.get('work_id'), snapshot_version=candidate['snapshot_version'],
                            at_ms=now_ms, reason=reason, display_id=display_id, **candidate['fast_draft']))
        if len(entries) > 32:
            del entries[:-32]

    def _gap_followup(self, slot, candidate, now_ms):
        """An unfinished utterance may be split across finalized segments by ASR.

        Preserve that draft for the existing draft-specific semantic check. Separate
        answers keep their normal replacement path. Punctuation cannot authorize display.
        """
        anchor = slot.get('gap_draft_basis')
        if not anchor or not candidate or not candidate.get('card_kind'):
            return False
        state = self.engine.state
        trial = state.controls.get('soniox_native_confidence_trial', False)
        basis = state.turns.get(anchor['turn_id'])
        if not basis:
            return False  # Normal source/version validation will reject a missing basis.
        later = [t for t in state.dialogue_turns() if t['start_ms'] > anchor['start_ms']
                 and reliable_turn(t, soniox_trial=trial) and not floor_handoff(t['text'])]
        children = [t for t in later if t['speaker'] == 'CHILD']
        if not children:
            return False
        last = max(children, key=lambda t: t['start_ms'])
        if (basis['speaker'] == 'CHILD' and basis.get('speaker_id')
                and basis['text'].rstrip().endswith((',', '，', '-', '–', '—', '…'))
                and all(t['speaker'] == 'CHILD' and t['speaker_id'] == basis['speaker_id'] for t in later)):
            candidate['gap_followup_id'] = last['turn_id']
            return False
        slot['superseded_gap_draft'] = dict(turn_id=last['turn_id'],
                                            previous_turn_id=anchor['turn_id'], at_ms=now_ms)
        self._record_draft(slot, candidate, 'NEW_CHILD_RESPONSE_IN_GAP', now_ms)
        slot.pop('gap_draft_basis')
        return True

    def release_in(self, now_ms):
        if self.fast_live and self.cadence.slot and (
                self.cadence.slot.get('local_hold_version') == self.engine.state.version or
                self.ready_candidate and self.ready_candidate.get('card_kind')):
            return self._remaining_gap(now_ms) or None
        return None

    def refresh_prepared_investigations(self):
        state = self.engine.state
        self.prepared_investigations = active_investigations(state.session_brief, state.language)
        from .ede import prepared_semantics
        prior = getattr(self, 'prepared_index_work', None)
        if prior:
            prior.cancel()
        self.prepared_index_work = None
        if (not self.closed and any(o.get('scope_terms') and o.get('possibilities') for o in self.prepared_investigations)
                and (folder := prepared_semantics.configured())):
            if not getattr(self, 'prepared_index_pool', None):
                self.prepared_index_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='agora-prepared-index')
            self.prepared_index_work = self.prepared_index_pool.submit(
                prepared_semantics.prepare, folder, self.prepared_investigations)
        self.prepares_from_speech = bool(self.cadence and (self.prepared_investigations or self.fast_live) and
            getattr(self.engine.reasoner, 'prepare_while_speaking', False))
        self.speech_preparation = None
        self.prepared_checked_version = None

    def prepare_from_speech(self, turn, prefix, now_ms):
        """Prefer a prepared move. On a stable child preview, draft once in idle capacity."""
        if self.closed or not self.prepares_from_speech or turn['speaker'] != 'CHILD' or not turn['speaker_id']:
            return
        with self.engine.lock:
            state = self.engine.state
            controls = state.controls
            if turn['transcript_status'] != 'PARTIAL' or not participation_active(controls):
                return
            words = cue_words(prefix or '')
            draft = self.speech_preparation
            if (draft and self._same_preparation_turn(turn, draft) and
                    (words == draft['prefix'] or words.startswith(draft['prefix'] + ' '))):
                return
            option = None if self.engine.discussion_boundary else match_prefix(words, self.prepared_investigations)
            self.speech_preparation = (dict(turn_id=turn['turn_id'], speaker_id=turn['speaker_id'],
                prefix=words, option=option, prepared_at_ms=now_ms) if option else None)
            slot = self.cadence.slot
            if (option or not slot or slot.get('partial_model_draft') or not self.fast_live
                    or self.pace_model_calls and now_ms < self.next_routine_ms
                    or not state.controls.get('soniox_native_confidence_trial')
                    or not self.engine.reasoner.delivery_enabled or self.scope_probe
                    or self._draining_count() or not prefix or len(prefix.split()) < 3 or len(prefix) < 12
                    or prefix != turn['text'] or may_be_boundary(turn)
                    or self.partial_draft.last_turn == (turn['turn_id'], turn['speaker_id'])):
                return
            from .ede.fast_card import generate
            snapshot = state.snapshot(now_ms)
            from .ede.prepared_cards import choose_stuck_help
            if (choose_stuck_help(turn, state) or
                    immediate_move(snapshot, turn, [*snapshot['session_evidence'][-6:], turn])):
                return  # Recompute the zero-call move on the final.
            key = (turn['turn_id'], turn['speaker_id'])
            view = self.fork_request()
            boundary = deepcopy(self.engine.discussion_boundary)
            def still_allowed():
                with self.engine.lock:
                    current = state.latest_turn()
                    return (not self.closed and not self.engine.closed and participation_active(state.controls)
                            and state.version == snapshot['state_version'] and current is not None
                            and current['speaker_id'] == key[1] and current['turn_id'] == key[0]
                            and self.engine.discussion_boundary == boundary)
            def schedule(packet, **options):
                if self.partial_draft.stage(key, self.pool, self._card_transport(view.provider, now_ms), packet, still_allowed=still_allowed,
                                            billing_session=state.session_id, **options):
                    slot['partial_model_draft'] = True
            generate(view, snapshot, preview=turn, schedule=schedule)

    @staticmethod
    def _same_preparation_turn(turn, draft):
        return turn['turn_id'] == draft['turn_id'] and turn['speaker_id'] == draft['speaker_id']

    def retract_preparation(self, turn_id):
        self.partial_draft.discard(turn_id)
        if self.recent_null:
            self.recent_null.clear()
        if self.speech_preparation and self.speech_preparation['turn_id'] == turn_id:
            self.speech_preparation = None

    def _capture(self, now_ms, *, immediate=False):
        if self.pending is None:
            self.pending_since_ms = now_ms
        self.pending = self.engine.state.snapshot(now_ms)
        self.last_submitted_version = self.pending['state_version']
        self.ready_at_ms = now_ms if immediate else min(now_ms+self.quiet_ms,self.pending_since_ms+200)
        if not immediate and self.last_started_at_ms is not None:
            self.ready_at_ms = max(self.ready_at_ms, self.last_started_at_ms+self.review_interval_ms)
        if self.speaker_context:
            self.pending['speaker_hypotheses'] = self.speaker_context()

    def submit(self, now_ms):
        if self.cadence:
            self.pump(now_ms);return
        if self.closed or self.last_submitted_version == self.engine.state.version:
            return
        self._capture(now_ms)
        self.pump(now_ms)

    def _take_completed_candidate(self):
        """Consume the single worker's result once, including failures tied to its input version."""
        if self.future is None or not self.future.done():
            return None
        try:
            return self.future.result()
        except Exception:
            version, started_at = self.active_meta
            return dict(session_id=self.engine.state.session_id, snapshot_version=version,
                        reasoning=self.engine.empty_output({'state_version': version}),
                        manual_request=False, error='REASONER_JOB_FAILED', prepared_at_ms=started_at,
                        reasoner_elapsed_ms=None)
        finally:
            self.future = None

    def _detach(self, future):
        # An HTTP request already sent may finish. Count its worker while running
        # without retaining its transcript or permitting a late result to commit.
        if future and not future.cancel() and not future.done():
            self.draining.add(future)

    def _draining_count(self):
        return sum(not job.done() for job in self.draining)

    def _supersede_inflight(self, now_ms):
        """One replacement per slot, only when the original evidence is invalid."""
        if (not self.allow_overlap or not self.future or self.future.done() or not self.active_turn_ids
                or self._draining_count() or self._slot_refreshed(self.cadence.slot)):
            return
        engine = self.engine
        with engine.lock:
            version, _ = self.active_meta
            state = engine.state
            boundary = engine.discussion_boundary
            if boundary and boundary['state_version'] > version:
                change = boundary
            elif (state.invalidations and state.invalidations[-1]['state_version'] > version
                    and state.invalidations[-1]['turn_id'] in self.active_turn_ids):
                change = state.invalidations[-1]
            else:
                return
            turn = state.turns.get(change['turn_id'])
            if (not turn or not participation_active(state.controls)
                    or not reliable_turn(turn, soniox_trial=state.controls.get('soniox_native_confidence_trial', False))):
                return
            self._detach(self.future)
            self.future = None
            self.cadence.slot['superseded_draft'] = dict(
                turn_id=turn['turn_id'], kind=change.get('kind') or change.get('event_type'),
                state_version=change['state_version'], draft_state_version=version, discarded_at_ms=now_ms,
                overtook_running_request=bool(self._draining_count()))

    def _apply_speaker_assignments(self, candidate):
        if not self.on_candidate or not candidate.get('speaker_assignments'):
            return False
        try:
            return self.on_candidate(candidate)
        except ValueError:
            candidate['error'] = 'INVALID_SPEAKER_ATTRIBUTION'
            return False

    def _apply_opening_attribution(self, candidate, now_ms):
        """Carry only an unshown question across initial voice-to-role assignment."""
        engine = self.engine
        buffer = engine.preparation
        draft = candidate.get('opening_question')
        prior = next((row for row in buffer.records if 'opening_question' in row), None)
        if not draft and not (prior and candidate.get('speaker_assignments')):
            return self._apply_speaker_assignments(candidate)
        with engine.lock:
            before = engine.state.snapshot(now_ms)
            fence = candidate.get('preparation_fence')
            valid = bool(not candidate.get('error') and fence and buffer.valid(fence, before))
            version, created = candidate['snapshot_version'], candidate['prepared_at_ms']
            if not draft and prior and buffer.valid(prior['_fence'], before):
                draft = prior['opening_question']
                version, created = prior['based_on_state_version'], prior['created_at_ms']
            assigned = self._apply_speaker_assignments(candidate)
            boundary = engine.discussion_boundary
            if (draft and valid and not candidate.get('error') and not engine.discussion_changed(candidate)
                    and (not boundary or all(engine.state.turns[tid]['start_ms'] >= boundary['start_ms']
                                             for tid in draft['evidence_turn_ids']))
                    and (assigned or not candidate.get('speaker_assignments'))):
                # The original bytes were checked before the synchronous role
                # change. Fence the same material under the new role revisions.
                buffer.stage_opening_question(draft, engine.state.snapshot(now_ms),
                                              based_on=version, created_at=created)
            return assigned

    def pump(self, now_ms):
        if self.closed:
            return
        if self.cadence:
            self._pump_paced(now_ms);return
        if self.engine.refresh_knowledge(now_ms):
            self._capture(now_ms, immediate=True)
        candidate = self._take_completed_candidate()
        if candidate is not None:
            if not candidate.get('reasoner_dispatched', True):
                # An input/attribution gate is not an educational review and
                # must not make the opening exchange wait a full interval.
                self.last_started_at_ms = None
                if self.pending:
                    self.ready_at_ms = now_ms
            if self._apply_speaker_assignments(candidate):
                self._capture(now_ms, immediate=True)
            result=self.engine.commit(candidate, now_ms)
            if (not self.engine.deep_nudges and (result.get('reason_codes') == ['RELEVANCE_DROP']
                    or result.get('retired_obsolete_insight'))
                    and not self.pending and not self.engine.closed):
                # DROP judged the old wording, not the new conversation's
                # educational opportunity. Complete that event with one fresh
                # generation now; a null generation does not schedule another.
                self._capture(now_ms, immediate=True)
            if (self.engine.deep_nudges and candidate['reasoning'].get('guidance')
                    and result.get('analysis_saved_as') and not self.pending
                    and not self.engine.closed):
                # Draft generation never authorizes an automatic card. Queue
                # one fresh quality/applicability decision, even if no new turn
                # arrived. WAIT and overtaken reviews do not spin on timers.
                self._capture(now_ms,immediate=True)
        if not self.future and self.on_idle:
            before = self.engine.state.version
            self.on_idle()
            if self.pending and self.engine.state.version != before:
                self._capture(now_ms, immediate=True)
        if not self.future and self.pending and now_ms >= self.ready_at_ms:
            snapshot, self.pending = self.pending, None
            self.pending_since_ms = None
            if snapshot["state_version"] == self.engine.state.version and not self.engine.state.controls["paused"]:
                # The queued evidence can be several seconds old. Capture the
                # current clock, controls and follow-up memory at dispatch;
                # waiting is not model time. Original delivery timing remains
                # anchored to the source event by the engine.
                snapshot=self.engine.state.snapshot(now_ms)
                if self.speaker_context:
                    snapshot['speaker_hypotheses']=self.speaker_context()
                self.active_meta = (snapshot['state_version'], now_ms)
                self.last_started_at_ms = now_ms
                self.future = self.pool.submit(self.engine.prepare_snapshot, snapshot)

    def _record_dispatch_wait(self, reason, now_ms):
        """Bounded diagnostics for a slot's observed gates. Never queue work here."""
        slot = self.cadence.slot
        waits = slot.setdefault('dispatch_waits', {})
        row = waits.setdefault(reason, {'first_observed_at_ms': now_ms})
        row.update(last_observed_at_ms=now_ms, latest_turn_id=(self.cadence.signature or (None,))[0])

    def _pump_paced(self, now_ms):
        knowledge_changed = self.engine.refresh_knowledge(now_ms)
        with self.engine.lock:
            state=self.engine.state
            if any(option.get('resource') for option in self.prepared_investigations):
                for display_id in self.engine.offer_opening_material(self.prepared_investigations, now_ms):
                    self._track_active_scope(dict(display_id=display_id, baseline=None, checked_turns=None))
            if self.fast_live:
                self._expire_live_cards(now_ms)
                if knowledge_changed and state.knowledge_context.get('status') == 'AVAILABLE':
                    self.last_completed_basis = None
            active=self.cadence.observe(state.latest_turn(),state.controls,now_ms)
            self.cadence.rendered(state.display_history)
        candidate = self._take_completed_candidate()
        if candidate is not None and active and self.active_slot_id == self.cadence.slot['slot_id']:
            if candidate.get('error') == 'SNAPSHOT_CHANGED_BEFORE_DISPATCH':
                self.last_completed_basis = None
            if not candidate.get('reasoner_dispatched', True):
                timing = candidate.get('work_timing') or {}
                self.cadence.slot['last_undispatched_candidate'] = dict(
                    at_ms=now_ms, work_id=timing.get('work_id'), turn_id=timing.get('basis_turn_id'),
                    state_version=candidate['snapshot_version'],
                    reason=candidate.get('error') or 'SESSION_OR_INPUT_INELIGIBLE')
                self.cadence.slot.pop('overlap_replacement_version', None)
                self.gated_version = candidate['snapshot_version']
                self.ready_candidate = None
                return
            elapsed = candidate.get('reasoner_elapsed_ms')
            if elapsed is not None:
                self.cadence.durations.append(round(elapsed))
            if not self.engine.discussion_changed(candidate) and self._apply_opening_attribution(candidate, now_ms):
                # The next normal judgment can reuse a question already drafted
                # from these words. Only that judgment can authorize a card.
                self.attribution_ready = True
                candidate = None
            self.ready_candidate = candidate
        with self.engine.lock:
            self._finish_scope_probe(now_ms, active)
        if not active:
            self.partial_draft.discard()
            if self.recent_null:
                self.recent_null.clear()
            self.speech_preparation=None
            self.endpoint_batch=None
            self.pending=None
            self.ready_candidate=None;return
        if self._show_prepared(now_ms):
            return
        if self.fast_live:
            with self.engine.lock:
                child = max((t for t in state.turns.values()
                             if t['speaker'] == 'CHILD' and reliable_turn(t,
                                 soniox_trial=state.controls.get('soniox_native_confidence_trial', False))),
                            key=lambda turn: turn['start_ms'], default=None)
                if child and may_be_boundary(child):
                    self._record_draft(self.cadence.slot, self.ready_candidate, 'PARTICIPATION_BOUNDARY', now_ms)
                    self.ready_candidate = None
                    return
                self.check_active_presentation(now_ms)
        self._supersede_inflight(now_ms)
        self._supersede_contradicted_child_draft(now_ms)
        if self.ready_candidate:
            with self.engine.lock:
                # Refresh once without moving the slot's original deadline. If
                # it is overtaken again, commit records a miss at that deadline.
                slot = self.cadence.slot
                if (not self._slot_refreshed(slot) and
                        self.engine.discussion_changed(self.ready_candidate)):
                    slot['superseded_draft'] = dict(self.engine.discussion_boundary,
                        discarded_at_ms=now_ms, draft_state_version=self.ready_candidate['snapshot_version'])
                    self._record_draft(slot, self.ready_candidate, 'DISCUSSION_CHANGED', now_ms)
                    self.ready_candidate = None
                if self._gap_followup(slot, self.ready_candidate, now_ms):
                    self.ready_candidate = None
                child_draft_ready = False
                if self.ready_candidate and self.ready_candidate.get('child_reply_draft'):
                    child_draft = self._child_draft_state(self.ready_candidate, now_ms)
                    if child_draft == 'SPEAKING':
                        self._record_dispatch_wait('AWAITING_FINAL_FOR_DRAFT', now_ms)
                        return
                    slot['child_draft_outcome'] = child_draft
                    child_draft_ready = child_draft == 'COMPATIBLE_FINAL'
                    if not child_draft_ready:
                        self._record_draft(slot, self.ready_candidate, child_draft, now_ms)
                        self.ready_candidate = None
                near_deadline = now_ms >= self.cadence.deadline - SCOPE_LEAD_MS
                release_now = self.ready_candidate and (
                    child_draft_ready or now_ms >= self.cadence.deadline
                    or self._ready_opportunity(self.ready_candidate, now_ms))
                if self.fast_live and self.ready_candidate and self.ready_candidate.get('card_kind'):
                    remaining = self._remaining_gap(now_ms)
                    if remaining:
                        release_now = False
                        self.ready_candidate['display_not_before_ms'] = now_ms + remaining
                        self._record_dispatch_wait('PREPARED_DISPLAY_GAP', now_ms)
                # Check the first suffix early enough to catch an actual
                # pivot. A recent successful result can authorize release
                # without repeatedly chasing ordinary appended speech.
                if self.ready_candidate and (release_now or near_deadline or not slot.get('scope_checks')):
                    if self._scope_pending(self.ready_candidate, now_ms):
                        self._record_dispatch_wait('AWAITING_SCOPE', now_ms)
                        return
                if release_now and self._parent_question_in_progress(self.ready_candidate, now_ms):
                    self._record_dispatch_wait('PARENT_ASKING_QUESTION', now_ms)
                    return
                if release_now:
                    candidate, self.ready_candidate = self.ready_candidate, None
                    answered = candidate.get('answered_references')
                    resolutions = self._current_resolutions(answered['packet'], self._scope_packet(candidate),
                                                             answered['items']) if answered else []
                    result = self.engine.commit(candidate, now_ms)
                    self._record_draft(slot, candidate, ('ISSUED' if result.get('issued') else
                        candidate.get('error') or ','.join(result.get('reason_codes', [])) or 'WITHHELD'),
                        now_ms, display_id=result.get('display_id') if result.get('issued') else None)
                    retired = self._retire_resolved_references(resolutions, now_ms)
                    if answered and 'scope_audit' in answered:
                        answered['scope_audit']['applied_retirements'] += retired
                    if self.fast_live and not result.get('issued'):
                        self._retire_overtaken_basis(candidate, result, now_ms)
                    card = self.engine.state.active_card or {}
                    basis = candidate.get('reference_basis')
                    if (basis and card.get('scheduled_talking_point') and
                            result.get('display_id') == card['display_id'] and result.get('issued')):
                        display_ids = result.get('display_ids', [card['display_id']])
                        for display_id in reversed(display_ids):
                            self._track_active_scope(dict(display_id=display_id,
                                baseline=basis['latest_turn']['turn_id'],
                                checked_turns=candidate.get('scope_checked_through'),
                                confirmation=candidate.get('scope_confirmation')))
                        if candidate.get('scope_delivery'):
                            slot['scope_delivery'] = candidate['scope_delivery']
                    self.cadence.finish(result, now_ms)
                    self.cadence.rendered(self.engine.state.display_history)
        if now_ms>=self.cadence.deadline and not self.ready_candidate:
            self.cadence.slot.update(status='LATE',reason=['WAITING_ON_MODEL' if self.future else 'INPUT_NOT_ELIGIBLE'])
        if self.future:
            self._record_dispatch_wait('GENERATION_IN_FLIGHT', now_ms)
            return
        if self.scope_probe and not (self.fast_live and self.scope_probe.get('display_id')):
            self._record_dispatch_wait('AWAITING_SCOPE', now_ms)
            return
        if self.ready_candidate:
            self._record_dispatch_wait('CANDIDATE_AWAITS_RELEASE', now_ms)
            return
        if self.ledger_future and self.ledger_future.done():
            ledger, self.ledger_future = self.ledger_future, None
            if not self.ledger_discarded:
                if ledger.exception() is None:
                    record = ledger.result()
                    if not self.engine.discussion_changed(record) and self._apply_speaker_assignments(record):
                        self.attribution_ready = True
                    self.engine.commit(record, now_ms)
            self.ledger_discarded = False
        self._maybe_start_ledger(now_ms)
        if self.allow_overlap and self._draining_count() >= 2:
            self._record_dispatch_wait('PREVIOUS_WORK_DRAINING', now_ms)
            return
        slot = self.cadence.slot
        if slot.get('local_hold_version') == self.engine.state.version and self._remaining_gap(now_ms):
            self._record_dispatch_wait('PREPARED_DISPLAY_GAP', now_ms)
            return
        if 'overlap_replacement_version' in slot:
            # The replacement has already had its turn. Coalesce subsequent
            # changes until the next opportunity instead of chasing each pivot.
            if now_ms >= self.cadence.deadline:
                if 'wait_reason' in slot or 'blocked_reason' in slot:
                    self.cadence.finish_without_new_evidence(now_ms)
                else:
                    self.cadence.finish(dict(decision='SUPPRESS', reason_codes=['SLOT_REFRESH_LIMIT']), now_ms)
            return
        preparation = self.on_idle() if self.on_idle else None
        opening_wait = self.holds_opening_topic(preparation, now_ms)
        with self.engine.lock:
            state=self.engine.state;latest=state.latest_turn();controls=state.controls
            finals=[t for t in state.dialogue_turns() if t['transcript_status'] in ('FINAL','CORRECTED')]
            completed = max(reversed(finals), key=lambda turn: turn['start_ms'], default=None)
            boundary = self.engine.discussion_boundary
            needs_roles=bool(controls.get('soniox_native_confidence_trial') and len(finals)>=2
                and any(t['speaker'] in ('OTHER','UNKNOWN') for t in finals))
            boundary_signal = bool(self.fast_live and completed and may_be_boundary(completed))
            fresh_fact = bool(self.fast_live and self.last_completed_basis is None and
                set(state.knowledge_context.get('requested_for_turn_ids', ())).intersection(
                    t['turn_id'] for t in finals[-4:] if t['speaker'] == 'CHILD'))
            basis_turn = completed
            if (self.pace_model_calls and completed and not needs_roles and not self.attribution_ready
                    and not boundary_signal and not self._slot_refreshed(slot)
                    and completed['speaker'] not in ('PARENT', 'CHILD')):
                # A bystander's words cannot enter the fast card's evidence packet.
                # Using them as a new dispatch key paid repeatedly for the same
                # conversation. Corrections, role handoff, new facts and scope
                # retain their own paths and version guards.
                trial = controls.get('soniox_native_confidence_trial', False)
                basis_turn = max((t for t in finals if reliable_turn(t, soniox_trial=trial)),
                                 key=lambda t:t['start_ms'], default=None)
                if not basis_turn:
                    self._record_dispatch_wait('NO_ELIGIBLE_PARTICIPANT_EVIDENCE', now_ms)
                    if now_ms >= self.cadence.deadline:
                        self.cadence.finish_without_new_evidence(now_ms)
                    return
            basis = self._completed_basis(basis_turn, state, boundary) if self.opportunity_led and basis_turn else None
            targets = set()
            if completed and completed['speaker'] == 'PARENT':
                targets = {row['guidance']['message'] for row in live_items(state)}
                active_message = ((state.active_card or {}).get('guidance') or {}).get('message')
                if active_message:
                    targets.add(active_message)
            priority_child = self.fast_live and completed and self._priority_child(finals, completed, targets)
            priority_update = bool(priority_child)
            if self.pace_model_calls and basis and (opening_wait or now_ms < self.next_routine_ms):
                # Local moves, scope invalidation and card retirement were processed above.
                # Coalesce routine model work only. Keep all finals so the next dispatch
                # reads the latest conversation, even if there was no new event at expiry.
                correction_or_context = self.last_completed_basis and self.last_completed_basis[3:] != basis[3:]
                pending_speculation = self.partial_draft.last_turn == (completed['turn_id'], completed['speaker_id'])
                priority_update = priority_update or correction_or_context or pending_speculation
                if not (needs_roles or self.attribution_ready or boundary_signal or fresh_fact or priority_update
                        or self._slot_refreshed(slot)):
                    reason = 'WAITING_FOR_OPENING_TOPIC' if opening_wait else 'COALESCING_ROUTINE_MODEL_CALL'
                    self._record_dispatch_wait(reason, now_ms)
                    if now_ms >= self.cadence.deadline:
                        slot.setdefault('wait_reason', [reason])
                        self.cadence.finish_without_new_evidence(now_ms)
                    return
            draft = self._child_draft_target(latest, completed, now_ms) if not needs_roles else None
            early = (self.opportunity_led and completed and completed['speaker'] == 'CHILD'
                     and reliable_turn(completed, soniox_trial=controls.get('soniox_native_confidence_trial', False))
                     and (self.last_started_at_ms is None or now_ms - self.last_started_at_ms >= EARLY_REQUEST_GAP_MS
                          or self.fast_live and self.partial_draft.matches_final_words(completed)
                          or self.fast_live and (self._remaining_gap(now_ms) or
                              (slot.get('superseded_gap_draft') or {}).get('turn_id') == completed['turn_id'])))
            if (now_ms<self.cadence.deadline-self.cadence.lead_ms and not needs_roles and
                    not self.attribution_ready and not early and not draft and not boundary_signal and not fresh_fact and not priority_update
                    and not self._slot_refreshed(self.cadence.slot)):
                self._record_dispatch_wait('BEFORE_PREPARATION_WINDOW', now_ms)
                return
            if basis is not None and basis == self.last_completed_basis:
                self._record_dispatch_wait('SAME_COMPLETED_BASIS', now_ms)
                if now_ms >= self.cadence.deadline:
                    self.cadence.finish_without_new_evidence(now_ms)
                return
            # A passive reference can be prepared from completed evidence while
            # another utterance streams. Never send unfinished words as evidence.
            if not finals or state.version==self.gated_version:
                self._record_dispatch_wait('NO_FINAL_EVIDENCE' if not finals else 'PREVIOUSLY_GATED_VERSION', now_ms)
                return
            snapshot=state.snapshot(now_ms)
            evidence_revision = (len(state.invalidations), self.engine._discard_before_version)
            snapshot['latest_turn']=snapshot['session_evidence'][-1]
            if (self.opportunity_led and not needs_roles and not self.attribution_ready and
                    not self._slot_refreshed(self.cadence.slot) and not fresh_fact and not boundary_signal and
                    self._only_parent_backchannels(snapshot, basis, targets)):
                self.last_completed_basis = basis
                self._record_dispatch_wait('PARENT_YIELDED_FLOOR', now_ms)
                self.cadence.slot['wait_reason'] = ['PARENT_YIELDED_FLOOR']
                if now_ms >= self.cadence.deadline:
                    self.cadence.finish_without_new_evidence(now_ms)
                return
            if latest and latest['transcript_status']=='PARTIAL':
                # This matches the Governor's existing passive-reference rule:
                # reliability belongs to the completed evidence being used.
                # Live controls and partial text remain untouched. A low-score
                # or unmeasured audio final still fails the same evidence policy.
                from .ede.transcript_evidence import transcript_evidence
                qualified=transcript_evidence(snapshot['latest_turn'],
                    soniox_trial=controls.get('soniox_native_confidence_trial',False))['eligible']
                snapshot['controls']['asr_reliability']='ADEQUATE' if qualified else 'INSUFFICIENT'
            if snapshot['controls']['asr_reliability']!='ADEQUATE':
                self._record_dispatch_wait('INSUFFICIENT_ASR', now_ms)
                return
            snapshot['pending_parent_question']=bool(snapshot['latest_turn']['speaker']=='PARENT'
                and '?' in snapshot['latest_turn']['text'])
            # Give the child's imminent answer a chance to shape the first draft.
            # Bound the wait by the original deadline, and never delay a refresh
            # or the voice-role assignment needed before coaching can begin.
            slot = self.cadence.slot
            wait_until = min(self.cadence.deadline - MIN_DRAFT_LEAD_MS,
                             self.cadence.deadline - self.cadence.lead_ms + CHILD_REPLY_WAIT_MS)
            if (slot['slot_id'] > 1 and not needs_roles and not self.attribution_ready and
                    not early and not priority_child and not draft and not self._slot_refreshed(slot)
                    and now_ms < wait_until and
                    (snapshot['pending_parent_question'] or
                     latest['speaker'] == 'CHILD' and latest['transcript_status'] == 'PARTIAL')):
                self._record_dispatch_wait('AWAITING_CHILD_REPLY', now_ms)
                return
            if (controls.get('soniox_native_confidence_trial') and not needs_roles and not draft and
                    not (self.fast_live and early or priority_child) and
                    self._wait_for_endpoint_batch(latest, now_ms)):
                self.pending = snapshot
                return
            snapshot['delivery_policy']=self.cadence.policy()
            slot.pop('gap_draft_basis', None)
            if self.fast_live and early and not needs_roles and not boundary_signal and self._remaining_gap(now_ms):
                slot['gap_draft_basis'] = dict(turn_id=completed['turn_id'], start_ms=completed['start_ms'])
            if boundary:
                snapshot['discussion_boundary'] = dict(turn_id=boundary['turn_id'], kind=boundary['kind'])
            recap = self.cadence.slot.get('recap_refresh')
            if recap:
                snapshot['recap_to_build_on'] = dict(turn_id=recap['turn_id'],
                                                     draft_message=recap['draft_message'])
            if draft:
                snapshot['child_reply_draft'] = draft
                slot['child_reply_draft'] = dict(draft, state_version=snapshot['state_version'])
        self.attribution_ready=False
        self.pending = None
        if self.speaker_context:snapshot['speaker_hypotheses']=self.speaker_context()
        if self.fast_live:
            if needs_roles or boundary_signal:
                snapshot['live_ledger'] = True
                self.ledger_started_at = now_ms
                self.ledger_basis = basis
        self.active_meta=(snapshot['state_version'],now_ms)
        self.active_slot_id=self.cadence.slot['slot_id']
        if 'overtook_running_request' in self.cadence.slot.get('superseded_draft', {}):
            self.cadence.slot['overlap_replacement_version'] = snapshot['state_version']
        self.cadence.slot['dispatched_at_ms']=now_ms
        if priority_child:
            self.cadence.slot['child_priority'] = priority_child
        else:
            self.cadence.slot.pop('child_priority', None)
        self.cadence.slot.pop('wait_reason', None)
        self.cadence.slot.pop('blocked_reason', None)
        self.last_started_at_ms = now_ms
        self.last_completed_basis = basis
        if self.allow_overlap:
            self.active_turn_ids = frozenset(t['turn_id'] for t in snapshot['session_evidence']
                                             if t['speaker'] in ('PARENT', 'CHILD'))
        partial_final = (self.fast_live and not needs_roles and not boundary_signal and completed
                         and completed['transcript_status'] == 'FINAL' and completed['speaker'] == 'CHILD'
                         and self.partial_draft.last_turn == (completed['turn_id'], completed['speaker_id']))
        confirmed_fast = self.fast_live and not needs_roles and not boundary_signal and not partial_final
        view = self.fork_request() if partial_final or self.allow_overlap and self._draining_count() else None
        if partial_final:
            def final_still_allowed():
                with self.engine.lock:
                    return (not self.closed and not self.engine.closed and participation_active(state.controls)
                            and state.version == snapshot['state_version'])
            view.final_card_request = self.partial_draft.for_final(
                (completed['turn_id'], completed['speaker_id']), self._card_transport(view.provider, now_ms), final_still_allowed)
        if confirmed_fast:
            guard = (snapshot['session_id'], self.active_slot_id, evidence_revision, snapshot['controls'],
                     snapshot.get('family_context_version'), snapshot.get('discussion_boundary'),
                     snapshot.get('session_brief'))
            reasoner = view or self.engine.reasoner
            request = self.recent_null.for_slot(self._card_transport(reasoner.provider, now_ms).request, guard, now_ms)
            self.future = self.pool.submit(self.recent_null.prepare, request, self.engine.prepare_snapshot, snapshot, view)
        elif view is not None:
            self.future = self.pool.submit(self.engine.prepare_snapshot, snapshot, request_reasoner=view)
        else:
            self.future = self.pool.submit(self.engine.prepare_snapshot, snapshot)

    def _maybe_start_ledger(self, now_ms):
        if not self.ledger_pool or self.ledger_future or self.last_started_at_ms is None:
            return
        with self.engine.lock:
            state = self.engine.state
            controls = state.controls
            latest = state.latest_turn()
            if (not latest or not participation_active(controls)
                    or not reliable_turn(latest, soniox_trial=controls.get('soniox_native_confidence_trial', False))
                    or may_be_boundary(latest)):
                return
            basis = self._completed_basis(latest, state, self.engine.discussion_boundary)
            if basis == self.ledger_basis:
                return
            direct_question = (state.workspace_lookup_enabled and latest['speaker'] == 'CHILD'
                               and latest['text'].rstrip().endswith(('?', '？')))
            minimum_gap = EARLY_REQUEST_GAP_MS if direct_question else self.cadence.interval_ms
            if self.ledger_started_at is not None and now_ms - self.ledger_started_at < minimum_gap:
                return
            ledger = state.snapshot(now_ms)
            ledger.update(live_ledger=True, delivery_policy=self.cadence.policy())
            if self.engine.discussion_boundary:
                ledger['discussion_boundary'] = deepcopy(self.engine.discussion_boundary)
            if self.speaker_context:
                ledger['speaker_hypotheses'] = self.speaker_context()
            self.ledger_future = self.ledger_pool.submit(
                self.engine.prepare_snapshot, ledger, request_reasoner=self.fork_request())
            self.ledger_started_at = now_ms
            self.ledger_basis = basis

    def _expire_live_cards(self, now_ms):
        state = self.engine.state
        trial = state.controls.get('soniox_native_confidence_trial', False)
        children = [t for t in state.turns.values() if t['speaker'] == 'CHILD'
                    and reliable_turn(t, soniox_trial=trial)]
        for card in live_items(state):
            if card.get('rendered_at_ms') is None:
                continue
            basis = self._last_card_evidence(card['guidance'])
            if basis is None:
                continue
            later = sum(t['start_ms'] >= basis['end_ms'] and t['turn_id'] != basis['turn_id'] for t in children)
            if now_ms - basis['end_ms'] >= LIVE_CARD_AGE_MS or later >= LIVE_CARD_CHILD_TURNS:
                self._retire_resolved_references([dict(display_id=card['display_id'],
                    reason='LIVE_CARD_AGED', turn_id=basis['turn_id'])], now_ms)

    def _last_card_evidence(self, guidance):
        turns = self.engine.state.turns
        return max((turns[tid] for tid in guidance['evidence_turn_ids'] if tid in turns),
                   key=lambda turn: turn['end_ms'], default=None)

    def _retire_overtaken_basis(self, candidate, result, now_ms):
        guidance = candidate['reasoning'].get('guidance')
        if not guidance or not set(result.get('reason_codes', ())) & {
                'DISCUSSION_CHANGED_BEFORE_DELIVERY', 'DRAFT_PREMISE_CHANGED',
                'DISCUSSION_SCOPE_UNCONFIRMED', 'STALE_STATE_INVALIDATED'}:
            return
        basis = self._last_card_evidence(guidance)
        active = self.engine.state.active_card or {}
        prior = self._last_card_evidence(active['guidance']) if active.get('guidance') else None
        if basis and prior and prior['end_ms'] < basis['end_ms'] and active.get('stack_id'):
            self._retire_resolved_references([dict(display_id=active['display_id'],
                reason='NEWER_EVIDENCE_OVERTAKEN', turn_id=basis['turn_id'])], now_ms)

    def _child_draft_target(self, latest, completed, now_ms):
        state = self.engine.state
        if (not self.draft_during_child_turns or not self.opportunity_led or not state.stack_enabled
                or not getattr(self.engine.reasoner, 'prepare_while_speaking', False)
                or state.conversation_mode == 'PARENT_REFLECTION'
                or self.attribution_ready or not latest or not completed
                or latest['speaker'] != 'CHILD' or latest['transcript_status'] != 'PARTIAL'
                or not latest.get('speaker_id') or completed['speaker'] != 'PARENT'
                or not completed['text'].rstrip().endswith('?') or completed['end_ms'] > latest['start_ms']
                or not reliable_turn(completed, soniox_trial=state.controls.get('soniox_native_confidence_trial', False))
                or 'child_reply_draft' in self.cadence.slot or self._slot_refreshed(self.cadence.slot)
                or self.last_started_at_ms is not None and now_ms-self.last_started_at_ms < EARLY_REQUEST_GAP_MS):
            return None
        return dict(turn_id=latest['turn_id'], speaker_id=latest['speaker_id'], started_at_ms=now_ms)

    def _child_draft_state(self, candidate, now_ms):
        """Release only when the final contributes nothing the draft could preempt."""
        engine = self.engine
        state = engine.state
        draft = candidate['child_reply_draft']
        target = state.turns.get(draft['turn_id'])
        basis = candidate.get('reference_basis')
        reasoning = candidate['reasoning']
        if (candidate.get('error') or not basis or not target or target['speaker'] != 'CHILD'
                or target.get('speaker_id') != draft['speaker_id']
                or engine.discussion_changed(candidate) or not participation_active(state.controls)
                or now_ms-draft['started_at_ms'] > CHILD_DRAFT_WINDOW_MS
                or candidate['learning_revision'] != state.learning_revision):
            return 'INVALIDATED'
        if reasoning['safeguards']['participation_boundary_turn_ids']:
            # The existing boundary decision takes priority over educational advice.
            candidate.pop('child_reply_draft')
            return 'COMPATIBLE_FINAL'
        if not reasoning.get('guidance'):
            return 'NO_DRAFT'
        latest = state.latest_turn()
        if target['transcript_status'] == 'PARTIAL' and latest is target:
            return 'SPEAKING'
        parent_taking_floor = (latest and latest['transcript_status'] == 'PARTIAL'
                               and latest['speaker'] == 'PARENT' and latest['start_ms'] >= target['end_ms'])
        if (target['transcript_status'] != 'FINAL' or (latest is not target and not parent_taking_floor)
                or not reliable_turn(target, soniox_trial=state.controls.get('soniox_native_confidence_trial', False))):
            return 'NO_COMPATIBLE_FINAL'
        packet = self._scope_packet(candidate)
        prior_ids = {turn['turn_id'] for turn in basis['session_evidence']}
        if (not packet or [turn['turn_id'] for turn in packet['new_turns']] != [target['turn_id']]
                or any(t['turn_id'] != target['turn_id'] and t['transcript_status'] in ('FINAL', 'CORRECTED')
                       and t['turn_id'] not in prior_ids for t in state.turns.values())):
            return 'UNREVIEWED_SPEECH'
        if not _UNSURE_REPLY.fullmatch(cue_words(target['text'])):
            return 'CHILD_ADDED_OR_CHANGED_IDEA'
        if (reasoning.get('knowledge_request') or reasoning['safeguards']['requires_verified_knowledge']
                or candidate.get('speaker_assignments') or candidate.get('stack_updates')
                or (state.active_card or {}).get('delivery_status') == 'ISSUED'):
            return 'NOT_A_STANDALONE_DRAFT'
        from .ede.delivery_timing import origin
        timing = origin(state.events, dict(latest_turn=target, state_version=state.version))
        if timing:
            timing['child_draft_started_at_ms'] = draft['started_at_ms']
            candidate['delivery_origin'] = timing
        candidate['scope_checked_through'] = packet['new_turns']
        candidate['delivery_scope'] = dict(status='LOCAL_CHILD_REPLY_CONFIRMED', applied_at_ms=now_ms)
        return 'COMPATIBLE_FINAL'

    def _supersede_contradicted_child_draft(self, now_ms):
        """Use the existing single replacement when a substantive reply arrives first."""
        slot = self.cadence.slot
        draft = slot.get('child_reply_draft')
        if (not draft or not self.allow_overlap or not self.future or self.future.done()
                or self.active_meta[0] != draft['state_version']
                or self._slot_refreshed(slot) or self._draining_count()):
            return
        with self.engine.lock:
            state = self.engine.state
            turn = state.turns.get(draft['turn_id'])
            if (not turn or turn['transcript_status'] != 'FINAL' or turn['speaker'] != 'CHILD'
                    or turn.get('speaker_id') != draft['speaker_id']
                    or not reliable_turn(turn, soniox_trial=state.controls.get('soniox_native_confidence_trial', False))
                    or _UNSURE_REPLY.fullmatch(cue_words(turn['text']))):
                return
            slot['child_draft_outcome'] = 'CHILD_ADDED_OR_CHANGED_IDEA'
            slot['superseded_draft'] = dict(turn_id=turn['turn_id'], discarded_at_ms=now_ms,
                draft_state_version=draft['state_version'], overtook_running_request=True)
            self._detach(self.future)
            self.future = None
            self.ready_candidate = None

    def _wait_for_endpoint_batch(self, latest, now_ms):
        """Coalesce a short open ASR turn, without delaying a long utterance.

        The window starts once and never slides with incoming partial tokens.
        A recent endpoint during role inference can share the same bounded
        handoff, including providers that emit short finals without a preview.
        A final/correction is read from current state at dispatch. Unfinished
        words never become evidence; the role-inference request is not delayed.
        """
        short = bool(latest and latest['transcript_status'] == 'PARTIAL' and
                     0 <= latest['end_ms']-latest['start_ms'] <= SHORT_OPEN_TURN_MS)
        handoff = False
        if self.attribution_ready and latest and latest['transcript_status'] in ('FINAL', 'CORRECTED'):
            received = next((event.get('received_at_ms') for event in reversed(self.engine.state.events)
                             if event.get('turn_id') == latest['turn_id'] and
                             event.get('event_type') in ('TRANSCRIPT_FINAL', 'TRANSCRIPT_CORRECTED')), None)
            handoff = type(received) is int and 0 <= now_ms-received <= RECENT_ENDPOINT_MS
        if (short or handoff) and self.endpoint_batch is None:
            until = now_ms + ENDPOINT_BATCH_MS
            if not self.opportunity_led:
                until = min(until, self.cadence.deadline)
            self.endpoint_batch = dict(turn_id=latest['turn_id'], started_at_ms=now_ms,
                                       until_ms=until, kind='ROLE_HANDOFF' if handoff else 'SHORT_OPEN_TURN')
            self.cadence.slot.setdefault('endpoint_batches', []).append(self.endpoint_batch)
        batch = self.endpoint_batch
        if batch is None:
            return False
        waiting = short or (batch['kind'] == 'ROLE_HANDOFF' and latest and
                           latest['turn_id'] == batch['turn_id'] and
                           latest['transcript_status'] in ('FINAL', 'CORRECTED'))
        if waiting and now_ms < batch['until_ms']:
            return True
        batch.update(released_at_ms=now_ms,
                     release='FINAL_OR_LONGER_PREFIX' if not waiting else 'BOUNDED_TIMEOUT')
        self.endpoint_batch = None
        return False

    @staticmethod
    def _completed_basis(turn, state, boundary):
        return (turn['turn_id'], turn['transcript_version'], turn['speaker'],
                len(state.invalidations), state.knowledge_context, state.family_context_version, boundary)

    def _only_parent_backchannels(self, snapshot, basis, targets):
        """Keep listening cues in the transcript without purchasing a second judgment."""
        latest = snapshot['latest_turn']
        if (not self.active_meta or not self.last_completed_basis or
                self.last_completed_basis[3:] != basis[3:] or latest['speaker'] != 'PARENT'):
            return False
        state = self.engine.state
        new_parent_ids = set()
        for event in reversed(state.events):
            if event['state_version'] <= self.active_meta[0]:
                break
            kind = event.get('event_type', 'TRANSCRIPT_FINAL')
            if kind == 'TRANSCRIPT_PARTIAL':
                continue
            if kind != 'TRANSCRIPT_FINAL':
                return False
            turn = state.turns[event['turn_id']]
            if (turn['speaker'] != 'PARENT' or
                    not reliable_turn(turn, soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial', False))):
                return False
            new_parent_ids.add(turn['turn_id'])
        if not new_parent_ids or pending_learning_followup(snapshot):
            return False
        preceding = None
        for turn in snapshot['session_evidence']:
            if turn['turn_id'] in new_parent_ids and not parent_backchannel(
                    turn, preceding, targets, allow_spelled=True):
                return False
            preceding = turn
        return True

    def _priority_child(self, finals, latest, targets):
        """Find a fresh request for help or revision, even across parental backchannels."""
        trial = self.engine.state.controls.get('soniox_native_confidence_trial', False)
        if latest['speaker'] == 'PARENT' and parent_backchannel(
                latest, latest, targets, allow_spelled=True):
            ordered = sorted(finals, key=lambda turn: turn['start_ms'])
        else:
            ordered = [latest]
        for index in range(len(ordered) - 1, -1, -1):
            turn = ordered[index]
            if not reliable_turn(turn, soniox_trial=trial):
                return None
            if index and parent_backchannel(turn, ordered[index-1], targets, allow_spelled=True):
                continue
            turn_id = turn['turn_id']
            if (turn['speaker'] != 'CHILD' or
                    self.last_completed_basis and self.last_completed_basis[0] == turn_id):
                return None
            signal = child_signal(turn['text'])
            if signal is None and revision_words(turn['text']):
                signal = 'REVISION'
            if signal not in ('HELP_REQUEST', 'REVISION'):
                return None
            if not self.active_meta:
                return signal
            for event in reversed(self.engine.state.events):
                if event['state_version'] <= self.active_meta[0]:
                    break
                if event.get('turn_id') == turn_id:
                    return signal
            return None
        return None

    def _parent_question_in_progress(self, candidate, now_ms):
        # Pause only a new ordinary model question. Keep the existing stack, direct
        # help, participation, factual material and normal validity checks active.
        if (not self.fast_live or candidate.get('error') or not candidate.get('fast_draft')
                or candidate.get('card_kind') not in ('ELICIT', 'COUNTEREXAMPLE')):
            return False
        state = self.engine.state
        turn = state.latest_turn()
        if (not turn or turn['transcript_status'] != 'PARTIAL' or turn['speaker'] != 'PARENT'
                or turn.get('source') != 'SONIOX_STT_RT_V6' or not turn.get('speaker_id')
                or not 0 <= now_ms - turn['end_ms'] <= PARENT_QUESTION_FRESH_MS):
            return False
        words = turn['text'].strip()
        if not (words.endswith(('?', '？')) or _PARENT_INTERROGATIVE.match(words)):
            return False
        # Diarization identifies a voice. Require an earlier confirmed role for that voice.
        previous = next((t for t in state.dialogue_turns(reverse=True)
                         if t.get('speaker_id') == turn['speaker_id']
                         and t['transcript_status'] in ('FINAL', 'CORRECTED')), None)
        return bool(previous and previous['speaker'] == 'PARENT' and reliable_turn(
            previous, soniox_trial=state.controls.get('soniox_native_confidence_trial', False)))

    def _ready_opportunity(self, candidate, now_ms):
        if not self.opportunity_led:
            return False
        reasoning = candidate['reasoning']
        guidance = reasoning.get('guidance')
        if not guidance or reasoning['safeguards']['participation_boundary_turn_ids']:
            return True  # Record waits, lookup needs, failures and boundaries promptly.
        active = self.engine.state.active_card
        if active and (active.get('delivery_status') == 'ISSUED' or
                       now_ms - active.get('issued_at_ms', 0) < PREPARED_MIN_GAP_MS):
            return False
        if self.fast_live and candidate.get('card_kind'):
            return True
        plan = (reasoning.get('learning_update') or {}).get('plan') or {}
        basis = candidate.get('reference_basis') or {}
        if not plan.get('intended_child_action') and not answers_prepared_lookup(reasoning, basis):
            return False
        child_ids = set(plan.get('evidence_turn_ids', ())) & set(guidance.get('evidence_turn_ids', ()))
        return any(turn['speaker'] == 'CHILD' and turn['turn_id'] in child_ids
                   for turn in basis.get('session_evidence', ()))

    def _show_prepared(self, now_ms):
        if not self.prepared_investigations and not self.fast_live:
            return False
        with self.engine.lock:
            state = self.engine.state
            latest = state.latest_turn()
            if (self.engine.closed or not participation_active(state.controls) or
                    getattr(self.engine.reasoner, 'contract', '') != 'guidance.v1.5' or
                    not latest or latest['speaker'] != 'CHILD' or
                    self.fast_live and (now_ms < latest['end_ms'] or state.controls['child_is_speaking']) or
                    not reliable_turn(latest, soniox_trial=state.controls.get('soniox_native_confidence_trial', False))):
                return False
            signature = (latest['turn_id'], latest['transcript_version'],
                         None if self.fast_live else state.version)
            if signature == self.prepared_checked_version:
                return False
            active = state.active_card
            from .ede.prepared_cards import choose_stuck_help
            stuck = choose_stuck_help(latest, state) if self.fast_live else None
            snapshot = state.snapshot(now_ms)
            evidence = [t for t in snapshot['session_evidence'] if reliable_turn(t,
                soniox_trial=state.controls.get('soniox_native_confidence_trial', False))]
            immediate = immediate_move(snapshot, latest, evidence) if self.fast_live else None
            if self.engine.discussion_boundary and not (stuck or immediate):
                return False
            if (immediate and immediate[0] == 'CLOSE'):
                from .ede.guidance_stack import clear_items
                clear_items(state, 'CHILD_STOPPED_ACTIVITY', now_ms)
                snapshot = state.snapshot(now_ms)
            elif ((active and active.get('delivery_status') == 'ISSUED') or
                    (self.ready_candidate and self.ready_candidate['reasoning']['safeguards']['participation_boundary_turn_ids'])):
                return False
            answers_child_now = stuck or (immediate and immediate[0] in ('CLOSE', 'NOTICE', 'DEFINE'))
            if not answers_child_now and self._remaining_gap(now_ms):
                # An ordinary follow-up still gives the parent time to read.
                if immediate:
                    self.cadence.slot['local_hold_version'] = state.version
                return False
            self.prepared_checked_version = signature
            draft = self.speech_preparation
            self.speech_preparation = None
            if (draft and (latest['transcript_status'] != 'FINAL' or not self._same_preparation_turn(latest, draft))):
                draft = None
            finals = (turn for turn in state.dialogue_turns() if turn['transcript_status'] in ('FINAL', 'CORRECTED'))
            option = stuck
            if immediate:
                kind, words, ids = immediate
                option = dict(id=None, move=words, distinction=words, kind=kind, evidence_turn_ids=ids)
            index_work = self.prepared_index_work
            available_index = index_work.result() if index_work and index_work.done() and not index_work.cancelled() else None
            option = option or choose_investigation(dict(latest_turn=latest, controls=state.controls, now_ms=now_ms,
                session_evidence=sorted(finals, key=lambda turn: turn['start_ms'])[-6:],
                display_history=state.display_history), self.prepared_investigations,
                prepared=draft['option'] if draft else None,
                semantic_index=available_index)
            if option is None:
                return False
            snapshot['delivery_policy'] = self.cadence.policy()
            candidate = self.engine.prepared_session_candidate(snapshot, option)
            if draft and option['id'] == draft['option']['id'] and candidate['delivery_origin']:
                candidate['delivery_origin']['speech_prepared_at_ms'] = draft['prepared_at_ms']
            result = self.engine.commit(candidate, now_ms)
            if not result.get('issued'):
                return False
            self.partial_draft.discard(latest['turn_id'])
            if self.opportunity_led:
                self.last_completed_basis = self._completed_basis(latest, state, self.engine.discussion_boundary)
            self.attribution_ready = False
            self._record_draft(self.cadence.slot, self.ready_candidate, 'SUPERSEDED_BY_PREPARED_MOVE', now_ms)
            self.ready_candidate = None
            self._track_active_scope(dict(display_id=result['display_id'],
                                          baseline=snapshot['latest_turn']['turn_id'], checked_turns=None))
            self.cadence.finish(result, now_ms)
            self.cadence.rendered(state.display_history)
            return True

    @staticmethod
    def _slot_refreshed(slot):
        return bool(slot.get('superseded_draft') or slot.get('recap_refresh'))

    def _track_active_scope(self, scope):
        self.active_scope = scope
        if self.engine.state.stack_enabled:
            active_ids = {card['display_id'] for card in live_items(self.engine.state)}
            self.stack_scopes = {did: prior for did, prior in self.stack_scopes.items() if did in active_ids}
            self.stack_scopes[scope['display_id']] = scope

    def _scope_packet(self, candidate):
        engine = self.engine
        if not hasattr(engine.reasoner, 'check_discussion_scope'):
            return None
        active = engine.state.active_card or {}
        active_message = ((active.get('guidance') or {}).get('message')
                          if active.get('scheduled_talking_point') or active.get('opening_material') else None)
        candidate_message = None
        if candidate is None:
            if engine.state.stack_enabled and active.get('display_id') != (self.active_scope or {}).get('display_id'):
                self.active_scope = self.stack_scopes.get(active.get('display_id'))
            if not active_message or active.get('display_id') != (self.active_scope or {}).get('display_id'):
                return None
            baseline = self.active_scope['baseline']
        else:
            basis = candidate.get('reference_basis')
            if (not basis or candidate.get('error') or engine.discussion_changed(candidate) or
                    candidate['learning_revision'] != engine.state.learning_revision):
                return None
            baseline = (candidate.get('fast_draft') or {}).get('scope_anchor_turn_id') or basis['latest_turn']['turn_id']
            reasoning = candidate['reasoning']
            candidate_message = (reasoning.get('guidance') or {}).get('message')
            if self.opportunity_led and not candidate_message and not reasoning.get('retire_display_id'):
                return None
            if (reasoning['safeguards']['participation_boundary_turn_ids'] or
                    not (candidate_message or active_message)):
                return None
        # This bounded turn projection is sufficient for the scope-only check.
        state = engine.state
        snapshot = dict(state_version=state.version, controls=state.controls,
            active_topic=state.topic, session_brief=state.session_brief,
            session_evidence=sorted(state.dialogue_turns(), key=lambda turn: turn['start_ms']))
        boundary = engine.discussion_boundary or {}
        packet = scope_packet(snapshot, baseline, boundary_turn_id=boundary.get('turn_id'),
                              candidate_message=candidate_message, active_message=active_message,
                              from_plan=candidate is None and active.get('opening_material', False))
        if packet and state.stack_enabled:
            packet['focus_scope_checks'] = True
        if packet and state.stack_enabled and active_message and active.get('stack_id'):
            packet['displayed_reference_id'] = active['display_id']
            with_displayed_references(packet, snapshot, state.events, live_items(state))
        return packet

    def check_active_presentation(self, now_ms):
        """Check new completed speech even when there is no successor to release."""
        packet = self._scope_packet(None)
        if not packet or not needs_scope_judgment(packet, self.active_scope['checked_turns']):
            return True
        # A successful release check also covers the short trip to paint/ACK.
        # Do not make a newly issued passive reference chase each extra turn.
        # After render, the existing background check judges the unseen tail.
        if (self.engine.state.active_card.get('delivery_status') == 'ISSUED'
                and self._recent_scope_confirmation(self.active_scope.get('confirmation'), packet, now_ms)):
            return True
        # A draft already checking this newer speech has first use of the
        # worker. A draft prepared afterward cannot judge the old card's scope
        # from its own suffix, so allow the active card to be checked separately.
        pending = self.ready_candidate
        draft_packet = self._scope_packet(pending) if pending else None
        if not draft_packet or not needs_scope_judgment(draft_packet, pending.get('scope_checked_through')):
            self._start_active_scope(now_ms, packet)
        return self.engine.state.active_card.get('delivery_status') not in ('ISSUED', 'BUFFERED')

    def _buffered_scope_packet(self, row):
        state = self.engine.state
        baseline = row.get('paint_checked_through') or row.get('paint_basis_turn_id')
        boundary = self.engine.discussion_boundary or {}
        snapshot = dict(state_version=state.version, controls=state.controls,
            active_topic=state.topic, session_brief=state.session_brief,
            session_evidence=sorted(state.dialogue_turns(), key=lambda turn: turn['start_ms']))
        return scope_packet(snapshot, baseline, boundary_turn_id=boundary.get('turn_id'),
                            active_message=row['guidance']['message'], from_plan=row.get('opening_material', False))

    def buffered_point_current(self, row):
        """Reuse the existing scope review; an older held point cannot borrow a newer point's verdict."""
        if not self.cadence or not hasattr(self.engine.reasoner, 'check_discussion_scope'):
            return True
        if not row.get('opening_material') and row.get('paint_basis_turn_id') not in self.engine.state.turns:
            return False
        packet = self._buffered_scope_packet(row)
        return not packet or not needs_scope_judgment({**packet, 'focus_scope_checks': True})

    def _start_active_scope(self, now_ms, packet):
        slot = self.cadence.slot
        if not slot or (self.future and not self.fast_live) or self.scope_probe or self.allow_overlap and self._draining_count() >= 2:
            return False
        card = self.engine.state.active_card or {}
        checks = slot.get('scope_checks', [])
        # Normally reserve the second check for a pending issue or draft.
        # A fresh, announced question can use it to reassess a visible card.
        limit = MAX_SCOPE_CHECKS_PER_SLOT if card.get('delivery_status') == 'ISSUED' else 1
        if len(checks) == 1 and card.get('delivery_status') == 'RENDER_CONFIRMED':
            triggers = scope_triggers(packet, self.active_scope['checked_turns'])
            if 'ANNOUNCED_QUESTION' in triggers.values():
                limit = MAX_SCOPE_CHECKS_PER_SLOT
        if len(checks) >= limit or any(check.get('error') for check in checks):
            return False
        self._start_scope(None, packet, now_ms, self.active_scope['checked_turns'], display_id=card['display_id'])
        return True

    def _scope_pending(self, candidate, now_ms):
        if candidate.get('error'):
            return False  # A terminal rejection already exists; keep its specific reason.
        packet = self._scope_packet(candidate)
        checked = candidate.get('scope_checked_through')
        draft = candidate.get('fast_draft') or {}
        followup = candidate.get('gap_followup_id') or (
            draft.get('latest_child_turn_id') if draft.get('scope_anchor_turn_id') else None)
        if followup and (not packet or followup not in {t['turn_id'] for t in packet['new_turns']}):
            candidate['error'] = 'DISCUSSION_SCOPE_UNCONFIRMED'
            return False
        require_check = bool(followup and followup not in {t['turn_id'] for t in checked or []})
        if self.fast_live and candidate.get('card_kind'):
            guidance = candidate['reasoning']['guidance']
            basis = self._last_card_evidence(guidance)
            if basis and now_ms - basis['end_ms'] >= LIVE_CARD_AGE_MS:
                candidate['error'] = 'CANDIDATE_EXPIRED'
                return False
            if candidate['card_kind'] == 'FACT' and basis and sum(
                    t['transcript_status'] in ('FINAL', 'CORRECTED') and t['start_ms'] >= basis['end_ms']
                    and t['turn_id'] != basis['turn_id'] for t in self.engine.state.turns.values()) > 3:
                candidate['error'] = 'FACT_MOVED_TO_BACKGROUND'
                return False
            recent = sorted((t for t in self.engine.state.turns.values() if reliable_turn(
                t, soniox_trial=self.engine.state.controls.get('soniox_native_confidence_trial', False))),
                key=lambda turn:turn['start_ms'])[-2:]
            recent_ids = {turn['turn_id'] for turn in recent}
            if (not require_check and set(guidance['evidence_turn_ids']) <= recent_ids
                    and (not packet or not needs_scope_judgment(packet, checked))
                    and (not self.scope_probe or self.scope_probe.get('display_id'))):
                candidate['delivery_scope'] = dict(status='SKIPPED_RECENT_INTACT_EVIDENCE')
                return False
        if self.scope_probe:
            return True
        if not require_check and (not packet or not needs_scope_judgment(packet, checked)):
            candidate.setdefault('delivery_scope', dict(status=(
                'SKIPPED_CONTINUATION' if packet else 'NO_NEW_ELIGIBLE_EVIDENCE')))
            return False
        confirmation = candidate.get('scope_confirmation')
        if not require_check and self._recent_scope_confirmation(confirmation, packet, now_ms):
            # This grants bounded delivery, not a semantic verdict on the new
            # tail. Preserve the exact checked prefix for later diagnosis.
            candidate['scope_delivery'] = dict(
                confirmed_at_ms=confirmation['checked_at_ms'],
                expires_at_ms=confirmation['checked_at_ms']+SCOPE_RELEASE_MS,
                reviewed_turn_ids=[t['turn_id'] for t in confirmation['new_turns']],
                unreviewed_turn_ids=[t['turn_id'] for t in packet['new_turns'][len(confirmation['new_turns']):]],
                interpretation='SOURCE_INTACT_REFERENCE_WITH_UNREVIEWED_APPEND_ONLY_SPEECH')
            return False
        slot = self.cadence.slot
        checks = slot.setdefault('scope_checks', [])
        if len(checks) >= MAX_SCOPE_CHECKS_PER_SLOT or any(
                check.get('error') and not check.get('display_id') for check in checks):
            if now_ms < self.cadence.deadline:
                return True
            candidate['error'] = 'DISCUSSION_SCOPE_UNCONFIRMED'
            return False
        if self.allow_overlap and self._draining_count() >= 2:
            return True
        self._start_scope(candidate, packet, now_ms, checked)
        return True

    @staticmethod
    def _recent_scope_confirmation(confirmation, packet, now_ms):
        """A non-renewing delivery window; never infer what unseen speech means.

        The Engine independently checks source corrections, speaker changes,
        participation, context versions, active target and explicit boundaries.
        """
        return bool(confirmation and 0 <= now_ms-confirmation['checked_at_ms'] <= SCOPE_RELEASE_MS
            and not packet.get('focus_scope_checks') and scope_evidence_intact(confirmation, packet))

    def _start_scope(self, candidate, packet, now_ms, checked=None, *, display_id=None):
        slot = self.cadence.slot
        check = dict(started_at_ms=now_ms, new_turn_ids=[turn['turn_id'] for turn in packet['new_turns']])
        check['triggers'] = scope_triggers(packet, checked)
        if display_id and (self.engine.state.active_card or {}).get('opening_material'):
            # Earlier confirmed speech can support a point's retirement, but cannot
            # become the onset of a newly inferred global pivot after it was checked.
            turns = packet['new_turns']
            unseen = turns[len(checked):] if checked and turns[:len(checked)] == checked else ()
            packet = {**packet, 'opening_pivot_turn_ids': [turn['turn_id'] for turn in unseen]}
        if display_id:
            check['display_id'] = display_id
        elif candidate and candidate.get('work_timing'):
            check['work_id'] = candidate['work_timing']['work_id']
        slot.setdefault('scope_checks', []).append(check)
        view = self.fork_request() if self.allow_overlap and (self.fast_live or self._draining_count()) else None
        timing = {}
        self.scope_probe = dict(candidate=candidate, slot=slot, audit=check, packet=packet,
            display_id=display_id, timing=timing,
            future=self.pool.submit(self._check_scope, candidate, packet, display_id, view, timing))

    def _check_scope(self, candidate, packet, display_id, view=None, timing=None):
        # Reuse the Reasoner's transport, worker and paid budget. Recheck the
        # session at dispatch, as with normal generation.
        engine = self.engine
        with (view._execution_lock if view is not None else engine.reasoner_lock):
            with engine.lock:
                if engine.closed or not participation_active(engine.state.controls):
                    raise ValueError('DISCUSSION_SCOPE_SESSION_INACTIVE')
                if display_id and display_id != (engine.state.active_card or {}).get('display_id'):
                    raise ValueError('DISCUSSION_SCOPE_CARD_CHANGED_BEFORE_DISPATCH')
                latest = self._scope_packet(candidate)
                if (not scope_evidence_intact(packet, latest)
                        or latest.get('displayed_reference_id') != packet.get('displayed_reference_id')):
                    raise ValueError('DISCUSSION_SCOPE_EVIDENCE_CHANGED_BEFORE_DISPATCH')
            if timing is not None and engine.session_clock:
                timing['check_started_at_ms'] = engine.session_clock()
            try:
                with measure_session(engine.state.session_id):
                    result = (view or engine.reasoner).check_discussion_scope(packet)
                validate_scope(result, packet)
                return result
            finally:
                if timing is not None and engine.session_clock:
                    timing['check_completed_at_ms'] = engine.session_clock()

    def _finish_scope_probe(self, now_ms, active):
        probe = self.scope_probe
        if not probe or not probe['future'].done():
            return
        self.scope_probe = None
        audit = probe['audit']
        audit['finished_at_ms'] = now_ms
        audit.update(probe['timing'])
        candidate = probe['candidate']
        if candidate is not None and 'check_completed_at_ms' in probe['timing']:
            candidate.setdefault('scope_attempts', []).append(dict(probe['timing']))
        display_id = probe['display_id']
        target_is_current = (display_id == (self.engine.state.active_card or {}).get('display_id')
                             if display_id else candidate is self.ready_candidate)
        if not active or probe['slot'] is not self.cadence.slot or not target_is_current:
            audit['status'] = 'SUPERSEDED'
            return
        packet = probe['packet']
        current = self._scope_packet(candidate)
        if (not scope_evidence_intact(packet, current) or current['active_message'] != packet['active_message']
                or current.get('displayed_reference_id') != packet.get('displayed_reference_id')):
            audit['status'] = 'EVIDENCE_CHANGED'
            return
        try:
            result = probe['future'].result()
        except Exception as exc:
            audit['error'] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            return
        changed, recap = result['changed_at_turn_id'], result['recap_turn_id']
        premise = result.get('draft_premise_changed_at_turn_id')
        resolved = [dict(item, reason=reason) for key, reason in (
            ('resolved_displayed', 'ANSWERED'), ('outdated_displayed', 'PREMISE_CHANGED'))
                    for item in result.get(key, [])]
        if (not changed and 'resolved_displayed' in result and 'outdated_displayed' in result
                and self.engine.state.stack_enabled):
            # The existing review received these specific wordings and their subsequent turns.
            # Mark only the unchanged/unresolved ones. Newer speech is still checked at release.
            references = {ref['display_id']: ref for ref in packet.get('displayed_references', [])}
            retired = {item['display_id'] for item in resolved}
            for row in live_items(self.engine.state):
                ref = references.get(row['display_id'])
                if (ref and row.get('buffered_while_hidden') and row['display_id'] not in retired
                        and ref['message'] == row['guidance']['message']):
                    row_packet = self._buffered_scope_packet(row)
                    if row_packet:
                        # A limited scope packet may omit part of a long absence.
                        # Advance past the continuous prefix that this review actually saw.
                        covered = set(ref['answer_turn_ids'])
                        for turn in row_packet['new_turns']:
                            if turn['turn_id'] not in covered:
                                break
                            row['paint_checked_through'] = turn['turn_id']
        audit.update(changed_at_turn_id=changed, recap_turn_id=recap)
        if premise:
            audit['draft_premise_changed_at_turn_id'] = premise
        if resolved:
            audit['resolved_displayed'] = resolved
            audit['applied_retirements'] = 0
            confirmed = self._current_resolutions(packet, current, resolved)
            if confirmed:
                opening = {ref['display_id'] for ref in packet.get('displayed_references', [])
                           if ref.get('prepared_starting_point')}
                if candidate is None or recap or premise:
                    immediate, deferred = confirmed, []
                else:
                    # Opening materials can leave independently of the next draft.
                    immediate = [item for item in confirmed if item['display_id'] in opening]
                    deferred = [item for item in confirmed if item['display_id'] not in opening]
                audit['applied_retirements'] = self._retire_resolved_references(immediate, now_ms)
                if deferred:
                    candidate['answered_references'] = dict(packet=packet, items=deferred, scope_audit=audit)
                if removed_active := next((item for item in immediate if item['display_id'] == display_id), None):
                    audit['status'] = removed_active['reason']
                    return
        if (changed or recap or premise) and needs_scope_judgment(current, packet['new_turns']):
            # Later speech can clarify a pivot or revise an already proposed test.
            audit['status'] = 'OVERTAKEN'
            return
        if changed:
            audit['status'] = 'CHANGED'
            previous_boundary = self.engine.discussion_boundary
            self.engine.confirm_discussion_change(changed, now_ms)
            audit['applied_boundary'] = previous_boundary != self.engine.discussion_boundary
            if (display_id and self.ready_candidate
                    and self.ready_candidate.get('active_display_id') == display_id
                    and self.engine.state.active_card is None and not self._slot_refreshed(probe['slot'])):
                probe['slot']['superseded_draft'] = dict(self.engine.discussion_boundary,
                    discarded_at_ms=now_ms, draft_state_version=self.ready_candidate['snapshot_version'])
                self._record_draft(probe['slot'], self.ready_candidate, 'DISCUSSION_CHANGED', now_ms)
                self.ready_candidate = None
        elif premise:
            self._reuse_draft_scope_for_display(candidate, packet)
            audit['status'] = 'PREMISE_CHANGED'
            slot = probe['slot']
            if self._slot_refreshed(slot):
                candidate['error'] = 'DRAFT_PREMISE_CHANGED'
            else:
                slot['superseded_draft'] = dict(turn_id=premise, kind='DRAFT_PREMISE_CHANGED',
                    discarded_at_ms=now_ms, draft_state_version=candidate['snapshot_version'])
                self._record_draft(slot, candidate, 'DRAFT_PREMISE_CHANGED', now_ms)
                self.ready_candidate = None
        elif recap:
            self._reuse_draft_scope_for_display(candidate, packet)
            audit['status'] = 'RECAP'
            slot = probe['slot']
            if self._slot_refreshed(slot):
                candidate['error'] = 'SUGGESTION_ALREADY_PROPOSED'
            else:
                slot['recap_refresh'] = dict(turn_id=recap, discarded_at_ms=now_ms,
                    draft_state_version=candidate['snapshot_version'], draft_message=packet['candidate_message'])
                self._record_draft(slot, candidate, 'SUGGESTION_ALREADY_PROPOSED', now_ms)
                self.ready_candidate = None
        else:
            audit['status'] = 'SAME'
            confirmation = dict(checked_at_ms=now_ms,
                inquiry_context=packet.get('inquiry_context'),
                previous_turns=packet['previous_turns'], new_turns=packet['new_turns'])
            if display_id:
                self.active_scope['checked_turns'] = packet['new_turns']
                self.active_scope['confirmation'] = confirmation
            else:
                candidate['scope_checked_through'] = packet['new_turns']
                candidate['scope_confirmation'] = confirmation
                candidate['delivery_scope'] = dict(status='CONFIRMED', applied_at_ms=now_ms,
                                                   **probe['timing'])
                self._reuse_draft_scope_for_display(candidate, packet)

    @staticmethod
    def _current_resolutions(packet, current, resolved):
        if not scope_evidence_intact(packet, current) or needs_scope_judgment(current, packet['new_turns']):
            return []
        original_cards = {card['display_id']: card for card in packet.get('displayed_references', [])}
        cards = {card['display_id']: card for card in current.get('displayed_references', [])}
        original_turns = {turn['turn_id']: turn for turn in packet['new_turns'] + packet.get('earlier_answer_turns', [])}
        turns = {turn['turn_id']: turn for turn in current['new_turns'] + current.get('earlier_answer_turns', [])}
        return [item for item in resolved if item['display_id'] in cards
                and cards[item['display_id']]['message'] == original_cards[item['display_id']]['message']
                and item['turn_id'] in cards[item['display_id']]['answer_turn_ids']
                and (item['reason'] != 'PREMISE_CHANGED'
                     or item['turn_id'] in original_cards[item['display_id']].get(
                         'new_premise_turn_ids', original_cards[item['display_id']]['answer_turn_ids']))
                and turns[item['turn_id']] == original_turns[item['turn_id']]]

    def _retire_resolved_references(self, resolved, now_ms):
        previous_events = len(self.engine.state.presentation_events)
        for item in resolved:
            display_id = item['display_id']
            remove_items(self.engine.state, [display_id], item['reason'], now_ms, evidence=[item['turn_id']])
            self.stack_scopes.pop(display_id, None)
            if (self.active_scope or {}).get('display_id') == display_id:
                self.active_scope = None
        return len(self.engine.state.presentation_events) - previous_events

    def _reuse_draft_scope_for_display(self, candidate, packet):
        """The verdict on the same family's inquiry also applies to the visible
        point. Only consume the exact checked interval with no substantive gap.
        A different draft still needs its own recap decision.
        """
        active = self.active_scope
        if not active or candidate.get('active_display_id') != active['display_id']:
            return
        current = self._scope_packet(None)
        if not current or current['active_message'] != packet['active_message']:
            return
        turns, reviewed = current['new_turns'], packet['new_turns']
        start = next((index for index, turn in enumerate(turns) if turn == reviewed[0]), None)
        if start is None or turns[start:start + len(reviewed)] != reviewed:
            return
        checked = active['checked_turns'] or []
        end = start + len(reviewed)
        if len(checked) >= end or turns[:len(checked)] != checked:
            return
        if start > len(checked) and needs_scope_judgment({**current, 'new_turns': turns[:start]}, checked):
            return
        active['checked_turns'] = turns[:end]

    def discard_context_work(self):
        """Detach obsolete work after an explicit source edit/deletion.

        A running provider request may finish, but its result must not be
        committed or checkpointed with content the family just removed.
        Keep the executor, cadence and Governor's exposure history intact.
        """
        if self.recent_null:
            self.recent_null.clear()
        with self.engine.lock:
            self.routine_revision += 1
            self.next_routine_ms = 0
        self._detach(self.future)
        if self.ledger_future:
            self.ledger_started_at = None
            if self.ledger_future.cancel():
                self.ledger_future = None
            else:
                self.ledger_discarded = True
        if self.scope_probe:self._detach(self.scope_probe['future'])
        self.active_turn_ids = frozenset()
        self.future=None;self.scope_probe=None;self.ready_candidate=None
        self.pending=None;self.pending_since_ms=None;self.endpoint_batch=None
        self.active_scope=None;self.active_meta=None;self.active_slot_id=None
        self.stack_scopes.clear()
        self.last_submitted_version=None;self.last_completed_basis=None;self.gated_version=None
        self.speech_preparation=None;self.prepared_checked_version=None
        if self.cadence:
            for slot in self.cadence.slots:
                slot.pop('recap_refresh',None)
                slot.pop('superseded_draft',None)
                slot.pop('overlap_replacement_version',None)
                slot.pop('dispatch_waits',None)
                slot.pop('last_undispatched_candidate',None)
                slot.pop('fast_draft_outcomes', None)
        self.partial_draft.discard()
        self.refresh_prepared_investigations()

    def close(self):
        if self.recent_null:
            self.recent_null.clear()
        if getattr(self, 'prepared_index_pool', None):
            self.prepared_index_pool.shutdown(wait=False, cancel_futures=True)
            self.prepared_index_work = None
        self.partial_draft.discard()
        self.closed = True
        self.engine.close()
        self.pending = None
        self.endpoint_batch = None
        self.speech_preparation = None
        self.ready_candidate=None
        if self.future:
            self.future.cancel()
        self.future = None
        if self.scope_probe:
            self.scope_probe['future'].cancel()
            self.scope_probe = None
        self.pool.shutdown(wait=False, cancel_futures=True)
        if self.ledger_pool:
            self.ledger_pool.shutdown(wait=False, cancel_futures=True)
            self.ledger_future = None
