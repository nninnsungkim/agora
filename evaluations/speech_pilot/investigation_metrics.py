"""Offline evidence for a human or developer review of the paired 145s Edge replays."""

import argparse
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path


RATES_URL = "https://developers.openai.com/api/docs/models/gpt-6.1-terra"
CACHE_URL = "https://developers.openai.com/api/docs/guides/prompt-caching"
SOURCE_MS = 145_000
PROTOCOL = Path(__file__).resolve().parents[2] / "reports/fixed-coach-20261118/protocol.json"


def price_usage(usage):
    """Standard short-context Terra, billed text only. Reasoning is in output_tokens."""
    details = usage["input_tokens_details"]
    reads = details["cached_tokens"]
    writes = details["cache_write_tokens"]
    lifetimes = details.get("cache_write_tokens_details", {})
    short = lifetimes.get("ttl_30m_tokens", writes)
    long = lifetimes.get("ttl_12h_tokens", 0)
    ordinary = usage["input_tokens"] - reads - writes
    output = usage["output_tokens"]
    if usage["input_tokens"] > 272_000 or short + long != writes or min(ordinary, reads, short, long, output) < 0:
        raise ValueError("Unsupported context length or inconsistent usage breakdown")
    counts = {"ordinary_input": ordinary, "cached_read": reads, "write_30m": short, "write_12h": long, "output": output}
    dollars = (ordinary + reads * Decimal(".05") + short * Decimal("1.25") + long * Decimal("2.50") + output * 5) / 1_000_000
    return counts, dollars


def price_range(usage):
    """Bound a standard request if the provider omitted part of cache telemetry."""
    details = usage.get("input_tokens_details") or {}
    read = details.get("cached_tokens")
    write = details.get("cache_write_tokens")
    total, output = usage["input_tokens"], usage["output_tokens"]
    if read is not None and write is not None:
        counts, estimate = price_usage(usage)
        return counts, estimate, estimate
    reads = 0 if read is None else read
    writes = 0 if write is None else write
    free = total - reads - writes
    if total > 272_000 or min(free, reads, writes, output) < 0:
        raise ValueError("Unexpected bounds on reported input tokens")
    # This experiment requests the default 30-minute cache lifetime.
    base = reads * Decimal(".05") + writes * Decimal("1.25") + output * 5
    low = (base + free * (Decimal(".05") if read is None else 1)) / 1_000_000
    high = (base + free * (Decimal("1.25") if write is None else 1)) / 1_000_000
    return {"input_tokens": total, "output": output}, low, high


def read_cost(path):
    totals = Counter()
    by_call = []
    seen = set()
    lower = upper = Decimal(0)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    reservations = [r["request_id"] for r in rows if r["kind"] == "reservation"]
    reserved = set(reservations)
    if len(reserved) != len(reservations):
        raise ValueError("Duplicate request reservation")
    for row in rows:
        if row["kind"] != "completion":
            continue
        identifier = row["request_id"]
        if identifier not in reserved or identifier in seen:
            raise ValueError("Unexpected terminal event in cost ledger")
        seen.add(identifier)
        info = row.get("telemetry") or {}
        model = info.get("model", info.get("requested_model")) or ""
        if not info.get("usage") or not model.startswith("gpt-6.1-terra"):
            continue
        counts, low, high = price_range(info["usage"])
        totals.update(counts)
        lower += low
        upper += high
        by_call.append({"request_id": identifier, "slot": row["slot"], "counts": counts,
                        "standard_usd": str(low) if low == high else None, "range_usd": [str(low), str(high)]})
    return {
        "reserved": len(reserved), "priced": len(by_call), "unpriced": len(reserved) - len(by_call),
        "tokens": dict(totals), "reported_usage_subtotal_usd": [str(lower), str(upper)],
        "estimated_total_usd": str(lower) if len(by_call) == len(reserved) and lower == upper else None,
        "estimated_total_range_usd": [str(lower), str(upper)] if len(by_call) == len(reserved) else None,
        "per_request": by_call, "rate_source": RATES_URL, "cache_accounting_source": CACHE_URL,
    }


