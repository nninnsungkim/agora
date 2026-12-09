"""Read the November 25 parent–child science replay without running a provider."""
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "reports/actual-parent-child-retirement-20261125/tree"
HASHES = {
    "protocol.json": "9f86464fd88947469395930241d20ae772ef12ed9cb9674a11eb753a52c1ac97",
    "audit.json": "b51f1657d5cd07e1babcc18579bb56ecc0475b9860b71b1039d3b81ddff3bd4c",
    "workspace.json": "74e3d6a1a1b7ab35beecd701d3c2248eaeb63adafdaaf9b5dac2f5d3ebc1f13a",
}


def _read(filename):
    content = (ARCHIVE / filename).read_bytes()
    if hashlib.sha256(content).hexdigest() != HASHES[filename]:
        raise ValueError(f"Archive changed: {filename}")
    return json.loads(content)


def load_case():
    protocol = _read("protocol.json")
    audit = _read("audit.json")
    run, = audit["runs"]
    frames = _read("workspace.json")["frames"]
    origin = run["scheduled_opportunity_at_ms"]
    finals = [e for e in run["events"] if e.get("event_type") == "TRANSCRIPT_FINAL"]
    turns = []
    for event, original in zip(finals, protocol["source_turns"], strict=True):
        role = protocol["role_mapping"][original["role"]]
        if (event["text"], event["speaker"]) != (original["text"], role):
            raise ValueError("Science source words or speakers changed")
        turns.append(dict(id=event["turn_id"], at_ms=event["received_at_ms"] - origin,
                          role=role, text=original["text"]))
    end = turns[-1]["at_ms"]
    cards = []
    for display in run["displays"]:
        key = display["display_id"]
        message = display["guidance"]["message"]
        times = [frame["replay_ms"] for frame in frames if
                 any(row["id"] == key and row["text"] == message for row in frame["cards"])]
        if not times or display["delivery_status"] != "RENDER_CONFIRMED":
            raise ValueError("Missing matching paint or server acknowledgment")
        painted = times[0]
        removed = next((f["replay_ms"] for f in frames if f["replay_ms"] > painted and
                        not any(row["id"] == key for row in f["cards"])), None)
        clear = next((e for e in run["presentation_events"] if e["action"] == "CLEAR"
                      and e["display_id"] == key), None)
        if (removed is None) != (clear is None):
            raise ValueError("Workspace removal and server decision disagree")
        glance = painted + 30_000
        # These frames are change snapshots. A scheduled DOM sample can confirm
        # presence later; neither observation measures readability at +30 s.
        sample_times = [s["actual_offset_ms"] for s in run["screen_samples"]
                        if message in s["visible_text"] and s["actual_offset_ms"] <= end]
        observed_after = any(t >= glance for t in times + sample_times)
        status = ("OUTSIDE_DIALOGUE" if glance > end else
                  "PRESENT_IN_ARCHIVED_STATE_INTERVAL" if observed_after else None)
        cards.append(dict(id=key, text=message, at_ms=painted, end_ms=removed,
                          evidence_ids=display["guidance"]["evidence_turn_ids"],
                          archival_plus30=status,
                          removal_reason=clear["reason"] if clear else None,
                          removal_evidence_ids=clear["evidence_turn_ids"] if clear else []))
    return dict(id="tree", title="Tree origins: a mother and child",
                source=audit["source"]["url"], attribution=audit["rights"]["attribution"],
                license=audit["rights"]["license"], basis="Archived Edge workspace frame times and server "
                "receipt of completed words relative to estimated text replay; no original audio timestamps.",
                end_ms=end, turns=turns, cards=cards, registered_split="DEVELOPMENT",
                archive="reports/actual-parent-child-retirement-20261125/tree", source_hashes=HASHES.copy(),
                archived_model=audit["model"], source_duration_ms=None,
                estimated_dialogue_ms=audit["replay_duration_ms"],
                actual_family_use=None, parent_timing_ratings=None)
