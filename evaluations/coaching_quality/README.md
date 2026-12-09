# Little Agora coaching comparison

The comparison changes only the coaching instructions. Both arms use the existing Guided Reasoner, `coaching.context.v3`, `guidance.v1.3`, and Governor. Each experiment has six fictional English snapshots. For `next-useful-move` and `smallest-hint`, `current` uses the live prompt and `experimental` appends the selected instructions. The first set uses a frozen source for the Moon case. The second set uses the same frozen source before and after a coin demonstration. [NASA Science](https://science.nasa.gov/moon/top-moon-questions/) · [Institute of Physics](https://spark.iop.org/reappearing-coin)

For `originality`, the `experimental` arm uses the live prompt and the `current` arm removes only the new originality section. Review whether the parent could use the card to notice a specific idea the child introduced or help the child find a new direction. Check who introduced the idea, what changed about the approach, and whether the child still has a meaningful decision to make. The cases include two opportunities to wait and four opportunities for a card. The trial measures coaching judgment on six snapshots. A family session is needed to observe whether the child subsequently develops an idea of their own.

Run from the repository root:

```powershell
# Read the cases without an API key or paid calls.
python -B -m evaluations.coaching_quality.run --out reports/coaching-preview

# Run only with authorization for up to 12 calls and OPENAI_API_KEY in the process environment.
python -B -m evaluations.coaching_quality.run --out reports/coaching-run --real-model --allow-paid-api

# Select the follow-up cases and prompt.
python -B -m evaluations.coaching_quality.run --experiment smallest-hint --out reports/smallest-hint-run --real-model --allow-paid-api

# Preview the originality cases and matched prompts.
python -B -m evaluations.coaching_quality.run --experiment originality --out reports/originality-preview
```

The output directory must be new. Each arm gets at most six requests, with no retries and no live search. The model, reasoning effort, stream setting, request cap, schema, controls, time of the snapshot, and supporting evidence are matched. The replay advances time by actual reasoner duration before the Governor makes its decision. It issues no render acknowledgments. This estimates decision behavior from a static text snapshot; it cannot measure end-to-end live timing or what happens in later turns.

Share only `blind/review.html` with reviewers. Its transcripts and results work without JavaScript; saving ratings and exporting JSON require JavaScript. `private/audit.json` has the answer key, the inputs, the provider replies before Guided validation, decisions, and telemetry. Keep it out of blind review. The two saved prompts let you reproduce the instructions independently of later edits.

After the reviewer exports their ratings, use the private audit to score the result:

```powershell
python -B -m evaluations.coaching_quality.score reports/coaching-run/private/audit.json path/to/little-agora-coaching-review.json
```

Advance to a larger test only if the reviewer agrees with both target waits, finds at least three of the four target interventions appropriate, prefers the experimental arm more often than the current arm, and finds no evidence or child agency issues in the experimental responses. Missing judgments and comparisons confounded by request errors or withheld responses remain inconclusive. The test measures what a parent says they would use; it cannot establish use during a session or changes in the child’s thinking.
