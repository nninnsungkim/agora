"""구조화 출력 계약. 외부 의존성 없이 이 프로젝트에서 쓰는 Schema 부분집합 검증."""
from __future__ import annotations
from copy import deepcopy
import re
from unicodedata import normalize
from .knowledge import cited_sources


def obj(**properties):
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


def arr(items):
    return {"type": "array", "items": items}


def mentions_excluded(value, snapshot):
    terms=snapshot.get('excluded_topics') or ()
    if not terms:
        return False
    def words(item):
        if isinstance(item,str): return [item]
        if isinstance(item,dict): return [s for v in item.values() for s in words(v)]
        if isinstance(item,list): return [s for v in item for s in words(v)]
        return []
    def folding(s):
        return ' '.join(normalize('NFKC',s).casefold().split())
    text='\n'.join(folding(s) for s in words(value))
    for term in terms:
        literal=folding(term)
        if not literal:
            continue
        pattern=re.escape(literal)
        if literal[0].isascii() and literal[-1].isascii():
            pattern=r'(?<![a-z0-9])'+pattern+r'(?:s|es)?(?![a-z0-9])'
        if re.search(pattern,text):return True
    return False


STRING = {"type": "string"}
IDS = arr(STRING)
OBSERVATION = obj(tag=STRING, status={"enum": ["OBSERVED", "TENTATIVE", "AMBIGUOUS",
    "UNDETERMINED", "NOT_APPLICABLE"]}, evidence_turn_ids=IDS,
    alternative_interpretations=arr(STRING))
PROPOSAL = obj(intervention_type={"enum": ["ACTION_OPTIONS", "POSITIVE_FEEDBACK",
    "CORRECTIVE_FEEDBACK", "KNOWLEDGE_SUPPORT", "REFLECTION_PROMPT"]},
    intent=STRING, parent_instruction=STRING, suggested_question=STRING,
    evidence_turn_ids=IDS, state_version={"type": "integer"},
    preconditions=arr(STRING), contraindications=arr(STRING))
REASONING_SCHEMA = obj(state_version={"type": "integer"}, observations=arr(OBSERVATION),
    opportunity=obj(**{"class": {"enum": ["CHILD_THINKING", "PARENT_COACHING",
        "DIRECT_PARENT_REQUEST", "CONTEXT_SUPPORT", "NONE"]},
        "why_now": STRING, "why_not_wait": STRING, "supporting_evidence": IDS,
        "counterevidence": IDS, "confidence": {"enum": ["HIGH", "MEDIUM", "LOW"]}}),
    proposals={**arr(PROPOSAL), "maxItems": 3},
    recommendation={"enum": ["WAIT", "SHOW", "DEFER"]})

# Current runtime contract. Legacy classifications remain only for archived
# evaluations and explicitly selected offline development reasoners.
GUIDANCE = obj(message={"type": "string", "minLength": 1, "maxLength": 1200},
               evidence_turn_ids={**IDS, "minItems": 1},
               confidence={"enum": ["HIGH", "MEDIUM", "LOW"]})
GUIDANCE_SCHEMA = obj(state_version={"type": "integer"},
    guidance={**GUIDANCE, "type": ["object", "null"]},
    safeguards=obj(participation_boundary_turn_ids=IDS,
                   requires_verified_knowledge={"type": "boolean"},
                   knowledge_source_ids={**IDS, 'maxItems': 3}))


def empty_guidance(snapshot):
    return dict(state_version=snapshot['state_version'], guidance=None,
                safeguards=dict(participation_boundary_turn_ids=[], requires_verified_knowledge=False,
                                knowledge_source_ids=[]))


# One parent-facing object remains unchanged; these nullable fields are runtime
# state/tool metadata, not pedagogical classifications or hidden reasoning.
CONTEXT_UPDATE = obj(summary={'type':'string','minLength':1,'maxLength':600},
                     evidence_turn_ids={**IDS,'minItems':1,'maxItems':12})
KNOWLEDGE_REQUEST = obj(question={'type':'string','minLength':8,'maxLength':200},
    evidence_turn_ids={**IDS,'minItems':1,'maxItems':6}, time_sensitive={'type':'boolean'})
LIVE_GUIDANCE_SCHEMA = obj(**GUIDANCE_SCHEMA['properties'],
    schema_version={'enum':['guidance.v1.2'],'type':'string'},
    context_update={**CONTEXT_UPDATE,'type':['object','null']},
    knowledge_request={**KNOWLEDGE_REQUEST,'type':['object','null']},
    retire_display_id={'type':['string','null']})

