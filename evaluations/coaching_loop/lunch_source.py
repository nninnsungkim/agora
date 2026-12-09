"""Replay the supplied, source-checked lunch transcript on its recorded timeline.

Only spoken English below the transcript heading enters the replay. Printed
timestamps identify approximate *word anchors*, not acoustic endpoints. A
conservative final-only arrival after the next distinct anchor prevents the
first word in a long passage from disclosing its ending to the coach.
"""
from bisect import bisect_right
from hashlib import sha256
import argparse
import json
from pathlib import Path
import re

from .delivery import event


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "reports/family-dialogue-review/school-lunch-turns.md"
VIDEO = "https://www.youtube.com/watch?v=m8BjVqbn7h8"
EPISODE = "https://rss.com/podcasts/the-follow-up/939540/"
TEXT_HASH = "43db1fc17072509d95327643005ceaea6516ccb72a7a401681befb0f5522d29e"
TAG = "USER_SUPPLIED_SCHOOL_LUNCH_TEXT"
DURATION_MS = 1_008_000  # time shown by the source player; includes the closing music
STREAM_END_MS = 995_000  # start of the source's final music cue, 16:35
ROW = re.compile(
    r"^(?:\[≈(?P<min>\d\d):(?P<sec>\d\d)(?P<later>¹)?\]"
    r"\(https://www\.youtube\.com/watch\?v=m8BjVqbn7h8&t=(?P<href>\d+)s\)|"
    r"See section time|구간 시각 참조)　\*\*(?P<label>[^*]+)\*\*　(?P<text>.+)$"
)
SPEAKERS = {
    "Eden · 아이": ("Eden", "CHILD"),
    "Eden · 아이 · 잡지 낭독": ("Eden", "CHILD"),
    "Noah · 아빠": ("Noah", "PARENT"),
    "혼합·미확정": ("Unresolved", "UNKNOWN"),
    "화자 미확정": ("Unresolved", "UNKNOWN"),
}
# Archived tape digests include the original review labels. A translated
# caption must still identify the exact same reviewed turn.
ARCHIVED_LABEL = {
    "Eden · child": "Eden · 아이",
    "Eden · child · reading from magazine": "Eden · 아이 · 잡지 낭독",
    "Noah · father": "Noah · 아빠",
    "Mixed / unresolved": "혼합·미확정",
    "Speaker unresolved": "화자 미확정",
}


def parse_source(markdown):
    heading = re.search(r"^## (?:Full conversation|전체 대화)\r?$", markdown, re.MULTILINE)
    if not heading:
        raise ValueError("Missing transcript section")
    turns = []
    for line in markdown[heading.end():].splitlines():
        if not line.startswith(("[≈", "See section time", "구간 시각 참조")):
            continue
        match = ROW.fullmatch(line)
        if not match:
            raise ValueError("Unrecognized reviewed transcript row")
        label = ARCHIVED_LABEL.get(match["label"], match["label"])
        if label not in SPEAKERS:
            raise ValueError("Unrecognized reviewed transcript row")
        anchor = None
        if match["min"] is not None:
            seconds = int(match["min"]) * 60 + int(match["sec"])
            if seconds != int(match["href"]):
                raise ValueError("Source link disagrees with the transcript clock")
            anchor = seconds * 1000
        name, role = SPEAKERS[label]
        turns.append(dict(original_turn_number=len(turns) + 1, role=name,
                          speaker_id=None if role == "UNKNOWN" else name.lower(),
                          speaker_role=role, reviewed_label=label,
                          source_word_anchor_ms=anchor,
                          anchor_after_first_word=bool(match["later"]),
                          magazine_reading="잡지 낭독" in label,
                          text=match["text"]))
    # Edits to the attached wording or dropped material must be visible.
    words = "".join("".join(turn["text"].split()) for turn in turns)
    if sha256(words.encode()).hexdigest() != TEXT_HASH:
        raise ValueError("The supplied English text changed or a fragment is missing")
    anchors = [t["source_word_anchor_ms"] for t in turns if t["source_word_anchor_ms"] is not None]
    if (len(turns) != 188 or len(anchors) != 168 or anchors != sorted(anchors)
            or not anchors or anchors[-1] >= STREAM_END_MS):
        raise ValueError("The reviewed transcript or source timeline changed")

    # Preserve source order at tied anchors, including the two voices in 13:07.
    # For an unanchored fragment keep it at the same conservative receipt as
    # the preceding passage rather than invent a word clock or extra pause.
    boundaries = sorted(set(anchors)) + [STREAM_END_MS]
    previous = 0
    for turn in turns:
        known = turn["source_word_anchor_ms"]
        if known is not None:
            previous = known
        boundary = boundaries[bisect_right(boundaries, previous)]
        turn["start_ms"] = previous
        turn["end_ms"] = boundary
        turn["release_ms"] = boundary + 1000
    return turns


