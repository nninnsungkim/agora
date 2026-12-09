"""정책/이벤트/어댑터 엔지니어링 검증. Fixture 출력은 교육 성능이 아니다."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import json
import os
import unittest

from src.ede.contracts import validate_reasoning
from src.ede.engine import Engine
from src.ede.evaluate import import_case, load_harness, read_jsonl
from src.ede.reasoner import (OfflineReasoner, OpenAIReasoner, ProviderError,
                              blank_reasoning, proposal)
from src.ede.state import ConversationState


class FixtureReasoner:
    mode = "TEST_FIXTURE_NOT_AI"
    def __init__(self, count=2, kind="ACTION_OPTIONS"):
        self.count, self.kind, self.calls = count, kind, 0

    def reason(self, snap):
        self.calls += 1
        r = blank_reasoning(snap)
        tid = snap["latest_turn"]["turn_id"]
        r["observations"] = [dict(tag="OTHER", status="OBSERVED", evidence_turn_ids=[tid], alternative_interpretations=[])]
        r["opportunity"].update({"class": "PARENT_COACHING", "why_now": "테스트 근거",
            "why_not_wait": "테스트 도움", "supporting_evidence": [tid], "confidence": "HIGH"})
        r["recommendation"] = "SHOW"
        r["proposals"] = [proposal(snap, f"OPEN_INTENT_{i}", f"테스트 {snap['now_ms']} 접근 {i}",
            [tid], kind=self.kind) for i in range(self.count)]
        return r


def engine(reasoner=None, consent=True):
    state = ConversationState("test")
    state.controls["consent_active"] = consent
    e = Engine(state, reasoner or FixtureReasoner())
    if consent:
        e.push(event("one", "아이가 한 말"))
    return e


def event(tid, text, kind="TRANSCRIPT_FINAL", speaker="CHILD", start=0, end=0):
    return dict(event_type=kind, turn_id=tid, text=text, speaker=speaker, start_ms=start, end_ms=end)


class GovernorTests(unittest.TestCase):
    def test_unconnected_knowledge_does_not_block_an_independent_thinking_prompt(self):
        class Mixed(FixtureReasoner):
            def reason(self, snapshot):
                result = super().reason(snapshot)
                result['proposals'][0]['intervention_type'] = 'KNOWLEDGE_SUPPORT'
                return result
        decision = engine(Mixed()).decide(0)
        self.assertEqual(decision['decision'], 'SHOW')
        self.assertEqual(len(decision['proposals']), 1)
        self.assertEqual(decision['proposals'][0]['intervention_type'], 'ACTION_OPTIONS')

    def test_multi_options_count_as_one_set(self):
        e = engine()
        self.assertEqual(e.decide(0)["decision"], "SHOW")
        self.assertEqual(len(e.state.display_history), 1)
        self.assertEqual(len(e.state.active_card["proposals"]), 2)

    def test_rate_mixed_feedback_exact_boundary_manual(self):
        e = engine()
        for i in range(10):
            e.push(event(f"t{i}", f"말 {i}", speaker="PARENT"))
            e.reasoner.kind = "POSITIVE_FEEDBACK" if i % 2 else "CORRECTIVE_FEEDBACK"
            self.assertEqual(e.decide(i)["decision"], "SHOW")
        e.push(event("next", "새 발언", speaker="PARENT"))
        self.assertEqual(e.decide(59999)["decision"], "SUPPRESS")
        self.assertEqual(e.decide(59999, manual_request=True)["decision"], "MANUAL_RESPONSE")
        self.assertEqual(sum(r["automatic"] for r in e.state.display_history), 10)
        e.push(event("after_manual", "다음 발언", speaker="PARENT"))
        self.assertEqual(e.decide(60000)["decision"], "SHOW")

    def test_future_history_is_not_in_window(self):
        e = engine()
        e.state.display_history = [dict(automatic=True, displayed_at_ms=500,
            invalidated=False, proposals=[]) for _ in range(10)]
        self.assertEqual(e.decide(0)["decision"], "SHOW")

    def test_pause_and_consent_block_even_manual_no_reasoner_call(self):
        for kwargs in ({"paused": True}, {"consent_active": False}):
            e = engine()
            e.controls(**kwargs)
            self.assertEqual(e.decide(0, manual_request=True)["decision"], "SUPPRESS")
            self.assertEqual(e.reasoner.calls, 0)
            with self.assertRaises(ValueError):
                e.push(event("no", "금지된 입력"))

    def test_safety_is_separate_no_general_coaching(self):
        e = engine()
        e.controls(safety_event=True)
        p = e.decide(0)
        self.assertEqual(p["decision"], "SAFETY_HANDOFF")
        self.assertFalse(p["displayed"])
        self.assertEqual(e.reasoner.calls, 0)

    def test_partial_then_final(self):
        e = engine()
        e.push(event("partial", "아직", "TRANSCRIPT_PARTIAL", end=10))
        self.assertEqual(e.decide(10)["decision"], "DEFER")
        self.assertEqual(e.reasoner.calls, 0)
        e.push(event("partial", "아직 생각하는 중이야", end=20))
        self.assertEqual(e.state.turns["partial"]["transcript_version"], 2)
        self.assertEqual(e.decide(20)["decision"], "SHOW")
        with self.assertRaises(ValueError):
            e.push(event("partial", "늦은 잠정 전사", "TRANSCRIPT_PARTIAL"))

    def test_child_speaking_and_uncertain_speaker_defer_manual_too(self):
        e = engine(OfflineReasoner())
        e.controls(child_is_speaking=True)
        self.assertEqual(e.decide(0, manual_request=True)["decision"], "DEFER")
        e.controls(child_is_speaking=False)
        e.push(event("unknown", "누구 말인지 모름", speaker="UNKNOWN"))
        self.assertEqual(e.decide(0)["decision"], "DEFER")

    def test_no_meaningless_padding_and_exact_duplicates(self):
        e = engine(FixtureReasoner(count=1))
        self.assertEqual(len(e.decide(0)["proposals"]), 1)
        e = engine()
        c = e.prepare(0)
        c["reasoning"]["proposals"][1] = deepcopy(c["reasoning"]["proposals"][0])
        self.assertEqual(len(e.commit(c, 0)["proposals"]), 1)

    def test_same_evidence_feedback_is_not_repeated(self):
        e = engine()
        e.decide(0)
        self.assertEqual(e.decide(10)["reason_codes"], ["DUPLICATE_OR_ALREADY_ASKED"])

    def test_parent_question_is_not_repeated(self):
        e = engine()
        e.push(event("parent", "왜 그렇게 생각해?", speaker="PARENT"))
        self.assertEqual(e.decide(0)["decision"], "WAIT")
        e.push(event("child", "이유가 있어"))
        c = e.prepare(0)
        for p in c["reasoning"]["proposals"]:
            p["suggested_question"] = "왜 그렇게 생각해?"
        self.assertEqual(e.commit(c, 0)["reason_codes"], ["DUPLICATE_OR_ALREADY_ASKED"])

    def test_child_stop_blocks_nonclosure_actions(self):
        e = engine()
        e.controls(child_wants_stop=True)
        self.assertEqual(e.decide(0, manual_request=True)["reason_codes"], ["RESPECT_CHILD_STOP"])


class RevisionTests(unittest.TestCase):
    def test_correction_invalidates_delayed_candidate_preserves_history(self):
        e = engine()
        e.decide(0)
        pending = e.prepare(1)
        e.push(event("one", "정정된 발언", "TRANSCRIPT_CORRECTED"))
        self.assertEqual(e.state.events[0]["text"], "아이가 한 말")
        self.assertTrue(e.state.display_history[0]["invalidated"])
        self.assertIsNone(e.state.active_card)
        self.assertEqual(e.state.observations, [])
        self.assertEqual(e.commit(pending, 2)["reason_codes"], ["STALE_STATE_INVALIDATED"])
        self.assertEqual(e.decide(3)["decision"], "SHOW")

    def test_speaker_reassigned_rebuilds_parent_and_child_tracks(self):
        e = engine(OfflineReasoner())
        e.push(event("one", "부모의 말", "SPEAKER_REASSIGNED", speaker="PARENT"))
        snap = e.state.snapshot(0)
        self.assertEqual(len(snap["tracks"]["parent"]), 1)
        self.assertFalse(snap["tracks"]["child"])
        self.assertEqual(e.state.events[0]["speaker"], "CHILD")

    def test_full_replay_preserves_all_evidence_then_early_turn_correction(self):
        raw = json.loads(Path("evaluations/ede_v05/full_conversation_replay_FC01.json").read_text(encoding="utf-8"))
        state = ConversationState("replay")
        state.controls["consent_active"] = True
        e = Engine(state, OfflineReasoner())
        for t in raw["turns"]:
            e.push(dict(t, event_type="TRANSCRIPT_FINAL"))
            e.decide(t["end_ms"])
        self.assertEqual(len(state.snapshot(627500)["session_evidence"]), 55)
        self.assertLess(len(state.snapshot(627500)["recent_turns"]), 55)
        pending = e.prepare(627500)
        original = raw["turns"][1]
        e.push(dict(original, text="돈이 아닌 도구를 말한 거야", event_type="TRANSCRIPT_CORRECTED"))
        self.assertEqual(e.commit(pending, 627501)["decision"], "SUPPRESS")
        self.assertEqual(len(state.turns), 55)
        e.decide(627502)
        self.assertTrue(all("FC01_t02" not in o["evidence_turn_ids"] or o["tag"] != "CHILD:HYPOTHESIS"
                            for o in state.observations))

    def test_family_context_uses_ongoing_consent_without_item_approval(self):
        e = engine()
        e.state.family_context = [dict(record_kind='PARENT_PHILOSOPHY', text='Let them try first.'),
                                  dict(record_kind='CHILD_CONTEXT', text='Learning fractions this week.')]
        self.assertEqual(e.state.snapshot(0)['family_context'], [])
        e.controls(context_consent_active=True)
        self.assertEqual(len(e.state.snapshot(0)['family_context']), 2)
        e.controls(context_consent_active=False)
        self.assertEqual(e.state.snapshot(0)['family_context'], [])


class ContractTests(unittest.TestCase):
    def test_malformed_or_unknown_evidence_fail_closed(self):
        for corrupt in (lambda r: r.pop("observations"),
                        lambda r: r["proposals"][0].update(evidence_turn_ids=["made_up"]),
                        lambda r: r["proposals"][0].update(evidence_turn_ids=[])):
            e = engine()
            valid = e.reasoner.reason(e.state.snapshot(0))
            corrupt(valid)
            with patch.object(e.reasoner, "reason", return_value=valid):
                p = e.decide(0)
                self.assertEqual(p["decision"], "SUPPRESS")
                self.assertEqual(p["error"], "INVALID_REASONER_OUTPUT")

    def test_stale_proposal_version_and_unsupported_conditions_block(self):
        e = engine()
        for key, value, code in (("state_version", 0, "STALE_PROPOSAL_INVALIDATED"),
                                 ("preconditions", ["unknown"], "UNSUPPORTED_CANDIDATE_CONDITION")):
            c = e.prepare(0)
            c["reasoning"]["proposals"][0][key] = value
            self.assertEqual(e.commit(c, 0)["reason_codes"], [code])

    def test_old_candidate_expires_even_when_state_has_not_changed(self):
        e = engine()
        candidate = e.prepare(0)
        self.assertEqual(e.commit(candidate, 10001)["reason_codes"], ["CANDIDATE_EXPIRED"])
        self.assertEqual(e.state.display_history, [])

    def test_positive_feedback_requires_parent_evidence(self):
        e = engine(FixtureReasoner(kind="POSITIVE_FEEDBACK"))
        self.assertEqual(e.decide(0)["error"], "INVALID_REASONER_OUTPUT")

    def test_knowledge_without_retrieval_deferred(self):
        e = engine(FixtureReasoner(kind="KNOWLEDGE_SUPPORT"))
        self.assertEqual(e.decide(0)["reason_codes"], ["VERIFIED_KNOWLEDGE_NOT_CONNECTED"])

    def test_provider_failure_never_uses_offline_as_real_result(self):
        e = engine()
        with patch.object(e.reasoner, "reason", side_effect=ProviderError("PROVIDER_REFUSAL")):
            p = e.decide(0)
            self.assertEqual(p["decision"], "SUPPRESS")
            self.assertFalse(p["proposals"])

    def test_fixture_adapter_does_not_pass_expected_or_title(self):
        class Recording(OfflineReasoner):
            def reason(self, snapshot):
                self_snapshot_keys = set(snapshot)
                assert not self_snapshot_keys & {"expected", "id", "title", "group", "case_id", "rationale"}
                return super().reason(snapshot)
        h = load_harness()
        for case in read_jsonl(h.DATA):
            import_case(case, Recording())

    def test_real_adapter_requires_explicit_optin(self):
        with self.assertRaises(ValueError):
            OpenAIReasoner()

    @patch.dict(os.environ, {"OPENAI_API_KEY": "unit-test-placeholder", "EDE_MODEL": "test-model"})
    def test_real_adapter_request_parse_usage_and_budget_without_network(self):
        e = engine()
        snap = e.state.snapshot(0)
        r = FixtureReasoner().reason(snap)
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self):
                return json.dumps(dict(status="completed", model="test-model", id="test-response",
                    usage={"input_tokens": 3, "output_tokens": 5}, output=[dict(content=[
                        dict(type="output_text", text=json.dumps(r))])])).encode()
        provider = OpenAIReasoner(allow_paid_api=True, max_calls=1)
        with patch("src.ede.reasoner.urlopen", return_value=Response()) as fake:
            actual = provider.reason(snap)
        validate_reasoning(actual, snap)
        body = json.loads(fake.call_args.args[0].data)
        self.assertFalse(body["store"])
        self.assertTrue(body["text"]["format"]["strict"])
        self.assertEqual(provider.telemetry[0]["usage"]["input_tokens"], 3)
        with self.assertRaises(ProviderError):
            provider.reason(snap)


if __name__ == "__main__":
    unittest.main()
