"""Load observed lunch turns and cards locally for fixed-wording, timing-only comparisons.

The supplied transcript has no established redistribution license. Do not serialize
the turns or local provider payloads into a shareable evaluation report.
"""
import gzip
from hashlib import sha256
import json

from .lunch_full_metrics import measurements
from .lunch_source import DURATION_MS, ROOT, STREAM_END_MS, VIDEO


RAW = ROOT / ".local/school-lunch-continuous-20261123"
ARCHIVE = ROOT / "reports/school-lunch-continuous-20261123"


def load_case():
    with gzip.open(RAW / "audit.json.gz", "rt", encoding="utf-8") as source:
        audit = json.load(source)
    ledger = json.loads((RAW / "request-budget.json").read_bytes())
    observed = measurements(audit, ledger)
    archived = json.loads((ARCHIVE / "timeline.json").read_bytes())
    integrity = observed["integrity"]
    if (observed["mode"] != "FRESH_MODEL_EDGE" or observed["cards"] != archived["cards"]
            or not all(integrity[k] for k in ("full_tape_exact", "all_feed_events_exact", "no_preload", "source_hash_matches"))
            or any(integrity[k] for k in ("future_or_changed_payload_evidence", "paint_ids_without_ack",
                                          "paints_without_model_generation", "missing_30s_glances"))):
        raise ValueError("Lunch receipts, Edge paints, or original evidence diverged from the archive.")
    run = audit["run"]
    anchor = run["scheduled_opportunity_at_ms"]
    offset = run["clock_calibration"]["offset_ms"]
    turns = [dict(id=e["turn_id"], role=e["speaker"], text=e["text"], at_ms=e["received_at_ms"]-anchor,
                  start_ms=e["start_ms"]-anchor, speech_end_ms=e["end_ms"]-anchor)
             for e in run["events"] if e.get("event_type") == "TRANSCRIPT_FINAL"]
    arrival = {t["id"]: t["at_ms"] for t in turns}
    # Bound the item by the first observed DOM removal, which may follow server
    # retirement by a poll cycle. An item still present at the end is censored.
    prior, removed = set(), {}
    for frame in sorted(audit["screen"]["transitions"], key=lambda f: f["frame_ms"]):
        current = {item["id"] for item in frame["stack"]}
        if current.intersection(removed):
            raise ValueError("Reappearing lunch card needs multiple visibility intervals.")
        for display_id in prior - current:
            removed[display_id] = round(frame["frame_ms"] + offset - anchor)
        prior = current
    editorial = {r["display_id"]: r for r in json.loads((ARCHIVE / "card-review.json").read_bytes())}
    cards = []
    for row in observed["cards"]:
        display_id = row["display_id"]
        at = round(1000 * row["paint_s"])
        if any(arrival[t] > at for t in row["evidence_ids"]):
            raise ValueError(f"Evidence arrived after lunch card {row['n']} painted.")
        rating = editorial[display_id]
        if sha256(row["message"].encode()).hexdigest() != rating["message_sha256"]:
            raise ValueError("Editorial judgment belongs to a different card.")
        cards.append(dict(id=display_id, ordinal=row["n"], text=row["message"], at_ms=at,
                          end_ms=removed.get(display_id), evidence_ids=row["evidence_ids"],
                          archival_plus30=row["glance_30s"]["view"],
                          archived_editorial_plus30=rating["verdict"],
                          archived_editorial_evidence=rating["source_turns"],
                          latest_model_input_turn=row["latest_model_input_turn"]))
    return dict(id="lunch", title="School Lunch Too Short?", source=VIDEO,
                basis="Archived real-model Edge first DOM paint and actual finalized-text receipt, on an approximate episode clock. Final-only replay; no acoustic end or gaze measurement.",
                end_ms=DURATION_MS, speech_end_ms=STREAM_END_MS, turns=turns, cards=cards,
                source_tape_sha256=audit["tape_sha256"],
                rights="Local founder-supplied transcript only; public redistribution not cleared.")
