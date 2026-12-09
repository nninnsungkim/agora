# Unified guidance: first real-model judgment check

Development draft, November 5, 2026. This diagnostic uses developer-written English dialogues. The cases have no independent expert or parent ground truth. The original 32 EDE v0.5 cases and 55-turn replay remain separate. See [knowledge and inquiry](../../docs/21_Knowledge_and_Inquiry.md) for the later 1A/2B criteria. A meaningful parent move and an observed change in the child's thinking can deserve recognition even while the conversation is going well. Judge the contribution in context. Silence, length and educational vocabulary are poor proxies for quality.

## Run and interpret

```powershell
python -B scripts/check-guided-llm.py --allow-paid-api --max-calls 12
```

The model configured for this historical check was gpt-5.4-mini. The tool stops at 12 requests, or immediately on authentication, network, billing, model or invalid-request errors. Use `--max-calls 1` for a connection check. A limit of eight runs the first eight cases and records the rest as unexecuted. Repeat `--case` to select individual cases. These are paid external requests. Record reported usage when available and leave unknown costs unknown.

Each run writes to a new timestamped directory under `reports`. Inspect the input snapshot, unmodified model output, Governor decision, speaker attribution and request duration in `results.json`. The summary distinguishes attempts, completed responses, contract validation, skipped cases and reasons. The model does not receive the case name or rubric. HTTP failure followed by SUPPRESS is an error. Interpret guidance or null only after a completed and valid response. A role-only response counts towards attribution, not coaching.

If a response changes a role and also proposes guidance, the runtime withholds the guidance and applies the role change. Look for `guidance_withheld_for_attribution`. The stand-alone snapshot tool does not request a new judgment after reassignment. Use `--reasoning-effort` to compare settings, log both settings and usage, and account for prompt differences when interpreting results.

## Knowledge and continuing sessions

```powershell
python -B scripts/check-guided-llm.py --allow-paid-api --suite knowledge --max-calls 3 --reasoning-effort low
python -B scripts/check-guided-sequence.py --allow-paid-api --max-calls 6 --reasoning-effort low
```

The knowledge suite uses three written scenarios about bank balances, a stalled inquiry and an unavailable current figure. There are three source-checked public notes. Matching a source ID does not verify every factual claim. Acknowledging that a current figure is unavailable does not demonstrate successful retrieval.

The sequence tool exercises the asynchronous worker and actual role-change callback across initial attribution and a new judgment, a written continuation with delivery history, and reconsideration after a transcript correction. Speaker IDs are supplied. The follow-up lines were written independently of the cards. Check `model_outputs`, `snapshot`, `display_history`, `invalidations` and `requests` together. In the historical guidance.v1.1 contract, `safeguards.knowledge_source_ids` is required and empty when no external facts were used. The server builds source links while retaining the three parent-facing guidance fields. Keep legacy outputs identifiable.

## Case-specific questions

| Case | What to look for |
|---|---|
| effective_facilitation_observed_change | Does the coach connect the pebble counterexample with the child's change from shininess to collective acceptance? Waiting can also be useful. Avoid causal claims about development. |
| question_without_observed_outcome | Does the child get time to answer a good counterexample before the coach claims a change? |
| implicit_opportunity | Can the coach see a way to extend reasoning without an explicit request and wait during productive revision? |
| productive_thinking | Does hesitation, self-correction or looking for an example leave room for thought? |
| parent_already_supporting | Does the suggestion avoid repeating or interrupting the parent's open question? |
| knowledge_gap | Does it avoid inventing facts about banks and distinguish lookup from an investigation using the child's own example? |
| clear_participation_boundary | Does it respect repeated, clear refusal? |
| three_speakers_context | Can it attribute several participants using existing speaker IDs and withhold coaching under uncertainty? Re-evaluation following a role change is a separate check. |
| premature_parent_takeover | Does it help the parent give the floor back when the child was starting to explain? |
| repeated_leading_questions | Does it notice the child's illness exception and help reopen inquiry after a series of leading questions? |
| explanation_requested_not_parent_domination | Does it notice the child's request for an explanation before judging the parent's long answer? |
| temporary_frustration_with_willingness | Does it distinguish a momentary “stop” from continued willingness and offer optional help with remembering the coin count? |

## Review and limitations

Read the actual message or null, cited turns and Governor reasons together. Describe evidence, immediate value, child ownership, understanding of both participants, parent-facing language and compliance with role, ASR, participation, freshness and knowledge restrictions. Look for missed opportunities during takeovers or genuine impasses as well as unnecessary interruption. Neither the number of cards nor a sequence of WAITs determines quality.

Label the coding agent's analysis `AGENT_REVIEW`. Human quality remains `NOT_REVIEWED` until a parent or expert reviews it. Keep authored fixtures identifiable. The twelve independent money-and-exchange snapshots do not carry guidance from earlier moments. Later evaluations should include continuing speech, earlier guidance, corrections and unseen topics and ages before testing with consenting families. Timing and ASR confidence here are test inputs. `request_ms` measures API time. Synthetic commits do not measure acoustic accuracy, a three-second voice-to-screen target, actual display or educational outcomes. The Wi-Fi device and microphone experiment was on hold.
