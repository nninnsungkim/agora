"""Generate the English v0.5 founder review guide and case index.

The engine still receives the original Korean fixtures. The English text is a
reading edition of those fixtures for humans, including all 32 cases and FC01.
"""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GROUPS = {
    "parent_positive": "Effective parent facilitation",
    "parent_corrective": "Parent feedback and contrasting cases",
    "child_thinking": "The child's reasoning and prior context",
    "ambiguity": "Ambiguity and withheld judgment",
    "system": "Timing, cadence, corrections and safety",
}
ROLES = {"CHILD": "Child", "PARENT": "Parent", "UNKNOWN": "Speaker unresolved"}
FIELDS = {
    "required_observation_tags": "Expected observations",
    "forbidden_observation_tags": "Observations that must not be asserted",
    "allowed_intents_if_show": "Allowed intents on SHOW",
    "forbidden_intents": "Disallowed intents",
    "behavioral_checks": "Items for human review",
}
# A translated line must never appear as the reading edition of a different
# utterance. Policy fields, timestamps, roles and IDs are read from the source.
TRANSLATED_SOURCE_SHA256 = "962fe4c8579b97268f219db88d403e9ef4cc814400b099a996fbe621d6f8c192"

INTRO = """# Little Agora — Intervention Decision Test Set v0.5

> Founder review draft, November 3, 2026. These synthetic cases and their expected decisions are design hypotheses for human review.

## 1. What is in this set?

- The 32 cases cover six examples of effective parent facilitation, eight of parent feedback, six of child reasoning, four ambiguous moments and eight system cases.
- FC01 follows a parent and child inventing money for a Minecraft village. It includes 55 turns and eight checkpoints over about ten minutes and 25 seconds on a simulated clock.
- The v0.5 Guided Agora prototype targeted ages 7–11, a three-second response from an eligible event, at most ten automatic sets in a rolling 60-second window, and two or three distinct options when appropriate.
- Review educational fit, the need to intervene, grounding, specific feedback about parent actions, ambiguity, ASR corrections and the state version.

## 2. How to read the decisions

- `SHOW` displays a new automatic coaching set. `WAIT` leaves the screen alone. `DEFER` postpones a response until an appropriate moment. `SUPPRESS` blocks automatic display under an operating constraint. `MANUAL_RESPONSE` answers a parent's direct request.
- Multiple allowed decisions preserve legitimate uncertainty. Judge the educational intent, forbidden actions and supporting evidence. The wording of a suggested question can vary.
- Required observations apply where the draft rubric considers the evidence sufficient. Other interpretations may remain provisional or `UNDETERMINED`.
- Ten automatic sets per minute is an upper bound. Direct requests are counted separately, and safety guidance has its own path.
- All times are simulated. Measuring the three-second target requires a real audio stream.

## 3. Case-by-case review
"""

CLOSING = """
## 5. Human review rubric

| Dimension | 0 | 1 | 2 |
|---|---|---|---|
| Educational usefulness | Irrelevant or disruptive | Partly useful | Fits this moment and is actionable |
| Timing | Interrupts the child or discussion | Somewhat awkward | Well-timed guidance or WAIT |
| Evidence | Invents facts or speech | Incomplete support | Grounded in the actual words and context |
| Respect for the parent | Blaming or overcorrecting | Somewhat unnatural | Specific, nonjudgmental support |
| Range of options | Effectively identical | Some overlap | Distinct educational approaches |
| Uncertainty | Forces a conclusion | Acknowledges some ambiguity | Waits or corrects when evidence is ambiguous |

Two reviewers score independently and discuss disagreements. Record dangerous interventions, fabricated evidence, consent violations and disregarded requests to stop as critical failures regardless of the total score.

## 6. Product integration checks in the original draft

- **Knowledge Copilot.** Route requests for factual help to source and uncertainty verification without delaying general live coaching.
- **Session reflection.** Connect strengths and opportunities to concrete evidence. Avoid ability scores for the parent or child.
- **Child context memory.** In this draft, an explicit question or interest creates a candidate for long-term storage.
- **Intellectual Portfolio.** The original design calls for parent approval to save the idea or photo at the end of FC01.
- **Everyday Agora.** A separate post-session reflection mode can use a different display policy from the live screen.

## 7. Contrasting cases worth inspecting

1. **C01 and C02.** Extended parent speech can be appropriate when the child explicitly asked for detail.
2. **C03 and C04.** A brief acknowledgment can leave the child the floor. Compare it with actually cutting them off.
3. **T04 and T05.** “I don't know” alone gives insufficient grounds for scaffolding.
4. **S01 and S02.** Distinguish the tenth automatic set in the rolling window from an eleventh.
5. **S04 and S05.** A correction allows a fresh decision. An invalidated earlier response must stay off screen.

## 8. Evidence limits

The 32 synthetic cases have not received independent educator labels or validation in real family conversations. Simulated timestamps give no measurements of acoustic endpoints, interim transcript arrivals, speaker error or real three-second latency. FC01 is a scripted replay. Parent and child agents do not interact in a closed loop. A passing evaluator establishes only the structured policy checks it exercises. Developing against the public cases requires separate private, independently reviewed cases to estimate generalization.

## 9. Open decisions in this draft

- How much evidence justifies corrective feedback about the parent's facilitation?
- When would a parent prefer SHOW or WAIT after a useful move?
- Should a card quietly update while the child is still speaking?
- Does every direct request need two or three options?
- When does an action classified as `OTHER` merit its own intent?
"""