def tape_digest(turns):
    payload = [[t["original_turn_number"], t["speaker_role"], t["reviewed_label"],
                t["source_word_anchor_ms"], t["start_ms"], t["end_ms"], t["release_ms"],
                t["text"]] for t in turns]
    return sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def lunch_case(path=SOURCE):
    path = Path(path)
    turns = parse_source(path.read_text(encoding="utf-8-sig"))
    return dict(
        id="school-lunch-eden-noah", topic="Should schools have longer lunch periods?",
        source=dict(tag=TAG, url=VIDEO, publisher_url=EPISODE,
                    attribution="The Follow Up, Eden and Noah, School Lunch Too Short?, 2022-09-26",
                    text_origin="Founder-supplied English transcript; speaker and word anchors audited against original audio.",
                    tape_sha256=tape_digest(turns), supplied_text_sha256=TEXT_HASH,
                    section_word_hash_ignores_whitespace=True),
        rights=dict(basis="USER_SUPPLIED_TRANSCRIPT_FOR_REQUESTED_COMPARISON",
                    open_license_verified=False, public_redistribution_cleared=False),
        source_timing="ANCHORED_TEXT_COMPLETION_ESTIMATE",
        timing_note="Finals arrive one second after the next strictly later word anchor; actual speech endpoints, overlaps and ASR arrival are not measured.",
        role_mapping={"Eden": "CHILD", "Noah": "PARENT", "Unresolved": "UNKNOWN"},
        display_names=dict(parent_name="Noah", child_name="Eden"),
        source_duration_ms=DURATION_MS, trial_window_ms=DURATION_MS + 1000,
        capture_window_ms=DURATION_MS + 35_000, opening=True,
        screen_samples_ms=[], transport="STREAM_EVENT_QUEUE",
        source_turns=turns, timeline_origin="Original video clock including the opening music")


def lunch_schedule(case, sid, anchor):
    if case["source"]["tape_sha256"] != tape_digest(case["source_turns"]):
        raise ValueError("Replay input differs from the frozen source")
    schedule = []
    for turn in case["source_turns"]:
        number = turn["original_turn_number"]
        role = turn["speaker_role"]
        ready = anchor + turn["release_ms"]
        payload = event(sid, f"t{number}", role, turn["text"],
                        anchor + turn["start_ms"], anchor + turn["end_ms"])
        payload.update(event_id=f"lunch-source-{number}", speaker_id=turn["speaker_id"],
                       source=TAG, timing_source="SERVER_ESTIMATE",
                       role_source="UNASSIGNED" if role == "UNKNOWN" else "MANUAL_INPUT",
                       asr_confidence=None, speaker_confidence=None)
        schedule.append((ready, payload))
    return schedule


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    case = lunch_case(args.source)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(dict(turns=len(case["source_turns"]), duration_ms=DURATION_MS,
                          sha256=case["source"]["tape_sha256"])))