CONTEXT_GUIDANCE_SCHEMA = obj(**{**LIVE_GUIDANCE_SCHEMA['properties'],
    'schema_version':{'enum':['guidance.v1.3'],'type':'string'},
    'safeguards':obj(**GUIDANCE_SCHEMA['properties']['safeguards']['properties'],context_source_ids={**IDS,'maxItems':12})})

# Internal, evidence-linked feedback; the parent-facing guidance stays unchanged.
SHORT_TEXT = {'type':'string','minLength':1,'maxLength':240}
LEARNING_PLAN = obj(goal={**SHORT_TEXT,'type':['string','null']},
    opportunity=SHORT_TEXT, intended_child_action={**SHORT_TEXT,'type':['string','null']},
    support=SHORT_TEXT, evidence_turn_ids={**IDS,'minItems':1,'maxItems':6})
LEARNING_REVIEW = obj(opportunity_id=STRING,
    parent_use_turn_ids={**IDS,'maxItems':4}, child_response_turn_ids={**IDS,'maxItems':6},
    observation={'type':'string','minLength':1,'maxLength':360})
LEARNING_UPDATE = obj(plan={**LEARNING_PLAN,'type':['object','null']},
    review={**LEARNING_REVIEW,'type':['object','null']})
FEEDBACK_GUIDANCE_SCHEMA = obj(**{**CONTEXT_GUIDANCE_SCHEMA['properties'],
    'schema_version':{'enum':['guidance.v1.4'],'type':'string'},
    'learning_update':{**LEARNING_UPDATE,'type':['object','null']}})

# Compact live contract: avoid regenerating a goal/support already in the record/card.
COMPACT_PLAN = obj(opportunity=SHORT_TEXT,
    intended_child_action={**SHORT_TEXT,'type':['string','null']},
    evidence_turn_ids={**IDS,'minItems':1,'maxItems':6})
ATTENTION = obj(child_working_turn_ids={**IDS,'maxItems':4},
    reflection_exchange_id={'type':['string','null']})
ATTENTIVE_GUIDANCE_SCHEMA = obj(**{**FEEDBACK_GUIDANCE_SCHEMA['properties'],
    'schema_version':{'enum':['guidance.v1.5'],'type':'string'},
    'context_update':{'type':'null'},
    'attention':ATTENTION,
    'learning_update':{**obj(plan={**COMPACT_PLAN,'type':['object','null']},
        review={**LEARNING_REVIEW,'type':['object','null']}),'type':['object','null']}})


def is_live_contract(value):
    return value in ('guidance.v1.2','guidance.v1.3','guidance.v1.4','guidance.v1.5')


def empty_live_guidance(snapshot):
    return dict(**empty_guidance(snapshot), schema_version='guidance.v1.2',
                context_update=None, knowledge_request=None, retire_display_id=None)


def empty_context_guidance(snapshot):
    value=empty_live_guidance(snapshot)
    value['schema_version']='guidance.v1.3'
    value['safeguards']['context_source_ids']=[]
    return value


def empty_feedback_guidance(snapshot):
    return dict(**{**empty_context_guidance(snapshot),'schema_version':'guidance.v1.4'},learning_update=None)


def empty_attentive_guidance(snapshot):
    return dict(**{**empty_feedback_guidance(snapshot),'schema_version':'guidance.v1.5'},
        attention=dict(child_working_turn_ids=[],reflection_exchange_id=None))


def reliable_turn(turn, *, soniox_trial=False):
    from math import isfinite
    if turn.get('speaker') not in ('PARENT','CHILD') or turn.get('transcript_status') not in ('FINAL','CORRECTED'):
        return False
    score = turn.get('asr_confidence')
    if score is not None and (type(score) not in (int,float) or not isfinite(score) or score < .45):
        return False
    from .transcript_evidence import transcript_evidence
    return transcript_evidence(turn, soniox_trial=soniox_trial)['eligible']


