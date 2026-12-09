# Evaluating the coaching loop

Start with the offline regression against archived actual model responses. The command checks the source hashes and the development/validation split. It writes separate results for software stability and human quality review.

```powershell
python -m evaluations.coaching_loop.benchmark --out reports/my-offline-check
```

The [evaluation procedure](../../docs/82_Evaluation_Workflow.md) and [first offline run](../../reports/eval-process-20261122/REPORT.md) explain how to interpret these results.

The historical tools below have narrower measurement scopes, including blocking replay and simulated render acknowledgements. Before a paid experiment, identify the hypothesis, single changed factor, data version and decision criteria, and confirm the call budget.

# Sequential coaching feedback-loop diagnostic — historical diagnostic

Four fictional English conversations, six checkpoints each: curiosity, creative thinking, critical thinking, adaptive persistence. Each starts with productive child thinking, moves through a stalled moment, then shows later behavior. The near-matched moments test whether the coach waits when the child already has a useful next step.

Only earlier turns enter each request. The same engine carries plans, rendered-card history, and observations through each case. A single shared model adapter enforces the **24-attempt global limit** across all four cases. There is no search, audio, family storage, fallback, or retry. Two consecutive errors stop the run. Existing runs cannot be overwritten.

Offline plumbing check, **not AI performance**:

```powershell
python -m evaluations.coaching_loop.run --out reports/coaching-loop-fixture
```

Real model diagnostic, only after explicit cost and network authorization; server-side `OPENAI_API_KEY` must be configured:

```powershell
python -m evaluations.coaching_loop.run --allow-paid-api --max-calls 24 --out reports/coaching-loop-real
```

`--max-calls` may reduce the budget but cannot exceed 24. `--model` and `--reasoning-effort` are optional; omission uses the existing GuidedReasoner defaults. No separate model preflight consumes a call.

## Matched delivery comparison

The optional `paired` suite contains six new fictional sessions with two moments each: three matched pairs contrasting independent progress with stagnation, a genuine criterion revision with repeated parent wording, and an adapted practice attempt with another full restart. These are transfer diagnostics, not independently established educational truth. The targets never enter the model context.

`--profile v14` uses the frozen prompt from `reports/coaching-loop-20261113/real/prompt.txt` and the full v1.4 input/feedback contract. `--profile v15` uses the current compact input and delivery contract. Both use the same model, reasoning effort, evidence, timing conventions, and unchanged Governor. This comparison changes the supported system behavior; it does not isolate prompt quality alone. Prior outputs remain untouched. You can provide an explicit `--prompt-path` when reproducing a different frozen baseline.

After authorization for **24 fresh requests total**, run each profile once with a 12-attempt limit:

```powershell
python -m evaluations.coaching_loop.run --allow-paid-api --max-calls 12 --profile v14 --suite paired --out reports/coaching-loop-paired-v14
python -m evaluations.coaching_loop.run --allow-paid-api --max-calls 12 --profile v15 --suite paired --out reports/coaching-loop-paired-v15
```

Each command has its own hard budget; these two commands together permit at most 24 attempts. Do not rerun either as part of the same allowance. Identical initial dialogue does not make later internal state identical: each profile retains its own admitted cards and loop history. That divergence is the behavior being tested. Fixed later speech is never evidence of a card causing an improvement.

Offline authored fixtures remain v1.4 only; `--suite paired` is supported in that mode. v1.5 mechanics use the independent engine regression tests rather than pretending v1.4 fixtures exercise its admission policy.

Open `review.html` to read each conversation, the card actually admitted by the Governor, the recorded feedback loop, and request duration. Export personal ratings separately. `audit.json` retains exact inputs, outputs, decisions, provider telemetry, and learning histories. Real runs additionally retain the exact prompt. Provider errors remain errors; withheld guidance does not become deliberate WAIT. A previously displayed card may still be visible after WAIT and is labeled accordingly.

The fixture mode emits authored plans/reviews/cards to exercise the engine. It must not be used to assess educational judgment. Real outputs need human review; the expected timing windows are **DRAFT**, not an automated truth label. Ratings assess insight, evidence, usefulness, repetition, and timing—not the child's ability.

The replay uses authored turn durations and pauses, then adds measured model duration before Governor commit. Render ACKs occur at a **simulated** 50 ms after issuance. The reported text-end-to-simulated-render value is a diagnostic proxy, not microphone-to-card latency or proof of the three-second device goal. This blocking replay does not test overlapping requests, changing audio while a request is in flight, or network/device capture time; regression tests cover stale state separately.

All later dialogue is fixed in advance. Even when a later fictional parent turn resembles a card, this does not establish real parent uptake, model causality, or a learning benefit. An observed response may justify changing the next coaching decision without justifying a claim that the coaching caused growth.
