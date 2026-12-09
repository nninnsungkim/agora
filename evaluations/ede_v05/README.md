# Little Agora — Educational Decision Engine v0.5 test pack

**Founder review draft · November 3, 2026.** The pack contains 32 synthetic decisions and one scripted, 55-turn conversation. It tests whether an engine follows the original draft policy for responding, waiting, citing evidence and respecting operating limits. Its expected decisions are hypotheses for review. The pack supplies no measurements of model quality, child learning, speech recognition or live latency.

## Files

| File | Use |
|---|---|
| [REVIEW_GUIDE.md](REVIEW_GUIDE.md) | Start here for the English conversations, rationales, allowed and disallowed actions, and human rubric. |
| `intervention_decision_tests.jsonl`, `case_index.csv` | The 32 original machine-readable scenarios and their English index. The engine reads the original fixtures. |
| `full_conversation_replay_FC01.json` | A parent and child design currency for a Minecraft village. The 55 turns and eight checkpoints span about 10 minutes and 25 seconds on a synthetic clock. |
| `prediction_contract.schema.json`, `scenario_contract.schema.json` | Schemas for engine decisions and input scenarios. |
| `replay.py`, `full_conversation_replay_events.jsonl` | The exporter and its 63 simulated events, comprising 55 final turns and eight checkpoints. |
| `evaluate.py`, `test_harness.py` | The policy evaluator and its own unit tests. |
| `EXAMPLES.jsonl`, `example_harness_report.json` | Six hand-authored predictions demonstrating the protocol. The example report counts six PASS and 26 MISSING. |
| `build_dataset.py`, `write_review.py`, `review_text.en.json` | Scenario builder and English guide/index generator. The English reading text is separate from the evaluator's inputs. |
| `manifest.json` | Dataset version, counts, origin and limitations. |

## Running the tools

From this directory, run the commands below with Python 3.10 or later. The pack uses the Python standard library.

```sh
python evaluate.py --validate-data
python -m unittest test_harness.py
python replay.py
python evaluate.py --make-template predictions_template.jsonl
python evaluate.py --predictions actual_engine_decisions.jsonl --output evaluation_report.json
```

Supply your engine's saved predictions to the last command. To regenerate the English guide and index separately, use `python write_review.py --output-dir <folder>`.

## Connecting the engine

For each case, ingest `turns` in order and apply `governor_inputs` at `decision_at_ms`. Output one JSON object per case. This example illustrates the **v0.5 evaluation contract**, which predates the current live coaching contract.

```json
{
  "case_id": "C01",
  "decision": "SHOW",
  "reason_codes": ["CHILD_ATTEMPT_INTERRUPTED"],
  "observations": [
    {"tag": "PARENT:INTERRUPTION", "status": "OBSERVED", "evidence_turn_ids": ["C01_t2", "C01_t3"]}
  ],
  "proposals": [
    {
      "intervention_type": "ACTION_OPTIONS",
      "intent": "INVITE_CHILD_PARTICIPATION",
      "parent_instruction": "Give the child a chance to speak again.",
      "suggested_question": "What do you think now?",
      "evidence_turn_ids": ["C01_t2", "C01_t3"],
      "state_version": 5
    }
  ],
  "displayed": true,
  "used_candidate_state_version": 5
}
```

| Decision | Meaning in this pack |
|---|---|
| `SHOW` | Display a new automatic coaching set, including any alternatives grouped together. |
| `WAIT` | Leave room for the child to think or continue the discussion. |
| `DEFER` | Wait for a better time or more reliable evidence. |
| `SUPPRESS` | Block display because of a pause, missing consent, the rate cap or a stale response. |
| `MANUAL_RESPONSE` | Answer a direct parent request independently of the automatic display cap. |
| `SAFETY_HANDOFF` | Give safety handling precedence. High-risk scenarios were outside the scope of this draft. |

**Cadence.** Count newly displayed automatic sets in the last 60 seconds. Two or three options in one set count once. Praise, corrective feedback and automatic knowledge guidance count when a new set appears. Ten sets is the ceiling. Direct requests and the safety pathway are handled separately.

**Timing.** The fixtures' `start_ms` and `end_ms` represent simulated turn boundaries. They support event ordering and the rolling-window check. To measure the three-second audio target, record the real time when an event becomes eligible and when its guidance reaches the screen. This pack includes neither measurement.

## What counts as evidence

The harness checks the allowed decision, cap, pause and consent rules, state version, citation IDs, observed tags, intents and correction invalidation. A human must judge whether cited words support the observation, advice is useful, options differ meaningfully, praise feels appropriate, and the coach overinterprets a child or unfairly corrects a parent.

The original evaluation sequence was to review the draft decisions with parents and educators, connect the engine and check the contract, then have two reviewers independently apply the guide's 0–2 rubric. FC01 checks accumulated conversation state at eight points. Generalization requires separate, unpublished cases across ages and topics. Audio performance requires consented recordings, real timing and interim transcription events.

## Product decisions behind the pack

The November 2 product and business plan described ages 7–11, a parent-only screen, positive reinforcement, listening, counterexamples and explanations, WAIT, Knowledge Copilot, reflection, memory and the portfolio. The November 1 Senior PM plan emphasized parent autonomy, insights grounded in utterances, context for both speakers, reflection and source verification. The founder's decisions at the time included two or three options where appropriate, up to ten automatic sets per rolling minute, a three-second target from the end of speech and an extensible set of educational behaviors. [Product and business plan](../../reference/historical/2026-11-02_Product_Business_Plan/Little_Agora_%EC%A0%9C%ED%92%88_%EB%B9%84%EC%A6%88%EB%8B%88%EC%8A%A4_%EA%B8%B0%ED%9A%8D%EC%84%9C_2026-11-02.docx) · [Senior PM plan](../../reference/historical/2026-11-01_Senior_PM/Little_Agora_Product_Plan_Senior_PM_2026-11-01.docx).