def validate(value, schema, path="$"):
    """전체 JSON Schema 구현이 아님. 전달된 계약이 쓰는 키워드만 지원."""
    kinds = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
             "boolean": bool, "null": type(None)}
    expected = schema.get("type")
    if expected:
        choices = expected if isinstance(expected, list) else [expected]
        if not any(isinstance(value, kinds[k]) and not
                   (k in ("integer", "number") and isinstance(value, bool)) for k in choices):
            raise ValueError(f"{path}: type {expected}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path}: enum")
    if "const" in schema and value != schema["const"]:
        raise ValueError(f"{path}: const")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                raise ValueError(f"{path}.{key}: required")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False and set(value) - set(props):
            raise ValueError(f"{path}: additionalProperties")
        for key in value.keys() & props.keys():
            validate(value[key], props[key], f"{path}.{key}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", float("inf")):
            raise ValueError(f"{path}: array length")
        if schema.get("uniqueItems") and len({repr(v) for v in value}) != len(value):
            raise ValueError(f"{path}: uniqueItems")
        for i, item in enumerate(value):
            validate(item, schema.get("items", {}), f"{path}[{i}]")
    if isinstance(value, str) and not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", float("inf")):
        raise ValueError(f"{path}: string length")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema.get("minimum", -float("inf")) or value > schema.get("maximum", float("inf")):
            raise ValueError(f"{path}: bounds")


def validate_reasoning(result, snapshot):
    if mentions_excluded(result.get('guidance') or result.get('proposals'),snapshot):
        raise ValueError('FAMILY_EXCLUDED_TOPIC')
    if 'guidance' in result:
        return validate_guidance(result, snapshot)
    validate(result, REASONING_SCHEMA)
    # PARTIAL과 UNKNOWN은 확정 관찰/제안의 근거가 될 수 없다.
    turns = {t["turn_id"]: t for t in snapshot["session_evidence"]}
    refs = [*result["observations"], *result["proposals"]]
    for item in refs:
        evidence = item["evidence_turn_ids"]
        if not evidence or any(e not in turns for e in evidence):
            raise ValueError("INVALID_EVIDENCE")
        if (item.get("status") == "OBSERVED" or "intervention_type" in item) and any(
                turns[e]["speaker"] not in ("PARENT", "CHILD") for e in evidence):
            raise ValueError("UNCERTAIN_SPEAKER_EVIDENCE")
        if any(turns[e].get("asr_confidence") is not None and turns[e]["asr_confidence"] < 0.45 for e in evidence):
            raise ValueError("UNCERTAIN_TRANSCRIPT_EVIDENCE")
    opp = result["opportunity"]
    for key in ("supporting_evidence", "counterevidence"):
        if any(e not in turns for e in opp[key]):
            raise ValueError("INVALID_OPPORTUNITY_EVIDENCE")
    for p in result["proposals"]:
        if not p["intent"].strip() or not p["parent_instruction"].strip():
            raise ValueError("EMPTY_PARENT_ACTION")
        if p["intervention_type"] in ("POSITIVE_FEEDBACK", "CORRECTIVE_FEEDBACK") and not any(
                turns[e]["speaker"] == "PARENT" for e in p["evidence_turn_ids"]):
            raise ValueError("PARENT_FEEDBACK_WITHOUT_PARENT_EVIDENCE")


def _earlier_spoken_boundary(result, snapshot):
    """A refusal of earlier work cannot veto a later, child-led inquiry.

    Require a confirmed switch and separate reliable evidence for the new
    contribution. No session control or retained source record is changed.
    """
    ids = result['safeguards']['participation_boundary_turn_ids']
    pivot_id = (snapshot.get('discussion_boundary') or {}).get('turn_id')
    if not ids or not pivot_id or not result['guidance'] or 'guidance_stack' not in snapshot:
        return False
    from .state import participation_active
    if not participation_active(snapshot['controls']):
        return False
    turns = {t['turn_id']: t for t in snapshot['session_evidence']}
    trial = snapshot['controls'].get('soniox_native_confidence_trial', False)
    pivot = turns.get(pivot_id)
    if not pivot or pivot['speaker'] != 'CHILD' or not reliable_turn(pivot, soniox_trial=trial):
        return False
    if len(set(ids)) != len(ids) or not all(tid in turns and turns[tid]['speaker'] == 'CHILD'
            and reliable_turn(turns[tid], soniox_trial=trial) and turns[tid]['end_ms'] <= pivot['start_ms']
            and tid != pivot_id for tid in ids):
        return False
    cited = result['guidance']['evidence_turn_ids']
    plan = (result.get('learning_update') or {}).get('plan') or {}
    references = [*cited, *plan.get('evidence_turn_ids', [])]
    if result.get('knowledge_request'):
        references.extend(result['knowledge_request']['evidence_turn_ids'])
    return (any(tid in turns and turns[tid]['speaker'] == 'CHILD' for tid in cited)
            and all(tid in turns and turns[tid]['start_ms'] >= pivot['start_ms']
                    and reliable_turn(turns[tid], soniox_trial=trial) for tid in references))


