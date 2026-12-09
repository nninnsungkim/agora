"""Measure one complete school-lunch replay from original timed Edge observations."""

import argparse
import gzip
import json
from collections import Counter
from pathlib import Path

from .lunch_source import DURATION_MS, SOURCE, STREAM_END_MS, lunch_case


def seconds(ms):
    return round(ms / 1000, 3)


def source_phase(ms):
    if ms > DURATION_MS:
        return "AFTER_EPISODE"
    if ms >= STREAM_END_MS:
        return "CLOSING_MUSIC"
    return "DISCUSSION" if ms >= 12_000 else "OPENING_MUSIC"


def first_frames(screen):
    """Count paint once per display ID, even when a previously hidden row reappears."""
    frames = {}
    for transition in sorted(screen["transitions"], key=lambda s: s["frame_ms"]):
        for item in transition["stack"]:
            old = frames.setdefault(item["id"], (transition["frame_ms"], item))
            if old[1]["message"] != item["message"]:
                raise ValueError("One display ID carried more than one wording")
    return frames


def first_view_times(screen):
    intersects, whole = {}, {}
    for transition in sorted(screen["transitions"], key=lambda s: s["frame_ms"]):
        for item in transition["stack"]:
            if item["in_viewport"]:
                intersects.setdefault(item["id"], transition["frame_ms"])
            if item["fully_in_viewport"]:
                whole.setdefault(item["id"], transition["frame_ms"])
    return intersects, whole


def view(item):
    if item["fully_in_viewport"]:
        return "FULL"
    return "PARTIAL" if item["in_viewport"] else "BELOW_FOLD"


def classify_glance(sample, card, indexed_history):
    if sample is None:
        return "NOT_CAPTURED"
    if sample["hidden"]:
        return "HIDDEN_PAGE"
    for item in sample["stack"]:
        if item["id"] == card["display_id"]:
            return view(item) if item["message"] == card["guidance"]["message"] else "REVISED"
    stack_id = card.get("stack_id")
    if stack_id and any(
        indexed_history.get(item["id"], {}).get("stack_id") == stack_id for item in sample["stack"]
    ):
        return "REVISED"
    return "ABSENT"


def live_review(path, source):
    """Read only already-observed displays/glances; never infer samples from the current stack."""
    audit = json.loads(path.read_text(encoding="utf8"))
    screen = audit["screen"]
    if "anchor" not in audit or not audit.get("calibration"):
        raise ValueError("Waiting for a measured source clock")
    offset = audit["calibration"]["offset_ms"] - audit["anchor"]
    original = lunch_case(source)["source_turns"]
    glances = {g["id"]: g for g in screen["glances"] if g["delta_ms"] == 30000}
    cards = []
    for n, (did, (frame, item)) in enumerate(first_frames(screen).items(), 1):
        sample = glances.get(did)
        at = None if sample is None else sample["at_ms"] + offset
        cards.append(
            {
                "n": n,
                "display_id": did,
                "paint_s": seconds(frame + offset),
                "message": item["message"],
                "evidence_ids": [],
                "glance_30s": {
                    "at_s": None if at is None else seconds(at),
                    "source_phase": None if at is None else source_phase(at),
                    "view": classify_glance(
                        sample, {"display_id": did, "guidance": {"message": item["message"]}}, {}
                    ),
                    "anchored_context_ids": [] if at is None else contexts(original, frame + offset, at),
                },
            }
        )
    return {"cards": cards}


def gap_report(cards, episode_s=DURATION_MS / 1000):
    points = [(c["n"], c["paint_s"]) for c in cards if 0 <= c["paint_s"] <= episode_s]
    gaps = []
    for old, new in zip([(None, 0), *points], [*points, (None, episode_s)]):
        previous, start = old
        following, end = new
        if previous is None and following is None:
            kind = "ENTIRE_EPISODE"
        elif previous is None:
            kind = "OPENING"
        elif following is None:
            kind = "TAIL"
        else:
            kind = "BETWEEN"
        gaps.append(
            {
                "kind": kind,
                "from_n": previous,
                "to_n": following,
                "start_s": start,
                "end_s": end,
                "duration_s": round(end - start, 3),
            }
        )
    return {
        "all": gaps,
        "longest_including_boundaries": max(gaps, key=lambda g: g["duration_s"]),
        "longest_between_cards": max(
            (g for g in gaps if g["kind"] == "BETWEEN"), key=lambda g: g["duration_s"], default=None
        ),
    }


