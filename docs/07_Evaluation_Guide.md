# Evaluation data and interpretation

## Assets
- 32 micro cases: `evaluations/ede_v05/intervention_decision_tests.jsonl`
- 1 full conversation: `full_conversation_replay_FC01.json` (55 turns, 624500ms, 8 checkpoints)
- schemas: `scenario_contract.schema.json`, `prediction_contract.schema.json`
- Python: `evaluate.py`, `test_harness.py`, `replay.py`
- Reviews: `REVIEW_GUIDE.md` / `case_index.csv`

## Run
```
cd evaluations/ede_v05
python evaluate.py --validate-data
python -m unittest test_harness.py
python replay.py
python evaluate.py --make-template predictions_template.jsonl
```
Only after the actual ED output:
```
python evaluate.py --predictions actual_engine_decisions.jsonl --output evaluation_report.json
```

## 32 groups
- `parent_positive`: 6
- `parent_corrective`: 8
- `child_thinking`: 6
- `ambiguity`: 4
- `system`: 8

All labels are still. `DRAFT`. Mechanically correct formatting and educationally correct coaching are different.

## Separate Indicators
**Mechanical:** Allow decision, reason code, and reason turn id, rate limit, stale version, consent/pause, correction propagation.

**Human educational review:** assess child ownership of thinking, feedback that avoids blaming the parent, unsupported praise, meaningful differences among 2–3 options, appropriate WAIT, factual verification and screen distraction.

**Voice Processing:** The actual word/turn timestamps, STT partial/final/correction latency, speaker attribution, event-to-display wall-clock. The current full replay time is SIMULATED, so it is not a real 3 second SLO measurement.

## Safe order of experiments
1. Explore the rubric QA and errors in the current case (contrast pairs of the same topic/situation).
2. Check the normal behavior from evaluation pipeline with mock engine.
3. The result after the actual LLM provider connection / cost / model version / system prompt version log.
4. Change the policy/progress by failure, or development/help break if possible.
5. Long-term condition/duplicate/frequency/correction test in full replay.
6. Simulated audio + actual STT + real family testing.

## The Head Trap
- Hardcode the answer by viewing each case_id to pass 32 to 32 conversations = not product performance.
- `EXAMPLES.jsonl` = **mock/example** Not really a model accuracy.
- To say that you measured the real audio latency because the timestamp number was in the file = false claims.
- To claim that the LLM’s self-made child’s response is a real educational effect = false claims.
