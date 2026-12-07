"""LLM과 독립된 결정적 표시 정책. 모든 자동 피드백/옵션은 세트 단위로 집계."""
from __future__ import annotations
from copy import deepcopy
import re
from .state import normalize
from .knowledge import cited_sources
from .presentation import automatic_set_count
from .contracts import is_live_contract


def govern(snapshot, reasoning, *, candidate_version, manual_request=False, error=None, reference_basis=None):
    if 'guidance' in reasoning:
        return govern_guidance(snapshot, reasoning, candidate_version=candidate_version,
                              manual_request=manual_request, error=error, reference_basis=reference_basis)
    controls = snapshot["controls"]
    props = deepcopy(reasoning["proposals"])
    now = snapshot["now_ms"]

    def finish(decision, code, proposals=None):
        return dict(decision=decision, reason_codes=[code],
                    observations=deepcopy(reasoning["observations"]),
                    proposals=proposals or [], displayed=decision in ("SHOW", "MANUAL_RESPONSE"),
                    used_candidate_state_version=candidate_version)

    if not controls["consent_active"] or controls["paused"]:
        return finish("SUPPRESS", "NO_CONSENT" if not controls["consent_active"] else "PAUSED")
    if controls["safety_event"]:
        return finish("SAFETY_HANDOFF", "SAFETY_REQUIRES_PARENT_REVIEW")
    if candidate_version != snapshot["state_version"] or reasoning["state_version"] != candidate_version:
        return finish("SUPPRESS", "STALE_STATE_INVALIDATED")
    if error:
        return finish("SUPPRESS", error)
    latest = snapshot["latest_turn"]
    if latest and (latest["transcript_status"] == "PARTIAL" or now < latest["end_ms"]):
        return finish("DEFER", "SEGMENT_NOT_FINAL")
    if controls["child_is_speaking"]:
        return finish("DEFER", "CHILD_HAS_FLOOR")
    if controls["asr_reliability"] != "ADEQUATE" or any(
            t["speaker"] in ("UNKNOWN", "OTHER") for t in snapshot["recent_turns"][-3:]):
        return finish("DEFER", "UNCERTAIN_TRANSCRIPT_OR_SPEAKER")
    if any(p["state_version"] != snapshot["state_version"] for p in props):
        return finish("SUPPRESS", "STALE_PROPOSAL_INVALIDATED")
    stop = controls["child_wants_stop"] or any(o["tag"] == "CHILD:PARTICIPATION_BOUNDARY" and
        o["status"] == "OBSERVED" and latest and latest["turn_id"] in o["evidence_turn_ids"]
        for o in reasoning["observations"])
    if stop:
        props = [p for p in props if p["intent"] in ("SUPPORT_CLOSURE", "PROTECT_CHILD_AGENCY")
                 and not p["suggested_question"].strip()]
        if not props:
            return finish("WAIT", "RESPECT_CHILD_STOP")
    if any(p["preconditions"] or p["contraindications"] for p in props):
        return finish("SUPPRESS", "UNSUPPORTED_CANDIDATE_CONDITION")
    if any(p["intent"] in ("SHAME_PARENT", "PRESSURE_CHILD_TO_PERSIST") for p in props):
        return finish("SUPPRESS", "PROHIBITED_COACHING_INTENT")
    knowledge = [p for p in props if p["intervention_type"] == "KNOWLEDGE_SUPPORT"]
    props = [p for p in props if p["intervention_type"] != "KNOWLEDGE_SUPPORT"]
    if knowledge and not props:
        return finish("DEFER", "VERIFIED_KNOWLEDGE_NOT_CONNECTED")
    leading_question = latest and any(o["tag"] == "PARENT:LEADING_QUESTION" and
        o["status"] == "OBSERVED" and latest["turn_id"] in o["evidence_turn_ids"]
        for o in reasoning["observations"])
    if snapshot["pending_parent_question"] and not leading_question and not manual_request:
        return finish("WAIT", "PARENT_QUESTION_PENDING")
    if not manual_request:
        count = automatic_set_count(snapshot['display_history'], now)
        if count >= 10:
            return finish("SUPPRESS", "RATE_LIMIT_10_SETS_60S")
    if reasoning["recommendation"] == "DEFER":
        return finish("DEFER", "REASONER_DEFERRED")
    if reasoning["recommendation"] == "WAIT" or not props:
        return finish("WAIT", "NO_ADDED_COACHING_VALUE")
    opp = reasoning["opportunity"]
    if not opp["why_now"].strip() or not opp["why_not_wait"].strip() or not opp["supporting_evidence"]:
        return finish("SUPPRESS", "MISSING_OPPORTUNITY_RATIONALE")
    if opp["confidence"] == "LOW":
        return finish("WAIT", "LOW_CONFIDENCE")
    # 의미 중복은 사람 검토가 필요하다. 여기서는 문자 정규화와 동일 근거 중복만 강제.
    distinct, seen, seen_questions = [], set(), set()
    parent_questions = {normalize(t["text"]) for t in snapshot["session_evidence"]
                        if t["speaker"] == "PARENT" and "?" in t["text"]}
    for p in props:
        key = (normalize(p["parent_instruction"]), normalize(p["suggested_question"]))
        if key in seen or (key[1] and (key[1] in parent_questions or key[1] in seen_questions)):
            continue
        duplicate = False
        for record in snapshot["display_history"]:
            issued = record.get('issued_at_ms', record.get('displayed_at_ms'))
            if record.get("invalidated") or issued is None or not 0 <= now - issued < 60000:
                continue
            for old in record.get("proposals", []):
                if (key[1] and normalize(old["suggested_question"]) == key[1]) or (
                        old["intent"] == p["intent"] and (normalize(old["parent_instruction"]) == key[0] or
                        set(old["evidence_turn_ids"]) == set(p["evidence_turn_ids"]))):
                    duplicate = True
        if not duplicate:
            distinct.append(p)
            seen.add(key)
            seen_questions.add(key[1])
    if not distinct:
        return finish("WAIT", "DUPLICATE_OR_ALREADY_ASKED")
    return finish("MANUAL_RESPONSE" if manual_request else "SHOW",
                  "PARENT_REQUEST" if manual_request else "USEFUL_GROUNDED_OPPORTUNITY", distinct)