def blank_intervals(screen, to_source_ms, duration_ms, predicate):
    """No extrapolation into the time before the first measured viewport state."""
    spans = []
    start = None
    for row in sorted(screen["transitions"], key=lambda s: s["frame_ms"]):
        ms = max(0, to_source_ms(row["frame_ms"]))
        if ms > duration_ms:
            break
        if predicate(row["stack"]):
            if start is None:
                start = ms
        elif start is not None:
            spans.append((start, ms))
            start = None
    if start is not None:
        spans.append((start, duration_ms))
    return [
        {"start_s": seconds(s), "end_s": seconds(e), "duration_s": seconds(e - s)} for s, e in spans if e > s
    ]


def contexts(source, begin_ms, end_ms):
    return [
        f"t{t['original_turn_number']}" for t in source if t["end_ms"] > begin_ms and t["start_ms"] <= end_ms
    ]


def check_inputs(run, case, anchor):
    expected = case["source_turns"]
    finals = [e for e in run["events"] if e.get("event_type") == "TRANSCRIPT_FINAL"]

    def fields(row):
        return (
            row["turn_id"],
            row["speaker"],
            row["speaker_id"],
            row["text"],
            row["start_ms"] - anchor,
            row["end_ms"] - anchor,
        )

    planned = [
        (
            f"t{t['original_turn_number']}",
            t["speaker_role"],
            t["speaker_id"],
            t["text"],
            t["start_ms"],
            t["end_ms"],
        )
        for t in expected
    ]
    by_id = {t["turn_id"]: t for t in finals}
    future_or_changed = []
    for i, req in enumerate(run["requests"], 1):
        for name in ("session_evidence", "previous_turns", "new_turns"):
            for t in req["input"].get(name, []):
                e = by_id.get(t["turn_id"])
                if (
                    not e
                    or e.get("received_at_ms", float("inf")) > req["started_at_ms"] + 1
                    or any(t.get(k) != e.get(k) for k in ("speaker", "text") if k in t)
                ):
                    future_or_changed.append({"request": i, "field": name, "id": t["turn_id"]})
    return {
        "expected_final_count": len(planned),
        "actual_final_count": len(finals),
        "full_tape_exact": [fields(s) for s in finals] == planned,
        "all_feed_events_exact": (
            [fields(f["event"]) for f in run["feed"]] == planned
            and [f["planned_ms"] - anchor for f in run["feed"]] == [s["release_ms"] for s in expected]
        ),
        "no_preload": run.get("preloaded_turn_count", 0) == 0,
        "future_or_changed_payload_evidence": future_or_changed,
    }