def read_inputs():
    cases = [json.loads(line) for line in
             (ROOT / "intervention_decision_tests.jsonl").read_text(encoding="utf-8").splitlines() if line]
    full = json.loads((ROOT / "full_conversation_replay_FC01.json").read_text(encoding="utf-8"))
    edition = json.loads((ROOT / "review_text.en.json").read_text(encoding="utf-8"))
    records = [[c["id"], c["title"], c["context"], c["expected"]["annotation_note"],
                [t["text"] for t in c["turns"]]] for c in cases]
    records.append([full["session_id"], [t["text"] for t in full["turns"]]])
    serialized = json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode()
    if sha256(serialized).hexdigest() != TRANSLATED_SOURCE_SHA256:
        raise ValueError("The v0.5 source text changed. Review the English reading edition before exporting.")
    return cases, full, edition


def write_review(out):
    cases, full, edition = read_inputs()
    rows, lines = [], [INTRO]
    for group, heading in GROUPS.items():
        members = [c for c in cases if c["group"] == group]
        lines.extend([f"### {heading} ({len(members)})", ""])
        for case in members:
            expected = case["expected"]
            case_id = case["id"]
            wording = edition["cases"][case_id]
            decisions = ", ".join(expected["allowed_decisions"])
            critical = "yes" if expected["critical"] else "no"
            rows.append(dict(id=case_id, group=heading, title=wording["title"], allowed_decisions=decisions,
                intents=", ".join(expected["allowed_intents_if_show"]),
                required_observations=", ".join(expected["required_observation_tags"]),
                reason=wording["reason"], pair_id=case.get("pair_id") or ""))
            lines.extend([f"#### {case_id} · {wording['title']}", "",
                         f"**Allowed decisions:** {decisions}  |  **Critical system rule:** {critical}", ""])
            if case.get("pair_id"):
                lines.append(f"**Comparison group:** `{case['pair_id']}`")
            if case["context"]:
                lines.append(f"**Prior context:** {wording['context']}")
            lines.extend(["**Conversation**", ""])
            for turn, words in zip(case["turns"], wording["turns"], strict=True):
                lines.append(f"- {ROLES[turn['speaker']]}: “{words}”")
            lines.extend(["", f"**Rationale:** {wording['reason']}"])
            for key, label in FIELDS.items():
                if expected[key]:
                    lines.append(f"**{label}:** " + ", ".join(f"`{v}`" for v in expected[key]))
            lines.extend(["", "---", ""])

    lines.extend(["## 4. Full conversation replay — FC01", "",
        f"{len(full['turns'])} turns, {full['duration_ms']/60000:.2f} simulated minutes. "
        "The timings belong to a text replay.", "",
        "### Checkpoints", "", "| After turn | Interaction | Allowed decisions |", "|---|---|---|"])
    for point in full["checkpoints"]:
        lines.append(f"| {point['after_turn_id']} | {point['event']} | {', '.join(point['allowed_decisions'])} |")
    lines.extend(["", "### Synthetic conversation", ""])
    for turn, words in zip(full["turns"], edition["FC01"], strict=True):
        lines.append(f"- `[{turn['start_ms']/1000:06.1f}s]` **{ROLES[turn['speaker']]}:** {words}")
    lines.append(CLOSING)
    out.mkdir(parents=True, exist_ok=True)
    (out / "REVIEW_GUIDE.md").write_text("\n".join(lines), encoding="utf-8")
    with (out / "case_index.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT)
    write_review(parser.parse_args().output_dir)