def spoken_between(protocol, earlier, later):
    """Reference speech available to a listener, including the audible part of an unfinished turn."""
    out = []
    for item in protocol["events"]:
        ev = item["event"]
        if ev["event_type"] != "TRANSCRIPT_FINAL":
            continue
        words = [w["text"] for w in ev.get("word_timings", []) if earlier < w["end_ms"] <= later]
        if words:
            out.append({"turn_id": ev["turn_id"], "speaker": ev["speaker"], "words": " ".join(words)})
    return out


def review_material(edge, protocol):
    """First paint and late visibility are observed; usefulness requires source-based review."""
    decisions = {d["display_id"]: d for d in edge["decisions"] if d.get("display_id")}
    glances = {g["display_id"]: g for g in edge["glances"]}
    first = {}
    for frame in sorted(edge["frames"], key=lambda f: f["elapsed_ms"]):
        for card in frame["cards"]:
            first.setdefault(card["display_id"], (frame["elapsed_ms"], card["message"]))
    rows = []
    for identifier, (paint, message) in first.items():
        decision = decisions[identifier]
        glance = glances.get(identifier)
        slot_ms = decision["slot"] * 1000
        evidence_ids = set(decision.get("evidence_turn_ids", []))
        evidence = [t for t in edge["finals"] if t["turn_id"] in evidence_ids]
        latest_source_end = max((t["end_ms"] for t in evidence), default=None)
        # Browsers quantize the clock and may schedule a timer a fraction of a millisecond early.
        observed = bool(glance and glance["glance_ms"] - paint >= 30_000 - max(1, edge.get("speed", 1)))
        row = {
            "display_id": identifier, "slot_s": decision["slot"], "lane": decision["lane"],
            "message": message, "first_paint_ms": paint, "slot_to_paint_ms": paint - slot_ms,
            "cited_speech_end_to_paint_ms": None if latest_source_end is None else paint - latest_source_end,
            "evidence": evidence, "audible_since_slot_before_paint": spoken_between(protocol, slot_ms, paint),
            "earlier_painted_points": [r["message"] for r in rows if r["first_paint_ms"] < paint],
            "same_paint_other_points": [text for other, (ms, text) in first.items() if ms == paint and other != identifier],
            "glance_ms": None if not observed else glance["glance_ms"],
            "glance_offset_ms": None if not observed else round(glance["glance_ms"] - paint, 2),
            "original_visible_at_glance": None if not observed else any(
                c["display_id"] == identifier and c["message"] == message for c in glance["cards"]
            ),
            "original_discussion_still_running_at_glance": None if not observed else glance["glance_ms"] <= SOURCE_MS,
            "words_between_paint_and_glance": [] if not observed else spoken_between(protocol, paint, glance["glance_ms"]),
            "stack_at_glance": None if not observed else glance["cards"],
            "review": {"adds_at_paint": None, "useful_at_paint": None, "still_actionable_at_glance": None, "evidence": None},
        }
        rows.append(row)
    return rows


def lane_outcomes(edge, log_path):
    """Separate optional model null, provider/schema errors, Governor decisions and paint."""
    runs = [json.loads(s) for s in log_path.read_text(encoding="utf-8").splitlines() if s.strip()]
    terminal = {r["request_id"]: r for r in runs if r["kind"] == "completion"}
    decisions = {(d["request_id"], d["lane"]): d for d in edge["decisions"]}
    painted = {c["display_id"] for f in edge["frames"] for c in f["cards"]}
    results = []
    for reserved in (r for r in runs if r["kind"] == "reservation"):
        identifier = reserved["request_id"]
        done = terminal.get(identifier)
        for lane in reserved["lanes"]:
            decision = decisions.get((identifier, lane)) or {}
            cited = (done or {}).get("lane_errors", {}).get(lane)
            err = (done or {}).get("error") or cited
            wording = ((done or {}).get("output") or {}).get(lane) if isinstance((done or {}).get("output"), dict) else None
            if not done:
                outcome = "NO_TERMINAL_RESPONSE"
            elif err:
                outcome = "PROVIDER_REFUSAL" if "REFUS" in err.upper() else "ERROR"
            elif wording is None:
                outcome = "MODEL_NULL"
            elif decision.get("display_id") in painted:
                outcome = "PAINTED"
            elif decision.get("display_id"):
                outcome = "ISSUED_UNPAINTED"
            elif decision:
                outcome = "WITHHELD"
            else:
                outcome = "NO_COMMIT_OBSERVED"
            results.append({"slot": reserved["slot"], "lane": lane, "request": identifier, "outcome": outcome,
                            "model_error": err, "engine_error": decision.get("error"),
                            "validation_error": decision.get("validation_error"),
                            "model_draft": (wording.get("guidance") or {}).get("message") if isinstance(wording, dict) else None,
                            "model_evidence_ids": (wording.get("guidance") or {}).get("evidence_turn_ids") if isinstance(wording, dict) else None,
                            "decision": decision.get("decision"), "reason_codes": decision.get("reason_codes")})
    return results


