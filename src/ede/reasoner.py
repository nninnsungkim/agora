"""교체 가능한 단일 Reasoner. offline은 규칙 기반 개발 도구이며 실제 AI 성능이 아니다."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from threading import Lock
from typing import Protocol
from urllib.request import Request
from urllib.error import HTTPError, URLError
import json
import os
import re

from .contracts import REASONING_SCHEMA
from .provider_transport import urlopen
from .usage_cost import estimate, measured_session

PROMPT_PATH = Path(__file__).with_name("coaching_prompt.txt")


class Reasoner(Protocol):
    mode: str
    def reason(self, snapshot: dict) -> dict: ...


def blank_reasoning(snapshot, reason="지금은 대화의 흐름을 지켜봅니다."):
    return dict(state_version=snapshot["state_version"], observations=[], proposals=[],
        opportunity={"class": "NONE", "why_now": reason, "why_not_wait": "",
                     "supporting_evidence": [], "counterevidence": [], "confidence": "LOW"},
        recommendation="WAIT")


def proposal(snapshot, intent, instruction, evidence, question="", kind="ACTION_OPTIONS"):
    return dict(intervention_type=kind, intent=intent, parent_instruction=instruction,
        suggested_question=question, evidence_turn_ids=evidence,
        state_version=snapshot["state_version"], preconditions=[], contraindications=[])


class OfflineReasoner:
    mode = "OFFLINE_HEURISTIC"

    def reason(self, snapshot):
        # 사례 ID·기대값·정답 파일에 접근하지 않는다. 한국어의 제한된 표면 신호만 처리.
        result = blank_reasoning(snapshot)
        turns = snapshot["session_evidence"]
        if not turns:
            return result
        observations = result["observations"]

        def observe(tag, evidence, status="OBSERVED"):
            observations.append(dict(tag=tag, status=status, evidence_turn_ids=evidence,
                                     alternative_interpretations=[]))

        requested = []
        for i, t in enumerate(turns):
            text, tid = t["text"], t["turn_id"]
            prev = turns[i - 1] if i else None
            if t["speaker"] == "CHILD":
                if "?" in text:
                    observe("CHILD:QUESTION", [tid])
                if re.search(r"설명해\s?줘|알려\s?줘|힌트.*줘|도와\s?줘", text):
                    observe("CHILD:HELP_REQUEST", [tid])
                    requested.append(tid)
                if re.search(r"만약|었으면|았다면|이라면|이면.*까", text):
                    observe("CHILD:HYPOTHESIS", [tid])
                if re.search(r"다른 (규칙|방법|생각)|그럼.*쓸까", text):
                    observe("CHILD:ALTERNATIVE", [tid])
                if re.search(r"꼭.*아니|아니야\.|생각이 바뀌|다르게 생각", text):
                    observe("CHILD:REVISION", [tid])
                if re.search(r"수도 있으니까|예외|경우에는", text):
                    observe("CHILD:COUNTEREXAMPLE", [tid])
                if re.search(r"없어야|나쁘다고|나쁜 곳|나쁜 사람이", text):
                    observe("CHILD:CLAIM", [tid])
                if re.search(r"니까|왜냐|때문|잖아", text):
                    observe("CHILD:REASON", [tid])
                if re.search(r"그만하고 싶|그만할래|그만 하|stop", text, re.I):
                    observe("CHILD:EXPLICIT_STOP", [tid])
                if re.search(r"잠깐.*생각|내가.*(그려|해).*볼게|잠깐만", text):
                    observe("CHILD:THINKING_SPACE", [tid])
            elif t["speaker"] == "PARENT":
                if re.search(r"왜.*(생각|느껴)|어떻게.*생각", text):
                    observe("PARENT:FOLLOW_UP_QUESTION", [tid])
                if re.search(r"거구나|그렇구나|해서 그렇구나", text):
                    observe("PARENT:REFLECTION_OR_PARAPHRASE", [tid])
                if re.search(r"천천히|계속 말|더 말|^응[, .]|^좋아[.!]?$", text):
                    observe("PARENT:ACKNOWLEDGMENT", [tid])
                if re.search(r"답답하구나|속상하|힘들었|짜증.*구나", text):
                    observe("PARENT:VALIDATION", [tid])
                if re.search(r"맞지\?|겠지\?|왕이지\?", text):
                    observe("PARENT:LEADING_QUESTION", [tid])
                if re.search(r"었지\?|겠지\?|왕이지\?", text):
                    observe("PARENT:CLOSED_QUESTION", [tid])
                if len(text) > 38 or re.search(r"방법이야|필요해|때문에.*거야", text):
                    observe("PARENT:EXPLANATION", [tid])
                unfinished = prev and prev["speaker"] == "CHILD" and prev["text"].rstrip().endswith("...")
                takeover = re.search(r"내가 정답|일단 설명|이 이야기도 들어|다음 문제", text)
                if prev and prev["speaker"] == "CHILD" and takeover and (
                        unfinished or t.get("overlap_ms", 0) > 300):
                    observe("PARENT:INTERRUPTION", [prev["turn_id"], tid])
                if re.search(r"내가 정답|다음 문제", text) and unfinished:
                    observe("PARENT:PREMATURE_CORRECTION", [prev["turn_id"], tid])
                if re.search(r"다음 문제|일단.*마무리", text):
                    observe("PARENT:TOPIC_REDIRECTION", [tid])

        latest = turns[-1]
        recent_ids = {t["turn_id"] for t in turns[-4:]}
        recent = [o for o in observations if set(o["evidence_turn_ids"]) & recent_ids]
        tags = {o["tag"] for o in recent}

        def offer(intent, text, evidence, question="", kind="ACTION_OPTIONS"):
            result["proposals"].append(proposal(snapshot, intent, text, evidence, question, kind))

        evidence = [latest["turn_id"]]
        why = ""
        manual = snapshot["controls"]["manual_request"]
        if "CHILD:EXPLICIT_STOP" in tags or snapshot["controls"]["child_wants_stop"]:
            # 아이가 멈추기를 원하면 질문을 추가하지 않는다.
            why = "아이가 중단 의사를 표현했습니다."
            offer("SUPPORT_CLOSURE", "아이의 뜻을 존중하고 오늘 대화를 마무리해 주세요.", evidence)
        elif "PARENT:INTERRUPTION" in tags or "PARENT:PREMATURE_CORRECTION" in tags:
            why = "아이의 미완성 발언 뒤에 부모의 설명이 이어졌습니다."
            evidence = list(dict.fromkeys(e for o in recent if o["tag"] in (
                "PARENT:INTERRUPTION", "PARENT:PREMATURE_CORRECTION") for e in o["evidence_turn_ids"]))
            offer("PROTECT_CHILD_AGENCY", "아이의 생각을 먼저 끝까지 들어보세요.", evidence,
                  "아까 하려던 이야기를 더 들려줄래?")
            offer("IMPROVE_LISTENING", "방금 들은 부분을 되짚고 뜻을 확인해 보세요.", evidence,
                  "내가 이해한 게 맞는지 이야기해 줄래?")
        elif sum(o["tag"] == "PARENT:LEADING_QUESTION" for o in recent) >= 2:
            why = "최근 질문들이 부모가 예상한 답으로 좁혀지고 있습니다."
            evidence = list(dict.fromkeys(e for o in recent if o["tag"] == "PARENT:LEADING_QUESTION"
                                          for e in o["evidence_turn_ids"]))
            offer("INVITE_CHILD_PARTICIPATION", "답을 정하지 않은 질문으로 바꿔보세요.", evidence,
                  "너는 이 상황을 어떻게 보고 있어?")
            offer("INVITE_CHILD_PARTICIPATION", "아이가 궁금한 점을 고를 기회를 주세요.", evidence,
                  "이 이야기에서 네가 더 알고 싶은 건 뭐야?")
        elif latest["speaker"] == "CHILD" and re.search(r"힌트.*줘|도와\s?줘", latest["text"]):
            why = "아이가 구체적인 도움을 요청했습니다."
            offer("SUPPORT_PERSISTENCE", "가장 어려운 부분 하나를 함께 골라보세요.", evidence,
                  "어느 부분부터 같이 해 볼까?")
            offer("SCAFFOLD_THINKING", "정답 대신 작은 단계 하나를 시도해 보세요.", evidence,
                  "지금 해 볼 수 있는 가장 작은 방법은 뭘까?")
        elif manual:
            why = "부모가 코칭을 직접 요청했습니다."
            offer("DEEPEN_REASONING", "아이의 생각을 이해할 이유를 물어보세요.", evidence,
                  "그렇게 생각한 이유를 더 들려줄래?")
            offer("EXPAND_POSSIBILITIES", "조건 하나를 바꾸어 상상해 보세요.", evidence,
                  "한 가지 규칙이 달라지면 어떻게 될까?")
        elif latest["speaker"] == "CHILD" and len(turns) >= 2 and re.match(
                r"^(맞아|응|그래)[,.!\s]", latest["text"]):
            parent_id = turns[-2]["turn_id"]
            if any(o["tag"] == "PARENT:REFLECTION_OR_PARAPHRASE" and parent_id in
                   o["evidence_turn_ids"] for o in recent):
                why = "부모가 아이의 말을 되짚었고, 아이가 그 뜻이 맞다고 확인했습니다."
                evidence = [parent_id, latest["turn_id"]]
                offer("REINFORCE_PARENT_PRACTICE", "아이의 말을 되짚어 서로 이해한 내용이 맞는지 확인했어요.",
                      evidence, kind="POSITIVE_FEEDBACK")
        # 일반 발언은 보수적으로 WAIT. 관찰된 라벨만으로 자동 제안을 만들지 않는다.
        if result["proposals"]:
            result["recommendation"] = "SHOW"
            result["opportunity"] = {"class": "DIRECT_PARENT_REQUEST" if manual else "PARENT_COACHING",
                "why_now": why, "why_not_wait": "방금 확인된 상황에 맞는 짧은 행동을 부모가 선택할 수 있습니다.",
                "supporting_evidence": evidence, "counterevidence": requested,
                "confidence": "MEDIUM"}
        else:
            result["opportunity"]["counterevidence"] = requested
            if not any(latest["turn_id"] in o["evidence_turn_ids"] for o in observations):
                observe("OTHER", [latest["turn_id"]], "UNDETERMINED")
        return result


class ProviderError(RuntimeError):
    pass


class OpenAIReasoner:
    supports_role_attribution = True
    supports_joint_live_state = True
    short_references = True
    mode = "REAL_LLM"

    def __init__(self, *, allow_paid_api=False, max_calls=100, prompt_path=None, output_schema=None,
                 model=None, reasoning_effort=None, stream=False, max_output_tokens=4000, compact_input=False):
        if not allow_paid_api:
            raise ValueError("실제 API에는 --allow-paid-api 비용 승인이 필요합니다.")
        self.api_key = os.environ.get("OPENAI_API_KEY", "")
        self.model = model or os.environ.get("EDE_MODEL", "")
        if reasoning_effort not in (None, 'none', 'low', 'medium', 'high', 'xhigh'):
            raise ValueError('Unsupported reasoning effort.')
        self.reasoning_effort = reasoning_effort
        self.stream = bool(stream)
        self.max_output_tokens = max_output_tokens
        self.compact_input = compact_input
        if not self.api_key or not self.model:
            raise ValueError("OPENAI_API_KEY와 EDE_MODEL 환경변수를 설정하세요.")
        self.timeout = float(os.environ.get("EDE_TIMEOUT_SECONDS", "15"))
        if not 0 < self.timeout <= 120:
            raise ValueError("timeout 범위는 0~120초입니다.")
        self.max_calls, self.calls, self.telemetry = max_calls, 0, []
        from .session_budget import SessionBudget
        budget_path = os.environ.get('AGORA_SESSION_BUDGET_DB')
        self.session_budget = SessionBudget(budget_path) if budget_path else None
        self.hosted_budget = None
        self._live_accounts = {}
        self._budget_lock = Lock()
        self.prompt = Path(prompt_path or PROMPT_PATH).read_text(encoding="utf-8")
        self.prompt_hash = sha256(self.prompt.encode()).hexdigest()
        self.output_schema = output_schema or REASONING_SCHEMA

    def check_connection(self):
        """Key-free HTTPS reachability check, not a model/billing validation."""
        try:
            request = Request('https://api.openai.com/v1/models', method='HEAD')
            try:
                with urlopen(request, timeout=5):
                    pass
            except HTTPError as error:
                reachable = error.code in (401, 405)
                error.close()
                if not reachable:
                    return dict(enabled=False, code='COACH_API_UNAVAILABLE',
                        message='OpenAI is not reachable for coaching. Try checking the connection again.')
            return dict(enabled=True, code='NETWORK_REACHABLE_NOT_MODEL_VALIDATED',
                message='Coaching connection reachable. Model access is checked when coaching runs.')
        except (URLError, TimeoutError, OSError):
            return dict(enabled=False, code='COACH_CONNECTION_FAILED',
                message='Live coaching cannot connect to OpenAI. Allow api.openai.com in your network or security settings, then check again. Recording has not started.')

    def reason(self, snapshot):
        return self.request(snapshot, prompt=self.prompt, output_schema=self.output_schema,
                            max_output_tokens=self.max_output_tokens)

    def session_accounting(self, session_id):
        with self._budget_lock:
            account = self._live_accounts.get(session_id)
            return (account['reserved'], list(account['finished'])) if account else (0, [])

    def request(self, snapshot, *, prompt, output_schema, max_output_tokens, task='COACHING', reasoning_effort=None,
                photo=None, model=None, on_dispatch=None, on_usage=None):
        """Shared transport and paid-call budget for generation and relevance."""
        effort = self.reasoning_effort if reasoning_effort is None else reasoning_effort
        final_plan = task == 'PLANNING_FINAL'
        if effort not in (None, 'none', 'low', 'medium', 'high', 'xhigh') and not (final_plan and effort == 'max'):
            raise ValueError('Unsupported reasoning effort.')
        planning = final_plan or task in ('PLANNING_DIALOGUE', 'PLANNING_FIELD_EDIT')
        billing_session = None if planning else measured_session()
        wire, decoder = snapshot, {}
        if self.compact_input and self.short_references and task in ('COACHING', 'LIVE_CARD', 'LIVE_LEDGER'):
            from .references import pack_turn_references
            wire, decoder = pack_turn_references(snapshot)
        if self.compact_input and task == 'LIVE_LEDGER':
            from .references import pack_ledger_evidence
            wire = pack_ledger_evidence(wire)
        capped = bool(self.session_budget and (billing_session or task in (
            'PRESESSION_PREPARATION', 'SESSION_REVIEW', 'LIVE_CARD', 'LIVE_LEDGER', 'DISCUSSION_SCOPE',
            'SPEAKER_ATTRIBUTION')))
        if capped and self.compact_input and task == 'LIVE_CARD' and 'move' in output_schema.get('properties', {}):
            from .live_turn_update import compact_repeated_text
            wire = compact_repeated_text(wire)
        if capped and task == 'SESSION_REVIEW':
            from .session_budget import compact_review
            wire = compact_review(wire)
        if capped and task == 'DISCUSSION_SCOPE':
            from .discussion_scope import compact_scope_evidence
            wire = compact_scope_evidence(wire)
        serialized=json.dumps(wire, ensure_ascii=False,separators=(',',':')) if self.compact_input else json.dumps(wire,ensure_ascii=False)
        body = dict(model=model or self.model, store=False, instructions=prompt,
                    input=serialized, max_output_tokens=max_output_tokens,
                    text={"format": {"type": "json_schema", "name": "coaching_reasoning_v01",
                                     "schema": output_schema, "strict": True}})
        if photo is not None:
            body['input'] = [dict(role='user', content=[
                dict(type='input_text', text=serialized),
                dict(type='input_image', image_url=photo, detail='high'),
            ])]
        if planning:
            body.update(service_tier='default', prompt_cache_options={'mode':'explicit'})
        elif self.stream and not capped:
            body['stream'] = True
        if effort is not None:
            body['reasoning'] = {'effort': effort}
        if capped:
            # Parents only receive complete, validated JSON. A completed HTTP
            # response also includes metering on incomplete structured output.
            body.update(model=self.session_budget.model, service_tier='default')
            if task in ('DISCUSSION_SCOPE', 'SESSION_REVIEW'):
                # These changing evidence packets had no cache reads in the
                # four matched pilot replays. Avoid paying to write each suffix.
                body['prompt_cache_options'] = {'mode': 'explicit'}
            if task == 'LIVE_CARD' and 'move' in output_schema.get('properties', {}):
                # The compact combined result also has to fit its state fields.
                body['max_output_tokens'] = max(max_output_tokens, 720)
        req = Request("https://api.openai.com/v1/responses", data=json.dumps(body).encode(),
                      headers={"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"})
        started = perf_counter()
        record = dict(requested_model=body['model'], prompt_hash=sha256(prompt.encode()).hexdigest(), task=task,
                      state_version=snapshot["state_version"], reasoning_effort=effort,
                      input_bytes=len(serialized.encode('utf-8')),compact_input=self.compact_input)
        if decoder:
            record['reference_encoding'] = 'OPAQUE_TURN_ALIASES_V1'
            record['aliased_turn_count'] = len(decoder)
        if billing_session:
            record['billing_session'] = billing_session
        reservation = None
        hosted_reservation = None
        # A refused spend reservation sends nothing and must not consume a shared
        # provider call or another household's allowance. Release before networking.
        with self._budget_lock:
            if self.max_calls is not None and self.calls >= self.max_calls:
                raise ProviderError("CALL_BUDGET_EXHAUSTED")
            if capped:
                from .session_budget import BudgetUnavailable
                try:
                    reservation = self.session_budget.reserve(billing_session, task, body)
                except BudgetUnavailable as exc:
                    raise ProviderError(str(exc)) from None
            if self.hosted_budget and not (planning and on_usage):
                from ..family.planning_budget import PlanningLimit
                budget, family = self.hosted_budget
                try:
                    hosted_reservation = budget.reserve_hosted_text(family, body, len(req.data))
                except PlanningLimit as exc:
                    raise ProviderError(str(exc)) from None
            self.calls += 1
            if billing_session:
                account = self._live_accounts.setdefault(billing_session, {'reserved':0, 'finished':[]})
                account['reserved'] += 1
        try:
            if on_dispatch is not None:
                on_dispatch()
            with urlopen(req, timeout=max(120, self.timeout) if final_plan else self.timeout) as response:
                reused = getattr(response, 'agora_connection_reused', None)
                if isinstance(reused, bool):
                    record['https_connection_reused'] = reused
                content_type = getattr(response, 'headers', {}).get('Content-Type', '')
                if 'text/event-stream' in content_type:
                    from .streaming import completed_response
                    record['transport'] = 'RESPONSES_SSE'
                    try:
                        payload = completed_response(response, record, started)
                    except (ValueError, KeyError, TypeError):
                        raise ProviderError('PROVIDER_STREAM_ERROR') from None
                else:
                    record['transport'] = 'JSON_RESPONSE_TO_STREAM_REQUEST' if self.stream else 'JSON'
                    payload = json.load(response)
            record.update(model=payload.get("model"), usage=payload.get("usage", {}),
                          response_id=payload.get("id"), status=payload.get("status"))
            if 'service_tier' in payload:
                record['service_tier'] = payload['service_tier']
            if payload.get("status") != "completed":
                details = payload.get('incomplete_details')
                if isinstance(details, dict) and details.get('reason') in ('max_output_tokens', 'content_filter'):
                    record['incomplete_reason'] = details['reason']
                raise ProviderError("INCOMPLETE_PROVIDER_RESPONSE")
            texts = []
            for item in payload.get("output", []):
                for content in item.get("content", []):
                    if content.get("type") == "refusal":
                        raise ProviderError("PROVIDER_REFUSAL")
                    if content.get("type") == "output_text":
                        texts.append(content["text"])
            output = json.loads("".join(texts))
            if decoder:
                from .references import restore_turn_references
                output = restore_turn_references(output, decoder)
            return output
        except ProviderError as error:
            record["error"] = str(error)
            raise
        except HTTPError as error:
            record["error"] = f"PROVIDER_HTTP_{error.code}"
            # Keep machine-readable causes, never the body/message (which can
            # contain request text, account details, or credentials).
            try:
                raw = error.read(16385)
                if len(raw) <= 16384:
                    detail = json.loads(raw).get('error', {})
                    if isinstance(detail, dict):
                        for field in ('type', 'code'):
                            value = detail.get(field)
                            if isinstance(value, str) and re.fullmatch(r'[a-z][a-z_]{0,79}', value):
                                record['provider_error_' + field] = value
                retry_after = error.headers.get('Retry-After', '') if error.headers else ''
                if re.fullmatch(r'[0-9]{1,6}(\.[0-9]{1,3})?', retry_after):
                    record['retry_after_seconds'] = float(retry_after)
            except (ValueError, TypeError, AttributeError, OSError):
                pass
            finally:
                error.close()
            raise ProviderError(record["error"]) from None
        except (URLError, TimeoutError, OSError) as exc:
            record["error"] = "PROVIDER_CONNECTION_ERROR"
            record['connection_error_type'] = type(getattr(exc,'reason',exc)).__name__
            raise ProviderError(record["error"]) from None
        except (ValueError, KeyError, TypeError):
            record["error"] = "PROVIDER_INVALID_JSON"
            raise ProviderError(record["error"]) from None
        finally:
            record["request_elapsed_ms"] = round((perf_counter() - started) * 1000, 3)
            record.update(estimate(record, self.model, text_only=photo is None))
            if reservation is not None:
                # Use catalog pricing for the ceiling, even when analytics uses a
                # customer-specific display rate. No usage means the hold stands.
                bounded = estimate(record, self.model, text_only=True, standard_only=True)
                self.session_budget.settle(reservation, bounded['estimated_cost_usd'])
            if hosted_reservation is not None:
                standard = estimate(record, self.model, text_only=photo is None, standard_only=True)
                budget.settle_hosted(family, hosted_reservation, standard['estimated_cost_usd'])
            with self._budget_lock:
                self.telemetry.append(record)
                if billing_session:
                    account['finished'].append(record)
            if on_usage is not None:
                on_usage(record)


def make_reasoner(provider="offline", *, allow_paid_api=False, max_calls=100):
    if provider == "offline":
        return OfflineReasoner()
    if provider == "openai":
        return OpenAIReasoner(allow_paid_api=allow_paid_api, max_calls=max_calls)
    raise ValueError("지원 공급자는 offline, openai입니다.")