def measurements(audit, ledger, source=SOURCE):
    case = lunch_case(source)
    original = case["source_turns"]
    run, screen = audit["run"], audit["screen"]
    anchor, offset = run["scheduled_opportunity_at_ms"], run["clock_calibration"]["offset_ms"]

    def source_ms(t):
        return t + offset - anchor

    frames = first_frames(screen)
    visible, full = first_view_times(screen)
    rows = {r["display_id"]: r for r in run["displays"]}
    actions = {
        e["display_id"]: e["action"]
        for e in run["presentation_events"]
        if e["action"] in ("APPEND", "REFINE", "REPLACE") and e.get("display_id")
    }
    acks = {
        e["display_id"]: e["at_ms"] for e in run["presentation_events"] if e["action"] == "RENDER_CONFIRMED"
    }
    glances = {g["id"]: g for g in screen["glances"] if g["delta_ms"] == 30000}
    finals = [e for e in run["events"] if e.get("event_type") == "TRANSCRIPT_FINAL"]
    cards = []
    for n, (did, (tick, item)) in enumerate(sorted(frames.items(), key=lambda kv: kv[1][0]), 1):
        row = rows[did]
        msg = row["guidance"]["message"]
        if item["message"] != msg:
            raise ValueError("The rendered wording differs from the Engine record")
        paint = source_ms(tick)
        sample = glances.get(did)
        later = source_ms(sample["at_ms"]) if sample is not None else None
        receipt = (row.get("delivery_timing") or {}).get("final_received_at_ms")
        basis = (row.get("reference_delivery") or {}).get("based_on_state_version", row.get("state_version"))
        candidates = [
            r
            for r in run["requests"]
            if r["task"] == "COACHING"
            and r.get("output")
            and (r["output"].get("guidance") or {}).get("message") == msg
            and r.get("completed_at_ms", float("inf")) <= row["issued_at_ms"] + 5
        ]
        matching = [r for r in candidates if r["input"].get("state_version") == basis]
        req = matching[0] if len(matching) == 1 else candidates[0] if len(candidates) == 1 else None
        later_ids = (
            []
            if later is None
            else [e["turn_id"] for e in finals if paint < e["received_at_ms"] - anchor <= later]
        )
        glance = {
            "at_s": None if later is None else seconds(later),
            "offset_s": None if later is None else seconds(later - paint),
            "view": classify_glance(sample, row, rows),
            "source_phase": None if later is None else source_phase(later),
            "stack_ids": [] if sample is None else [v["id"] for v in sample["stack"]],
            "received_since_paint": later_ids,
            "anchored_context_ids": [] if later is None else contexts(original, paint, later),
        }
        cards.append(
            {
                "n": n,
                "display_id": did,
                "message": msg,
                "paint_s": seconds(paint),
                "inside_episode": 0 <= paint <= DURATION_MS,
                "source_phase": source_phase(paint),
                "first_view": view(item),
                "exact_model_generation": req is not None,
                "first_in_view_s": None if did not in visible else seconds(source_ms(visible[did])),
                "first_fully_in_view_s": None if did not in full else seconds(source_ms(full[did])),
                "latest_model_input_turn": None if req is None else req["input"].get("latest_turn_id"),
                "final_receipt_to_paint_s": None if receipt is None else seconds(paint + anchor - receipt),
                "ack_s": None if did not in acks else seconds(acks[did] - anchor),
                "stack_action": actions.get(did),
                "replaces_display_id": row.get("stack_refines"),
                "retired_s": None
                if row.get("retired_at_ms") is None
                else seconds(row["retired_at_ms"] - anchor),
                "retirement_reason": row.get("retirement_reason"),
                "evidence_ids": row["guidance"]["evidence_turn_ids"],
                "glance_30s": glance,
            }
        )
    attempts = ledger["attempts"]
    received = [c for c in cards if c["inside_episode"]]
    statuses = Counter(a["status"] for a in attempts)
    slot_counts = Counter(s["status"] for s in run.get("delivery_slots", []))
    checks = check_inputs(run, case, anchor)
    checks.update(
        source_hash_matches=audit["tape_sha256"] == case["source"]["tape_sha256"],
        ack_ids_without_paint=sorted(set(acks) - set(frames)),
        paint_ids_without_ack=sorted(set(frames) - set(acks)),
        paints_without_model_generation=[c["n"] for c in cards if not c["exact_model_generation"]],
        missing_30s_glances=[c["n"] for c in cards if c["glance_30s"]["at_s"] is None],
        actual_elapsed_s=seconds(run["elapsed_ms"]),
        audit_status=audit["status"],
        browser_errors=run.get("browser_errors", []),
        server_errors=run.get("server_errors", []),
        feed_errors=run.get("feed_errors", []),
    )
    observed_end = min(DURATION_MS, run["elapsed_ms"])
    full_duration = run["elapsed_ms"] >= DURATION_MS and checks["full_tape_exact"] and checks["no_preload"]

    def view_gaps(field):
        visible_points = sorted(
            ({"n": c["n"], "paint_s": c[field]} for c in cards if c[field] is not None),
            key=lambda c: c["paint_s"],
        )
        return gap_report(visible_points) if full_duration else None

    return {
        "mode": "FRESH_MODEL_EDGE" if audit["paid"] else "AUTHORED_FIXTURE",
        "timing": "Approximate source anchor clock; confirmed text replay, no acoustic endpoints.",
        "duration_s": DURATION_MS / 1000,
        "source_spoken_end_estimate_s": STREAM_END_MS / 1000,
        "count": {
            "painted_in_episode": len(received),
            "late_paints": sum(c["paint_s"] > DURATION_MS / 1000 for c in cards),
            "distinct_messages_in_episode": len({c["message"] for c in received}),
            "ever_intersected_viewport_in_episode": sum(
                c["first_in_view_s"] is not None and c["first_in_view_s"] <= DURATION_MS / 1000
                for c in received
            ),
            "ever_fully_visible_in_episode": sum(
                c["first_fully_in_view_s"] is not None and c["first_fully_in_view_s"] <= DURATION_MS / 1000
                for c in received
            ),
            "first_view": dict(Counter(c["first_view"] for c in received)),
            "glance_30s_view": dict(Counter(c["glance_30s"]["view"] for c in received)),
        },
        "gaps": gap_report(received) if full_duration else None,
        "gaps_to_first_viewport_intersection": view_gaps("first_in_view_s"),
        "gaps_to_first_full_view": view_gaps("first_fully_in_view_s"),
        "observed_empty_stack_intervals": blank_intervals(
            screen, source_ms, observed_end, lambda stack: not stack
        ),
        "observed_intervals_without_viewport_point": blank_intervals(
            screen, source_ms, observed_end, lambda stack: not any(v["in_viewport"] for v in stack)
        ),
        "cards": cards,
        "integrity": checks,
        "calls": {
            "cap": ledger["cap"],
            "reserved": len(attempts),
            "stages": dict(Counter(a["task"] for a in attempts)),
            "attempts_by_status": dict(statuses),
            "errors": [a.get("error") for a in attempts if a.get("error")],
            "sequential_reservations": [a["attempt_number"] for a in attempts]
            == list(range(1, len(attempts) + 1)),
            "budget_blocks": len(run.get("budget_blocks", [])),
            "cadence_slots_by_status": dict(slot_counts),
            "request_trace_count": len(run["requests"]),
            "last_generation_input": next(
                (
                    q["input"].get("latest_turn_id")
                    for q in reversed(run["requests"])
                    if q["task"] == "COACHING"
                ),
                None,
            ),
        },
    }