def masked_review(arms, protocol):
    """Mask arm and lane while a person judges the text and subsequent conversation."""
    items = []
    mapping = []
    for arm, metrics in arms.items():
        for r in metrics["cards"]:
            mask = sha256((arm + "|" + r["display_id"]).encode()).hexdigest()[:9]
            mapping.append({"mask": mask, "arm": arm, "display_id": r["display_id"]})
            time = r["first_paint_ms"]
            recent = spoken_between(protocol, max(0, time - 35_000), time)
            earlier_cards = " | ".join(r["earlier_painted_points"]) or "(none)"
            other_points = " | ".join(r["same_paint_other_points"]) or "(none)"
            def dialogue(turns):
                names = {"PARENT": "Educator", "CHILD": "Adult learner"}
                return "\n".join("- " + names.get(t["speaker"], t["speaker"]) + " — " + t["words"] for t in turns) or "(No new recorded speech.)"
            glance_state = "The clip has ended." if r["original_discussion_still_running_at_glance"] is False else ""
            items.append((mask, f"""## {mask}

> {r['message']}

Source cited by the model

{dialogue([dict(speaker=t["speaker"], words=t["text"]) for t in r["evidence"]])}

Recent speech heard by the first display

{dialogue(recent)}

Earlier cards the educator could have seen: {earlier_cards}

Other cards first seen in the same frame: {other_points}

Speech heard by the 30-second glance

{dialogue(r["words_between_paint_and_glance"])}

{glance_state}
"""))
    intro = """# Wording and conversation for blind source review

This is a lesson between a teacher and an adult learner. Assess each point in the order below before consulting timing, delivery or cost by arm. A useful point gives the educator a concrete, grounded way to advance this discussion beyond what participants and earlier cards already supplied. Name the new distinction and its source. Assess whether the opportunity remains open 30 seconds later. If the source ended, mark that judgment unobservable. Give borderline or repetitive text its own label. Physical visibility is measured separately. Wording may suggest a lane even with the labels masked.

"""
    return intro + "\n".join(body for _, body in sorted(items)), mapping


def check_reservations(edge, protocol, log_path):
    """Recompute each provider-bound packet hash and compare its turns to the public source."""
    log = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    terminal = {r["request_id"]: r for r in log if r["kind"] == "completion"}
    lane_rows = {r["request_id"]: r for r in edge["decisions"]}
    slots = {s["slot"]: s for s in edge["slots"]}
    receipts = {t["turn_id"]: t for t in edge["finals"]}
    checks = []
    for r in (v for v in log if v["kind"] == "reservation"):
        slot = slots[r["slot"]]
        body = r["context"]
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
        digest = sha256(encoded).hexdigest()
        if slot["skipped_reason"] or digest != slot["context_hash"] or digest != r["input_sha256"]:
            raise ValueError("Reserved input hash or preflight disagrees with the captured opportunity")
        originals = [line["event"] for line in protocol["events"] if line["at_ms"] <= r["slot"] * 1000
                     and line["event"]["event_type"] == "TRANSCRIPT_FINAL"]
        if "model_turn_ids" in slot:
            originals = [e for e in originals if receipts[e["turn_id"]]["eligible"]]
        turns = body["session_evidence"]
        if [t["turn_id"] for t in turns] != [e["turn_id"] for e in originals]:
            raise ValueError("Wrong input prefix, turn order or eligibility filter")
        keys = ("turn_id", "text", "speaker", "speaker_id", "transcript_version", "start_ms", "end_ms")
        for turn, original in zip(turns, originals):
            if (any(turn[key] != original[key] for key in keys)
                    or turn["transcription_evidence"]["eligible"] != receipts[original["turn_id"]]["eligible"]):
                raise ValueError("A turn changed between the original dialogue and pre-send reservation")
        result = terminal.get(r["request_id"])
        lane = lane_rows.get(r["request_id"])
        def clock(field):
            if not result or not lane:
                return None
            stamp = r["reserved_monotonic"] if field == "reserved" else result["started_monotonic"]
            return round(lane["ready_ms"] - (result["completed_monotonic"] - stamp) * 1000 * edge["speed"], 2)
        checks.append({"request": r["request_id"], "slot_s": r["slot"], "context_sha256": digest,
                       "matching_original_turns": len(turns), "prompt_sha256": r["prompt_sha256"],
                       "reserved_ms": clock("reserved"), "worker_started_ms": clock("started"),
                       "response_ready_ms": (lane or {}).get("ready_ms")})
    return checks