def isolate_optional_metadata(result, snapshot):
    """Validate a passive v1.5 reference, quarantining only auxiliary annotations.

    The model contract stays strict. A confirmed new inquiry can scope an
    earlier spoken refusal to its original activity. Never repair words,
    citations, plans, reflection evidence, tool requests, versions or retirement.
    Callers must retain the original output and returned diagnostics separately.
    Immediate-intervention callers must keep ordinary validate_reasoning: its
    child-working annotation participates in a timing hold there.
    """
    if result.get('schema_version') != 'guidance.v1.5':
        validate_reasoning(result, snapshot)
        return deepcopy(result), []
    validate(result, ATTENTIVE_GUIDANCE_SCHEMA)
    clean, issues = deepcopy(result), []
    # Do not erase contradictory participation evidence by clearing attention.
    if set(result['attention']['child_working_turn_ids']).intersection(
            result['safeguards']['participation_boundary_turn_ids']):
        raise ValueError('AMBIGUOUS_PARTICIPATION_SCOPE')
    if _earlier_spoken_boundary(clean, snapshot):
        clean['safeguards']['participation_boundary_turn_ids'] = []
        issues.append(dict(field='safeguards.participation_boundary_turn_ids',
                           reason='SPOKEN_BOUNDARY_PRECEDES_CHILD_INQUIRY', action='SCOPED_TO_PRIOR_ACTIVITY'))
    update = clean['learning_update']
    if update and update['review'] is not None:
        from .learning import validate_learning_update
        review_only = {**clean, 'guidance': None,
                       'learning_update': dict(plan=None, review=update['review'])}
        try:
            validate_learning_update(review_only, snapshot)
        except ValueError as error:
            review_at_stop = (str(error) == 'LEARNING_UPDATE_AT_PARTICIPATION_BOUNDARY'
                              and clean['guidance'] is None and update['plan'] is None)
            if not review_at_stop and str(error) not in {
                    'UNKNOWN_LEARNING_OPPORTUNITY', 'INVALID_LEARNING_EVIDENCE',
                    'LEARNING_RESPONSE_BELONGS_TO_NEW_INQUIRY',
                    'LEARNING_RESPONSE_PRECEDES_PLAN', 'LEARNING_RESPONSE_PRECEDES_PARENT_USE',
                    'EMPTY_LEARNING_OBSERVATION',
                    'LEARNING_USE_WITHOUT_RENDER', 'LEARNING_USE_PRECEDES_RENDER'}:
                raise
            issues.append(dict(field='learning_update.review', reason=str(error),
                               action='DISCARDED_NOT_COMMITTED'))
            update['review'] = None
            if update['plan'] is None:
                clean['learning_update'] = None
    from .attention import validate_attention
    try:
        validate_attention(clean, snapshot)
    except ValueError as error:
        if str(error) not in {'INVALID_ATTENTION_EVIDENCE', 'ATTENTION_MUST_DESCRIBE_CURRENT_CHILD_WORK'}:
            raise
        issues.append(dict(field='attention.child_working_turn_ids', reason=str(error),
                           action='DISCARDED_NOT_COMMITTED'))
        clean['attention']['child_working_turn_ids'] = []
    # Re-run every unchanged core and metadata validator on the effective result.
    # A second, independent fault must never be masked by a recoverable annotation.
    validate_reasoning(clean, snapshot)
    return clean, issues