def review_packet(timeline, source):
    """Private reading packet. Show unfinished speech explicitly without claiming a word clock."""
    original = lunch_case(source)["source_turns"]
    turns = {f"t{t['original_turn_number']}": t for t in original}
    lines = [
        "# Thirty-second source review",
        "",
        (
            "Judge the parent-facing words at the actual glance. Separate a new actionable idea from a recap, "
            "an idea the child has already pursued, or a point the parent already raised. "
            "Score semantic fit independently of the viewport. A model output and a parent using it are distinct. "
            "Original turn timestamps are approximate anchors. In-progress passages include words that could follow "
            "the sample; avoid relying on a particular word without checking its position."
        ),
        "",
    ]

    def passage(tid):
        t = turns[tid]
        return f"{tid} [{t['start_ms'] / 1000:.1f}–{t['end_ms'] / 1000:.1f}s] {t['role']} — {t['text']}"

    for c in timeline["cards"]:
        glance = c["glance_30s"]
        lines.extend(
            [
                f"## {c['n']} · {c['paint_s']:.3f}s",
                "",
                c["message"],
                "",
                "Source cited by this card:",
                *[passage(k) for k in c["evidence_ids"] if k in turns],
                "",
                "Recent discussion at paint (estimated intervals):",
            ]
        )
        for k in contexts(original, c["paint_s"] * 1000 - 15000, c["paint_s"] * 1000):
            t = turns[k]
            incomplete = "[estimated in progress at paint] " if t["end_ms"] > c["paint_s"] * 1000 else ""
            lines.append(incomplete + passage(k))
        lines.extend(["", f"At +30s ({glance['at_s']}s, {glance['source_phase']}):"])
        for k in glance["anchored_context_ids"]:
            t = turns[k]
            incomplete = "[estimated in progress at glance] " if t["end_ms"] > glance["at_s"] * 1000 else ""
            lines.append(incomplete + passage(k))
        if not glance["anchored_context_ids"]:
            lines.append("(No overlapping source turn in this interval, or sample unavailable.)")
        lines.extend(["", f"Physical viewport at glance: {glance['view']}.", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument(
        "--live-review",
        action="store_true",
        help="Write a private partial glance reading packet; does not claim final counts.",
    )
    args = parser.parse_args()
    if args.live_review:
        if ".local" not in args.out.resolve().parts:
            parser.error("Keep the private source review inside .local.")
        data = live_review(args.raw / "live.json", args.source)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "30s-source-review-live.md").write_text(review_packet(data, args.source), encoding="utf8")
        print(
            json.dumps(
                {
                    "paints": len(data["cards"]),
                    "captured_30s": sum(c["glance_30s"]["at_s"] is not None for c in data["cards"]),
                }
            )
        )
        return
    with gzip.open(args.raw / "audit.json.gz", "rt", encoding="utf8") as f:
        audit = json.load(f)
    ledger = json.loads((args.raw / "request-budget.json").read_text(encoding="utf8"))
    data = measurements(audit, ledger, args.source)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "timeline.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    if ".local" in args.raw.resolve().parts:
        (args.raw / "30s-source-review.md").write_text(review_packet(data, args.source), encoding="utf8")
    print(
        json.dumps(
            {
                "count": data["count"],
                "calls": data["calls"],
                "gaps": data["gaps"] and data["gaps"]["longest_including_boundaries"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
