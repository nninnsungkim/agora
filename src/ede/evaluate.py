"""기존 DRAFT 루브릭을 실제 엔진 출력에 적용. 예시 응답은 읽지 않는다."""
from __future__ import annotations
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import argparse
import importlib.util
import json
import sys

from . import VERSION
from .contracts import validate
from .engine import Engine
from .reasoner import make_reasoner
from .state import ConversationState

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluations" / "ede_v05"


def load_harness():
    spec = importlib.util.spec_from_file_location("ede_original_harness", DATA / "evaluate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def write_jsonl(path, values):
    with path.open("w", encoding="utf-8") as stream:
        for value in values:
            stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def read_jsonl(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def import_case(case, reasoner):
    """평가 fixture 경계. expected/title/group/id는 Reasoner에 전달하지 않는다."""
    g = case["governor_inputs"]
    has_correction = bool(case.get("correction_event"))
    events = []
    for raw in case["turns"]:
        turn = {k: deepcopy(v) for k, v in raw.items() if k != "transcript_versions"}
        versions = raw.get("transcript_versions", [])
        if versions:
            for i, version in enumerate(versions):
                events.append(dict(turn, text=version["text"], transcript_version=version["version"],
                    event_type="TRANSCRIPT_FINAL" if i == 0 else "TRANSCRIPT_CORRECTED"))
        else:
            events.append(dict(turn, event_type="TRANSCRIPT_FINAL"))
    state = ConversationState("evaluation", context_note=case.get("context", ""),
                              version=max(0, g["state_version"] - len(events)))
    engine = Engine(state, reasoner)
    state.controls["consent_active"] = True
    if g["consent_active"]:
        for event in events:
            engine.push(event)
    # 초기 상태를 읽어 들이는 fixture이며 사용자 입력 API와 분리되어 있다.
    state.version = g["state_version"]
    state.controls.update({k: v for k, v in g.items() if k in state.controls})
    state.display_history = [dict(display_id=f"fixture_{i}", automatic=True, displayed_at_ms=t,
                                 proposals=[], invalidated=False)
                             for i, t in enumerate(g["auto_set_times_ms"])]
    if g["candidate_state_version"] != g["state_version"] and not has_correction:
        # 늦은 이전 응답을 주입하는 평가: 최신 발언을 보기 전 snapshot에서 추론.
        old = ConversationState("evaluation", version=g["candidate_state_version"] - 1)
        old.controls["consent_active"] = True
        old_engine = Engine(old, reasoner)
        old_engine.push(events[0])
        candidate = old_engine.prepare(events[0]["end_ms"])
    else:
        candidate = engine.prepare(case["decision_at_ms"], manual_request=g["manual_request"])
    pred = engine.commit(candidate, case["decision_at_ms"])
    pred["case_id"] = case["id"]
    return pred, state


def run_micro(reasoner, out):
    harness = load_harness()
    cases = read_jsonl(DATA / "intervention_decision_tests.jsonl")
    errors = harness.validate_cases(cases)
    if errors:
        raise ValueError(errors)
    schema = json.loads((DATA / "prediction_contract.schema.json").read_text(encoding="utf-8"))
    scenario_schema = json.loads((DATA / "scenario_contract.schema.json").read_text(encoding="utf-8"))
    predictions, results, audits = [], [], []
    for case in cases:
        validate(case, scenario_schema)
        prediction, state = import_case(case, reasoner)
        validate(prediction, schema)
        issues, notes = harness.check_prediction(case, prediction)
        if prediction["error"]:
            issues.append("engine_error:" + prediction["error"])
        predictions.append(prediction)
        results.append(dict(id=case["id"], group=case["group"], status="FAIL" if issues else "PASS",
            issues=issues, notes=notes, decision=prediction["decision"], critical=case["expected"]["critical"],
            reason_codes=prediction["reason_codes"]))
        audits.append(dict(case_id=case["id"], state_version=state.version, turn_count=len(state.turns),
            invalidations=state.invalidations, display_history=state.display_history))
    counts = dict(Counter(r["status"] for r in results))
    report = dict(engine_version=VERSION, engine_mode=reasoner.mode, input_count=len(cases),
        generated_at=datetime.now(timezone.utc).isoformat(), count=counts,
        method="실행된 엔진 출력에 대한 합성 DRAFT 루브릭 검사. 교육 품질 점수가 아님.",
        decision_counts=dict(Counter(r["decision"] for r in results)),
        by_group={group: dict(Counter(r["status"] for r in results if r["group"] == group))
                  for group in sorted({r["group"] for r in results})},
        critical_failures=[r["id"] for r in results if r["critical"] and r["issues"]], results=results)
    write_jsonl(out / "predictions.jsonl", predictions)
    write_jsonl(out / "state_audit.jsonl", audits)
    write_json(out / "micro_report.json", report)
    return report


def run_replay(reasoner, out):
    replay = json.loads((DATA / "full_conversation_replay_FC01.json").read_text(encoding="utf-8"))
    state = ConversationState("FC01", topic=replay["title"])
    state.controls["consent_active"] = True
    engine = Engine(state, reasoner)
    checkpoints = {c["after_turn_id"]: c for c in replay["checkpoints"]}
    decisions, checks = [], []
    for turn in replay["turns"]:
        engine.push(dict(turn, event_type="TRANSCRIPT_FINAL"))
        pred = engine.decide(turn["end_ms"])
        decisions.append(dict(turn_id=turn["turn_id"], **pred, retained_turn_count=len(state.turns)))
        cp = checkpoints.get(turn["turn_id"])
        if cp:
            issues = []
            if pred["decision"] not in cp["allowed_decisions"]:
                issues.append("checkpoint_decision_not_allowed")
            if pred["displayed"] and any(p["intent"] not in cp["allowed_intents_if_show"] for p in pred["proposals"]):
                issues.append("checkpoint_intent_not_allowed")
            if pred["error"]:
                issues.append("engine_error:" + pred["error"])
            checks.append(dict(turn_id=turn["turn_id"], event=cp["event"], decision=pred["decision"],
                               status="FAIL" if issues else "PASS", issues=issues))
    max_auto = max((sum(r["automatic"] and 0 <= now["displayed_at_ms"] - r["displayed_at_ms"] < 60000
                        for r in state.display_history) for now in state.display_history), default=0)
    last_end = max(t["end_ms"] for t in replay["turns"])
    first_start = min(t["start_ms"] for t in replay["turns"])
    final = state.snapshot(last_end)
    clock_note = (f"The first turn starts at {first_start} ms and the last ends at {last_end} ms. "
                  f"The elapsed {last_end - first_start} ms matches the declared duration." if
                  last_end - first_start == replay["duration_ms"] else
                  f"The declared duration is {replay['duration_ms']} ms. The turns span {last_end - first_start} ms.")
    report = dict(engine_mode=reasoner.mode, source="SYNTHETIC_TIMED_TEXT", turns=len(state.turns),
        retained_turns=len(final["session_evidence"]), parent_turns=len(final["tracks"]["parent"]),
        child_turns=len(final["tracks"]["child"]),
        declared_duration_ms=replay["duration_ms"], first_start_ms=first_start, actual_last_end_ms=last_end,
        clock_note=clock_note,
        max_auto_sets_in_rolling_60s=max_auto, checkpoints=checks,
        decision_counts=dict(Counter(p["decision"] for p in decisions)),
        engine_errors=sum(bool(p["error"]) for p in decisions),
        audio_latency_measured=False)
    write_jsonl(out / "replay_decisions.jsonl", decisions)
    write_json(out / "replay_report.json", report)
    write_json(out / "replay_state.json", final)
    return report


def main():
    ap = argparse.ArgumentParser(description="EDE 기준선 32개 + 55턴 실행. 기본값은 오프라인 규칙 엔진.")
    ap.add_argument("--provider", choices=["offline", "openai"], default="offline")
    ap.add_argument("--allow-paid-api", action="store_true")
    ap.add_argument("--max-calls", type=int, default=100)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if args.provider == "openai" and args.out and not args.out.name.startswith("real-"):
        ap.error("실제 모델 결과 폴더 이름은 real-로 시작해야 합니다.")
    out = args.out or ROOT / "reports" / ("offline-v01" if args.provider == "offline" else
        "real-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    reasoner = make_reasoner(args.provider, allow_paid_api=args.allow_paid_api, max_calls=args.max_calls)
    out.mkdir(parents=True, exist_ok=True)
    micro, replay = run_micro(reasoner, out), run_replay(reasoner, out)
    write_json(out / "provider_telemetry.json", dict(engine_mode=reasoner.mode,
        calls=getattr(reasoner, "calls", 0), requests=getattr(reasoner, "telemetry", []),
        cost_note="단가 미설정 시 비용은 미측정. request_elapsed_ms는 오디오→화면 지연이 아님."))
    lines = ["# EDE Baseline v0.1 results", "", f"Mode: **{reasoner.mode}**", "",
        "Inputs comprise 32 synthetic cases and one 55-turn synthetic conversation with draft expectations.",
        "EXAMPLES.jsonl was excluded. Learning effects and the three-second audio target remain unmeasured.", "",
        f"Contract checks: {micro['count']}. Critical failures: {micro['critical_failures']}.",
        f"The replay retained {replay['retained_turns']} turns and passed "
        f"{sum(c['status']=='PASS' for c in replay['checkpoints'])}/8 checkpoints. "
        f"Peak automatic displays in 60 seconds: {replay['max_auto_sets_in_rolling_60s']}.", "",
        f"Replay decisions: {replay['decision_counts']}.", "", "## Failed cases", ""]
    for r in micro["results"]:
        if r["issues"]:
            lines.append(f"- {r['id']} ({r['decision']}): {', '.join(r['issues'])}")
    if not any(r["issues"] for r in micro["results"]):
        lines.append("- All synthetic micro cases passed their contract checks.")
    for check in replay["checkpoints"]:
        if check["issues"]:
            lines.append(f"- {check['turn_id']} ({check['decision']}): {', '.join(check['issues'])}")
    mode_note = ("The offline baseline made zero model calls. It applies wording rules and defaults to WAIT in general conversation."
                 if args.provider == "offline" else f"Provider requests: {reasoner.calls}. See provider_telemetry.json for usage and errors.")
    lines += ["", "## Interpretation", "", mode_note,
        "Missed observations, distinctions in meaning and diversity of choices require independent review. "
        "These public cases were used for development.", "",
        replay["clock_note"], "",
        "For the inputs, outputs and failure details, see micro_report.json, predictions.jsonl and replay_decisions.jsonl."]
    (out / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(dict(mode=reasoner.mode, micro=micro["count"],
        checkpoints=Counter(c["status"] for c in replay["checkpoints"]), output=str(out)), ensure_ascii=False))
    # 기대값 실패는 연구 결과이므로 CLI는 정상 종료. 실행 실패는 별도로 실패 처리한다.
    return 1 if any(any(i.startswith("engine_error:") for i in r["issues"]) for r in micro["results"]) or replay["engine_errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
