"""append-only 이벤트 원본과 정정 가능한 세션 상태. 디스크에는 자동 저장하지 않는다."""
from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass, field
from time import monotonic_ns
import re
from .parent_voice import build_parent_voice
from ..guided_events import parent_memory_command


def normalize(text):
    return re.sub(r"[^\w가-힣]", "", text.lower())


def participation_active(controls):
    """Whether ordinary coaching work may continue under the session controls."""
    return bool(controls.get('consent_active') and not controls.get('paused')
                and not controls.get('safety_event') and not controls.get('child_wants_stop'))


@dataclass
class ConversationState:
    session_id: str
    topic: str = ""
    version: int = 0
    fast_live: bool = False
    controls: dict = field(default_factory=lambda: dict(consent_active=False, paused=False,
        manual_request=False, child_wants_stop=False, safety_event=False,
        child_is_speaking=False, asr_reliability="ADEQUATE", context_consent_active=False,
        soniox_native_confidence_trial=False))
    family_context: list = field(default_factory=list)
    child_age: int | None = None
    family_context_version: str | None = None
    child_brief: dict = field(default_factory=dict)
    topic_links: dict = field(default_factory=dict)
    topic_restrictions: list = field(default_factory=list)
    context_source_manifest: list = field(default_factory=list)
    historical_evidence: list = field(default_factory=list)
    project_context: dict | None = None
    context_note: str = ""
    conversation_mode: str = 'GUIDED'
    session_brief: dict | None = None
    events: list = field(default_factory=list)
    turns: dict = field(default_factory=dict)
    observations: list = field(default_factory=list)
    display_history: list = field(default_factory=list)
    decisions: list = field(default_factory=list)
    invalidations: list = field(default_factory=list)
    active_card: dict | None = None
    presentation_revision: int = 0
    presentation_events: list = field(default_factory=list)
    route_progress: dict = field(default_factory=dict)
    discussion_boundary: dict | None = None
    knowledge_context: dict = field(default_factory=lambda: dict(mode='ON_DEMAND_SEARCH',
        status='NOT_CONFIGURED', review_status='NOT_VERIFIED', notes=[]))
    interaction_context: dict | None = None
    learning_history: list = field(default_factory=list)
    learning_revision: int = 0
    app_user_speaker_id: str | None = None
    private_terms: list = field(default_factory=list, repr=False)
    # None preserves the existing contract for sessions outside family voice.
    workspace_lookup_enabled: bool | None = None
    research_status: dict = field(default_factory=lambda: dict(status='IDLE'))
    stack_enabled: bool = False
    # A closed microphone after restart is not permission to upgrade a plan-only run.
    live_guidance_requested: bool = True
    language: str = 'en'

    def append(self, event):
        if not self.controls["consent_active"] or self.controls["paused"]:
            raise ValueError("동의 및 재개 후 발언을 입력하세요.")
        e = deepcopy(event)
        kind = e.get("event_type", "TRANSCRIPT_FINAL")
        statuses = {"TRANSCRIPT_PARTIAL": "PARTIAL", "TRANSCRIPT_FINAL": "FINAL",
                    "TRANSCRIPT_CORRECTED": "CORRECTED", "SPEAKER_REASSIGNED": "CORRECTED",
                    "TRANSCRIPT_RETRACTED": "RETRACTED"}
        if kind not in statuses:
            raise ValueError("지원하지 않는 이벤트")
        tid = e["turn_id"]
        previous = self.turns.get(tid)
        if kind in ("TRANSCRIPT_CORRECTED", "SPEAKER_REASSIGNED") and not previous:
            raise ValueError("정정할 발언이 없습니다.")
        turn = deepcopy(previous or {})
        turn.update({k: v for k, v in e.items() if k in (
            "turn_id", "speaker", "text", "start_ms", "end_ms", "source",
            "overlap_ms", "overlap_with_turn_id", "word_timings", "speaker_id", "role_source",
            "asr_confidence", "speaker_confidence", "timing_source", "input_kind", "schema_version")})
        turn.setdefault("source", "TIMED_TEXT")
        turn["transcript_status"] = statuses[kind]
        next_revision = previous["transcript_version"] + 1 if previous else 1
        turn["transcript_version"] = e.get("transcript_version", next_revision)
        if type(turn["transcript_version"]) is not int or turn["transcript_version"] < next_revision:
            raise ValueError("오래된 전사 버전")
        if previous and previous["transcript_status"] != "PARTIAL" and kind == "TRANSCRIPT_PARTIAL":
            raise ValueError("확정 발언을 잠정 전사로 되돌릴 수 없습니다.")
        if turn.get("speaker") not in ("CHILD", "PARENT", "UNKNOWN", "OTHER"):
            raise ValueError("화자를 확인하세요.")
        if not isinstance(turn.get("text"), str) or not turn["text"].strip():
            raise ValueError("발언이 비어 있습니다.")
        if any(type(turn.get(k)) is not int for k in ("start_ms", "end_ms")) or not (
                0 <= turn["start_ms"] <= turn["end_ms"]):
            raise ValueError("발언 시간 범위 오류")
        self.version += 1
        e.update(state_version=self.version, received_at_monotonic_ns=monotonic_ns())
        self.events.append(e)
        self.turns[tid] = turn
        # PARTIAL -> PARTIAL/FINAL is ordinary recognition, not a correction.
        corrected = previous and (kind in ('TRANSCRIPT_CORRECTED', 'SPEAKER_REASSIGNED') or
            previous['transcript_status'] in ('FINAL', 'CORRECTED'))
        if corrected:
            from .inquiry_routes import forget_evidence
            forget_evidence(self, tid)
            self.clear_card('EVIDENCE_CORRECTED')
            self.observations = []
            self.interaction_context = None
            self.invalidate_learning('EVIDENCE_CORRECTED')
            invalidated = []
            for record in self.display_history:
                if not record.get("invalidated", False):
                    record["invalidated"] = True
                    record["invalidated_at_version"] = self.version
                    invalidated.append(record["display_id"])
            self.invalidations.append(dict(turn_id=tid, state_version=self.version,
                                           display_ids=invalidated, event_type=kind))
        return self.version

    def set_controls(self, **updates):
        if set(updates) - set(self.controls):
            raise ValueError("알 수 없는 제어 항목")
        for k, v in updates.items():
            if k == "asr_reliability":
                if v not in ("ADEQUATE", "INSUFFICIENT"):
                    raise ValueError("ASR 신뢰도 오류")
            elif type(v) is not bool:
                raise ValueError("제어 값은 boolean이어야 합니다.")
        updates = {k: v for k, v in updates.items() if self.controls[k] != v}
        if not updates:
            return self.version
        self.controls.update(updates)
        self.version += 1
        self.events.append(dict(event_type="CONTROLS_CHANGED", updates=deepcopy(updates),
                                state_version=self.version))
        if not participation_active(self.controls):
            self.clear_card('PARENT_OR_SAFETY_CONTROL')
        if updates.get('context_consent_active') is False:
            self.clear_card('CONTEXT_CONSENT_WITHDRAWN')
            self.interaction_context = None
            self.family_context=[]
            self.child_brief={}
            self.topic_links={}
            self.topic_restrictions=[]
            self.context_source_manifest=[]
            self.historical_evidence=[]
            self.project_context=None
            self.family_context_version=None
            self.invalidate_learning('CONTEXT_CONSENT_WITHDRAWN', clear=True)
        if updates.get('consent_active') is False:
            self.invalidate_learning('CONSENT_WITHDRAWN', clear=True)
        if updates.get('consent_active') is False or updates.get('context_consent_active') is False:
            self.route_progress.clear()
        if self.stack_enabled and (updates.get('consent_active') is False or
                                   updates.get('context_consent_active') is False):
            from .guidance_stack import forget_wording
            forget_wording(self)
        return self.version

    def invalidate_learning(self, reason, *, clear=False, context_only=False):
        for record in self.learning_history:
            if not context_only or record.get('_context_dependent',True):
                record.update(invalidated=True,invalidation_reason=reason)
        if clear:
            self.learning_history.clear()
        self.learning_revision += 1

    def clear_card(self, reason, now_ms=None):
        if self.stack_enabled:
            from .guidance_stack import clear_items
            clear_items(self, reason, now_ms)
        if self.active_card is not None:
            self.presentation_revision += 1
            self.presentation_events.append(dict(action='CLEAR', reason=reason,
                display_id=self.active_card['display_id'], revision=self.presentation_revision,
                at_ms=now_ms))
            self.active_card = None

    def dialogue_turns(self, *, reverse=False):
        turns=reversed(self.turns.values()) if reverse else self.turns.values()
        if self.controls.get('context_consent_active') and self.conversation_mode=='GUIDED':
            return (t for t in turns if not parent_memory_command(t))
        return turns

    def latest_turn(self):
        """Read the current input without constructing an entire model packet.

        Reversed insertion order matches snapshot's stable sort on tied starts.
        Callers must not mutate the returned turn.
        """
        return max(self.dialogue_turns(reverse=True), key=lambda t: t['start_ms'], default=None)

    def snapshot(self, now_ms):
        # 같은 밀리초의 발언은 ID가 아니라 들어온 순서를 유지한다.
        ordered = sorted(self.dialogue_turns(), key=lambda t: t["start_ms"])
        final = [t for t in ordered if t["transcript_status"] in ("FINAL", "CORRECTED")]
        latest = ordered[-1] if ordered else None
        tracks = {speaker.lower(): [dict(turn_id=t["turn_id"], text=t["text"])
                  for t in final if t["speaker"] == speaker] for speaker in ("PARENT", "CHILD")}
        stack = {}
        if self.stack_enabled:
            from .guidance_stack import live_items
            from .inquiry_routes import visible_routes
            if (self.session_brief or {}).get('inquiry_routes'):
                stack['inquiry_routes'] = visible_routes(self)
            stack['guidance_stack'] = [dict(display_id=r['display_id'], stack_id=r['stack_id'],
                                            guidance=r['guidance'], **({'card_context': r['card_context']}
                                            if r.get('card_context') else {})) for r in live_items(self)]
        return deepcopy(dict(session_id=self.session_id, state_version=self.version,
            **({'language': self.language} if self.language != 'en' else {}),
            **({'child_age': self.child_age} if self.child_age is not None else {}),
            active_topic=self.topic, now_ms=now_ms, context_note=self.context_note,
            **({'discussion_boundary':self.discussion_boundary} if self.discussion_boundary else {}),
            conversation_mode=self.conversation_mode,
            session_brief=self.session_brief,
            recent_turns=[t for t in ordered if now_ms - t["end_ms"] <= 180000],
            session_evidence=final, tracks=tracks, observations=self.observations,
            family_context=self.family_context if self.controls['context_consent_active'] else [],
            **({'child_brief':self.child_brief, 'topic_links':self.topic_links}
               if self.child_brief and self.controls['context_consent_active'] else {}),
            **({'excluded_topics':[term for entry in self.topic_restrictions for term in entry['terms']]}
               if self.topic_restrictions and self.controls['context_consent_active'] else {}),
            family_context_version=self.family_context_version if self.controls['context_consent_active'] else None,
            context_source_manifest=self.context_source_manifest if self.controls['context_consent_active'] else [],
            historical_evidence=self.historical_evidence if self.controls['context_consent_active'] else [],
            **({'project_context': self.project_context} if self.project_context and self.controls['context_consent_active'] else {}),
            knowledge_context=self.knowledge_context,
            parent_voice=build_parent_voice(final, self.app_user_speaker_id,
                soniox_trial=self.controls['soniox_native_confidence_trial']),
            interaction_context=self.interaction_context,
            learning_revision=self.learning_revision,
            learning_history=[dict(r,delivery=next((dict(
                status=d.get('delivery_status','SIMULATED'),rendered_at_ms=d.get('rendered_at_ms'))
                for d in self.display_history if d['display_id']==r.get('display_id')),
                dict(status='NOT_ISSUED',rendered_at_ms=None)))
                for r in self.learning_history if not r.get('invalidated')][-6:],
            private_terms=self.private_terms,
            **({'workspace_lookup_enabled': self.workspace_lookup_enabled}
               if self.workspace_lookup_enabled is not None else {}),
            research_status=self.research_status,
            controls=self.controls, latest_turn=latest,
            pending_parent_question=bool(latest and latest["speaker"] == "PARENT" and
                                         "?" in latest["text"]),
            display_history=self.display_history, **stack,
            active_guidance=self.active_card,
            guidance_history=[dict(display_id=r['display_id'], guidance=r['guidance'],
                knowledge_sources=r.get('knowledge_sources', []),
                issued_at_ms=r.get('issued_at_ms', r.get('displayed_at_ms')),
                rendered_at_ms=r.get('rendered_at_ms'),
                rendered_by=r.get('rendered_by'),
                delivery_status=r.get('delivery_status', 'SIMULATED'),
                invalidated=r.get('invalidated',False))
                for r in self.display_history if r.get('guidance') and
                (not self.stack_enabled or not r.get('invalidated'))]))