def validate_guidance(result, snapshot):
    attentive=result.get('schema_version')=='guidance.v1.5'
    feedback=result.get('schema_version') in ('guidance.v1.4','guidance.v1.5')
    contextual=result.get('schema_version') in ('guidance.v1.3','guidance.v1.4','guidance.v1.5')
    live = is_live_contract(result.get('schema_version'))
    validate(result, ATTENTIVE_GUIDANCE_SCHEMA if attentive else FEEDBACK_GUIDANCE_SCHEMA if feedback else CONTEXT_GUIDANCE_SCHEMA if contextual else LIVE_GUIDANCE_SCHEMA if live else GUIDANCE_SCHEMA)
    if result['state_version'] != snapshot['state_version']:
        raise ValueError('REASONING_STATE_VERSION_MISMATCH')
    cited_sources(snapshot, result['safeguards'])
    if contextual:
        ids=result['safeguards']['context_source_ids']
        manifest={r['context_source_id']:r for r in snapshot.get('context_source_manifest',[])}
        evidence={r['id']:r for r in snapshot.get('historical_evidence',[])}
        if ids and not snapshot['controls'].get('context_consent_active'):
            raise ValueError('CONTEXT_CONSENT_REQUIRED')
        if len(ids)!=len(set(ids)) or any(cid not in manifest for cid in ids):
            raise ValueError('INVALID_HISTORICAL_SOURCE')
        for cid in ids:
            for source in manifest[cid]['source_refs']:
                row=evidence.get(source['source_id'])
                if row is None or row['revision']!=source['revision']:
                    raise ValueError('HISTORICAL_SOURCE_REVISION_MISMATCH')
    turns = {t['turn_id']:t for t in snapshot['session_evidence']
             if t['transcript_status'] in ('FINAL','CORRECTED')}
    if live:
        for key in ('context_update','knowledge_request'):
            item = result[key]
            if item is not None and (len(set(item['evidence_turn_ids'])) != len(item['evidence_turn_ids']) or
                    any(tid not in turns or not reliable_turn(turns[tid],
                        soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial', False))
                        for tid in item['evidence_turn_ids'])):
                raise ValueError('INVALID_RUNTIME_EVIDENCE')
        retire = result['retire_display_id']
        if retire is not None and retire != (snapshot.get('active_guidance') or {}).get('display_id'):
            raise ValueError('INVALID_CARD_RETIREMENT')
        lookup = result['knowledge_request']
        parallel_reference = (snapshot.get('workspace_lookup_enabled') is True and
                              not result['safeguards']['requires_verified_knowledge'])
        if lookup and ((result['guidance'] is not None and not parallel_reference)
                       or result['safeguards']['participation_boundary_turn_ids']):
            raise ValueError('UNNECESSARY_OR_UNSAFE_LOOKUP')
        if lookup and not parallel_reference:
            import re
            query = lookup['question']
            private_terms = [snapshot.get('session_id',''), *snapshot.get('private_terms', [])]
            if (re.search(r'@|https?://|\b\d{3}[-. ]\d{3}[-. ]\d{4}\b', query) or
                    any(isinstance(term,str) and len(term) >= 3 and term.lower() in query.lower()
                        for term in private_terms if term)):
                raise ValueError('IDENTIFYING_LOOKUP_QUERY')
    boundary = result['safeguards']['participation_boundary_turn_ids']
    if feedback:
        from .learning import validate_learning_update
        validate_learning_update(result, snapshot)
    if attentive:
        from .attention import validate_attention
        validate_attention(result,snapshot)
    if len(set(boundary)) != len(boundary):
        raise ValueError('DUPLICATE_BOUNDARY_EVIDENCE')
    if any(tid not in turns or turns[tid]['speaker'] != 'CHILD' for tid in boundary):
        raise ValueError('INVALID_PARTICIPATION_BOUNDARY_EVIDENCE')
    guidance = result['guidance']
    if guidance is None:
        return
    if not guidance['message'].strip():
        raise ValueError('EMPTY_GUIDANCE')
    if len(set(guidance['evidence_turn_ids'])) != len(guidance['evidence_turn_ids']):
        raise ValueError('DUPLICATE_GUIDANCE_EVIDENCE')
    for tid in guidance['evidence_turn_ids']:
        if tid not in turns:
            raise ValueError('INVALID_GUIDANCE_EVIDENCE')
        turn = turns[tid]
        if turn['speaker'] not in ('PARENT','CHILD'):
            raise ValueError('UNCERTAIN_SPEAKER_EVIDENCE')
        if turn.get('asr_confidence') is not None and turn['asr_confidence'] < .45:
            raise ValueError('UNCERTAIN_TRANSCRIPT_EVIDENCE')
        if (turn.get('input_kind') == 'ADULT_AUDIO' and turn.get('asr_confidence') is None
                and not reliable_turn(turn,
                    soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial', False))):
            raise ValueError('UNMEASURED_TRANSCRIPT_EVIDENCE')
    pivot = (snapshot.get('discussion_boundary') or {}).get('turn_id')
    if pivot and 'guidance_stack' in snapshot and not boundary and not snapshot['controls'].get('manual_request'):
        # A prior exchange can illuminate the new question. At least one cited
        # turn must connect a freshly issued point to that question.
        since = False
        for turn in snapshot['session_evidence']:
            since = since or turn['turn_id'] == pivot
            if since and turn['turn_id'] in guidance['evidence_turn_ids']:
                break
        else:
            raise ValueError('GUIDANCE_HAS_NO_CURRENT_INQUIRY_EVIDENCE')
    if attentive:
        from .reported_evidence import corroborated_testimony
        if not corroborated_testimony(guidance['message'], [turns[tid] for tid in guidance['evidence_turn_ids']]):
            raise ValueError('UNSUPPORTED_REPORTED_EVENT')