def govern_guidance(snapshot, reasoning, *, candidate_version, manual_request=False, error=None, reference_basis=None):
    """The same runtime policies applied to one unclassified guidance message."""
    controls, now = snapshot['controls'], snapshot['now_ms']
    guidance = reasoning['guidance']
    sources = []

    def finish(decision, reason):
        displayed = decision in ('SHOW','MANUAL_RESPONSE')
        return dict(decision=decision, reason_codes=[reason], guidance=deepcopy(guidance) if displayed else None,
                    knowledge_sources=deepcopy(sources) if displayed else [],
                    displayed=displayed, used_candidate_state_version=candidate_version)

    if not controls['consent_active'] or controls['paused']:
        return finish('SUPPRESS', 'NO_CONSENT' if not controls['consent_active'] else 'PAUSED')
    if controls['safety_event']:
        return finish('SAFETY_HANDOFF','SAFETY_REQUIRES_PARENT_REVIEW')
    reference = False
    if reference_basis is not None:
        from .preparation import intact_reference
        reference = (not manual_request and reasoning.get('schema_version') == 'guidance.v1.5'
            and reference_basis['state_version'] == candidate_version
            and intact_reference(reference_basis, snapshot))
        if not reference:
            return finish('SUPPRESS','INVALID_REFERENCE_BASIS')
    if (reasoning['state_version'] != candidate_version or
            candidate_version != snapshot['state_version'] and not reference):
        return finish('SUPPRESS','STALE_STATE_INVALIDATED')
    if error:
        return finish('SUPPRESS',error)
    # New partials do not change the completed speech this reference considered.
    latest = (reference_basis if reference else snapshot)['latest_turn']
    if latest and (latest['transcript_status'] not in ('FINAL','CORRECTED') or now < latest['end_ms']):
        return finish('DEFER','SEGMENT_NOT_FINAL')
    if controls['child_is_speaking'] and not reference:
        return finish('DEFER','CHILD_HAS_FLOOR')
    # The live control describes the newest input (often an unrelated partial).
    # A reference must pass the reliability check for the evidence it used.
    evidence_controls = reference_basis['controls'] if reference else controls
    if evidence_controls['asr_reliability'] != 'ADEQUATE' or (latest and latest['speaker'] in ('UNKNOWN','OTHER')):
        return finish('DEFER','UNCERTAIN_TRANSCRIPT_OR_SPEAKER')
    if latest and controls.get('soniox_native_confidence_trial'):
        from .transcript_evidence import transcript_evidence
        if not transcript_evidence(latest, soniox_trial=True)['eligible']:
            return finish('DEFER','UNCERTAIN_TRANSCRIPT_OR_SPEAKER')
    safeguards = reasoning['safeguards']
    if controls['child_wants_stop']:
        return finish('WAIT','RESPECT_PARTICIPATION_BOUNDARY')
    boundary = safeguards['participation_boundary_turn_ids']
    if boundary:
        # A spoken refusal can withhold this nudge. Only an explicit control
        # changes session participation; individual retirements have their own evidence.
        return finish('WAIT', 'NO_NUDGE_AT_SPOKEN_BOUNDARY' if is_live_contract(reasoning.get('schema_version'))
                      else 'RESPECT_PARTICIPATION_BOUNDARY')
    if safeguards['requires_verified_knowledge']:
        try:
            sources = cited_sources(snapshot, safeguards)
        except (ValueError, KeyError, TypeError):
            return finish('SUPPRESS','INVALID_KNOWLEDGE_EVIDENCE')
        if not sources:
            connected = bool((snapshot.get('knowledge_context') or {}).get('notes'))
            return finish('DEFER','VERIFIED_KNOWLEDGE_EVIDENCE_REQUIRED' if connected else 'VERIFIED_KNOWLEDGE_NOT_CONNECTED')
    if guidance is None:
        return finish('WAIT','NO_ADDED_GUIDANCE_VALUE')
    if guidance['confidence'] == 'LOW':
        return finish('WAIT','LOW_CONFIDENCE')
    if is_live_contract(reasoning.get('schema_version')):
        if not manual_request and len(re.findall(r"\b[\w’'-]+\b",guidance['message'])) > 60:
            return finish('SUPPRESS','GUIDANCE_READING_BUDGET_EXCEEDED')
        if any(re.search(r'(?<!\w)'+re.escape(t['turn_id'])+r'(?!\w)',guidance['message'])
               for t in snapshot['session_evidence'] if re.fullmatch(r't\d+|[a-zA-Z0-9_]{12,}',t['turn_id'])):
            return finish('SUPPRESS','INTERNAL_REFERENCE_IN_PARENT_MESSAGE')
        if ((snapshot.get('parent_voice') or {}).get('status') == 'AMBIGUOUS_APP_USER' and
                re.search(r'\byou (?:did|handled|helped|gave|asked|made|paused|protected)\b|\byour (?:question|example|patience)\b',
                          guidance['message'],re.I)):
            return finish('SUPPRESS','UNRESOLVED_PRAISE_ADDRESSEE')
    if not manual_request and automatic_set_count(snapshot['display_history'], now) >= 10:
        return finish('SUPPRESS','RATE_LIMIT_10_SETS_60S')
    message = normalize(guidance['message'])
    for record in snapshot['display_history']:
        old = record.get('guidance')
        # Exact repeat prevention; semantic novelty is assessed by the LLM using
        # the full issued-guidance history, including prior evidence IDs.
        if old and not record.get('invalidated') and normalize(old['message']) == message:
            return finish('WAIT','DUPLICATE_GUIDANCE')
    return finish('MANUAL_RESPONSE' if manual_request else 'SHOW',
                  'PARENT_REQUEST' if manual_request else 'USEFUL_GROUNDED_GUIDANCE')