def measure(arm_dir, protocol):
    edge = json.loads((arm_dir / "edge.json").read_text(encoding="utf-8"))
    log = arm_dir / "requests.jsonl"
    outcomes = lane_outcomes(edge, log)
    cards = review_material(edge, protocol)
    if edge["status"] != "COMPLETED":
        raise ValueError(f"Incomplete Edge replay: {edge['status']}")
    lag = sorted(t["received_ms"] - t["scheduled_ms"] for t in edge["finals"])
    arrival = {"n": len(lag), "max_final_ingestion_lag_ms": max(lag, default=None),
               "actual_final_arrivals_ms": [t["received_ms"] for t in edge["finals"]]}
    return {
        "arm": edge["arm"], "mode": edge["mode"], "paid_calls": edge["model_calls"],
        "input_verification": edge["input_verification"], "slots": edge["slots"], "arrival": arrival,
        "verified_requests": check_reservations(edge, protocol, log),
        "pricing": read_cost(log), "first_paint_ms": cards[0]["first_paint_ms"] if cards else None,
        "lane_totals": dict(Counter(r["outcome"] for r in outcomes)), "lane_results": outcomes,
        "cards": cards,
    }


def write_comparison(root, protocol):
    arms = {arm: measure(root / arm, protocol) for arm in ("single", "parallel")}
    slots = [{s["slot"]: s for s in a["slots"]} for a in arms.values()]
    fixed_slots = list(range(20, 141, 20))
    identical_slots = all(sorted(a) == fixed_slots for a in slots)
    comparison = []
    for cutoff in sorted(set(slots[0]) | set(slots[1])):
        a, b = (s.get(cutoff, {}) for s in slots)
        comparison.append({"cutoff_s": cutoff, "identical_context": bool(a and b and a["context_hash"] == b["context_hash"]),
                           "identical_turn_ids": bool(a and b and a["turn_ids"] == b["turn_ids"]),
                           "single_actual_ms": a.get("elapsed_ms"), "parallel_actual_ms": b.get("elapsed_ms")})
    blind, mapping = masked_review(arms, protocol)
    ref = [(a["input_verification"]["events_sha256"], a["input_verification"]["roles_sha256"]) for a in arms.values()]
    if arms["single"]["mode"] != arms["parallel"]["mode"]:
        raise ValueError("Cannot compare a paid replay with a fixture")
    summary = {"reference_event_hash": protocol["events_sha256"], "reference_role_hash": protocol["roles_sha256"],
               "identical_fixed_inputs": all(pair == (protocol["events_sha256"], protocol["roles_sha256"]) for pair in ref),
               "identical_seven_cutoffs": identical_slots, "paired_slots": comparison, "arms": arms,
               "blind_card_map": mapping, "quality_status": "NEEDS_SOURCE_REVIEW"}
    (root / "measurements.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (root / "blind-review.md").write_text(blind, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="An arm directory, or its parent when using --pair")
    parser.add_argument("--pair", action="store_true", help="Write measurements.json and blind-review.md beside the arm directories")
    args = parser.parse_args()
    protocol = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    if args.pair:
        write_comparison(args.directory, protocol)
    else:
        print(json.dumps(measure(args.directory, protocol), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
