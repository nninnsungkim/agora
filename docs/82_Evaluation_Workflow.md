# Evaluating code stability and coaching quality

2026-11-22. Reuse the current Engine, parser, regression tests and human review screen. Start by replaying saved real responses offline. This workflow keeps Soniox, the Governor, the production code and the number of review stages intact.

## Four stages, four different questions

| Stage | Question | Method and outcome |
|---|---|---|
| Code regression | Does the same input parse, persist, survive updates and invalidate correctly? | Run existing unit tests and replay saved real responses. Record PASS or FAIL under `stability`. |
| Model judgment | Does one changed factor add something useful? | Declare the hypothesis, variable, data version and acceptance criteria first. Request approval before paid comparisons. |
| Held-out validation | Does the result generalize to conversations never used for development? | Report reserved validation results separately from development. This stage has not been run. |
| End-to-end experience | Does the actual worker deliver, retain and retire guidance on screen? | After the preceding stages, replay a few cases with the existing worker and browser tools. Report display latency only after observing the actual screen. |

Test counts, card counts and recorded utterance observations cannot measure coaching quality. Replaying previous outputs tests their handling by today's code. It does not measure today's model on new requests. Authored follow-up dialogue cannot establish actual parent behavior or child learning.

## One offline run

Run in the project directory. Network access is blocked during the checks. The command needs no secret or external service. Select a new output directory on every run to preserve existing results.

```powershell
$env:PYTHONPATH='.local/family-python;.local/web-python;.'
python -m evaluations.coaching_loop.benchmark --out reports/my-offline-check
```

- `report.json` records stability, unreviewed quality, the data split, zero network calls and production hashes separately.
- `stability-tests.txt` records existing tests for evidence, consent, correction, attribution, duplication and cadence.
- `metadata-regression.json` records the existing optional-metadata validator's results.
- `quality-package.json`, `quality-review.html` and `quality-review.md` show the original inputs and saved model responses. Human ratings start empty.
- `quality-summary.json` reports `NOT_REVIEWED` and null rates until the responses receive human review. Passing code checks does not confer a quality pass.

The 28 archived responses use three paths. Twelve feedback examples pass through the current parser and Engine, two follow-up observations through the current parser, and 14 conundrum responses through the optional-metadata validator. These paths are not a full worker replay. An original response with no observation must remain empty. The harness may never synthesize a successful observation.

## Development and validation datasets

`benchmark_registry.json` pins the paths and hashes of conversations and real responses previously used for development. Excerpts of the apple-seed/tree-origin source, authored follow-ups and repeated runs all belong to one development family. Reject splits with overlapping sources, families, students, tutors or content hashes.

The development registry contains 7 source or conversation families. The 28 responses in this regression come from only **three families: apple seeds, the AI story and the map debate**. They cannot stand for 28 independent family conversations.

`validation_reserve.json` reserves 2 previously obtained CC BY 4.0 TutorMoments sources as `RESERVED_NOT_RUN`. The original JSONL lines and dataset cards remain byte-for-byte intact. Their sessions, students and tutors do not overlap known development data. A search of local executable files found no earlier references to those IDs. External exposure is unknown.

Both reserved conversations are real K–12 math tutoring. Their setting differs from parent–child inquiry. Individual age and language metadata are incomplete, and machine transcripts may contain errors. Review language and suitability before using them. Reservation does not confer a quality pass. If any reserved source later informs development, move its entire leakage group to the development split and find a new validation source.

## Quality review and existing exports

`quality-review.html` reuses the human review interface. The conversation and real response remain visible without JavaScript. Enter ratings and export JSON in the browser. Keep responses, errors, WAIT and unreviewed items distinct. A draft withheld for a metadata error remains inspectable. Exclude such error samples from rates of successful delivery and shallow responses.

Use the existing five criteria. For added value, look for a new distinction, fact, counterexample or investigation method. For repetition, check whether the child already made the suggestion. The existing fields do not separately measure child ownership or usefulness on a later glance. Mark those outcomes `NOT_MEASURED` and record specific comments. Report the dimensions individually.

Aggregate exported ratings:

```powershell
python -m evaluations.coaching_loop.benchmark --quality-package reports/my-offline-check/quality-package.json --ratings "C:/Users/carlk/Downloads/little-agora-human-review.json" --quality-output reports/my-offline-check/entered-quality-summary.json
```

Reject a review as `INVALID_REVIEW` if its source, response, provenance, run or dataset hashes do not match. Use `PARTIALLY_REVIEWED` for partial coverage and `NO_COMPLETED_REVIEWS` when no rating has been completed. Report separate denominators for development and validation, and for actual sources and authored material. The export does not cryptographically certify who reviewed it.

## Before the next model experiment

`experiment_template.json` is a blank planning form. Fill it in for review before a run.

- Declare a hypothesis, primary metric and threshold.
- Pin the data version, conversation IDs and split.
- Record the baseline and candidate model, reasoning settings, prompt, context, output_contract, scheduler and retrieval.
- A single-factor experiment may contain only one actual difference. Declare multiple differences as a `system_comparison` and avoid attributing their combined effect to an individual factor.
- Pin Soniox and Governor hashes. Plan validation neither runs a model nor authorizes cost.

```powershell
python -m evaluations.coaching_loop.benchmark --experiment evaluations/my-experiment.json
```

Resolve harness, source and integration problems offline. Make new calls only where model judgment is needed. Replaying the whole conversation repeatedly until the same error disappears biases the result. Use the full worker and browser for the necessary final integration cases. Existing paid tools retain their limits and approval requirements. This offline command has no paid-execution option. [First regression results and limits](../reports/eval-process-20261122/REPORT.md) · [Data split audit](../reports/eval-process-20261122/SPLIT_AUDIT.md).

## Compare the same dialogue with 0, 3 and 8 seconds of extra delay

From the project root on Windows, use a fresh output folder and keep the build and
runtime fixed for all three arms. The default fixture uses the 15 published
parent–child turns from Franse et al., Table 3. Replay intervals are estimates.
The fixture responds to the evidence received so far with a fixed authored
card and retirement judgment. [Source transcript and provenance](../evaluations/coaching_loop/development_sources/black-box-parent-daughter.json)

```powershell
$env:PYTHONPATH="$PWD\.local\family-python;$PWD\.local\web-python;$PWD"
python -B -m evaluations.coaching_loop.delay_benchmark --fixture --out .local/coaching-delay-test
```

The feeder follows the same timed word and final events in every run. The
injector starts a monotonic wait after each coaching response arrives. The
request packet remains fixed while the feeder and the production scheduler
continue. Scope checks keep their ordinary timing and budget. A separate
record captures the requested delay and the actual wakeup for each response.
The audit rejects changed source text, incomplete input, future evidence,
unverified browser acknowledgments and failures rather than pooling them with
successful arms.

`comparison.json` reports the sample count, median and nearest-rank p95 for
each available stage. A null value marks a stage with no measurement. Input
receipt against the replay schedule, worker queueing, generation, any scope
check and display all use their recorded clocks. A semantic state transition is
recorded when an open question changes in the Engine. Its receipt-to-update
measurement uses the latest cited final. Timing for a card from the same work
is available only when its work ID matches the recorded state transition.
`final_to_work_start_ms` may be negative when work starts on an earlier
snapshot before compatible final evidence arrives. These measurements omit
microphone capture and Soniox, and a single displayed card gives only one
sample for delivery.

Every five seconds during the source tape, Edge samples the stack without
scrolling or opening details. Readable card leads, fully visible cards, visible
words and changes between glances are mechanical indicators of what is
available. Reading, interruptions in family conversation, learning and
semantic quality remain unmeasured until the applicable study or review.
Exact repeated text is counted separately from semantic repetition.

To review quality, open `blind-review.json` and complete a copy of
`ratings-template.json` without consulting `arm-key.json`. The packet gives
the exact transcript prefix received by each paint or scheduled glance, the
wording then visible and earlier visible card wording. Blank glances can
still be rated for whether help was needed. Use null for uncertain items.
The scorer reports denominators and leaves unreviewed rates null.

```powershell
python -B -m evaluations.coaching_loop.delay_benchmark --out .local/coaching-delay-test --ratings .local/coaching-delay-ratings.json
```

A new real-model comparison uses an explicitly approved public source and
`--allow-paid-api --max-requests-per-arm N` with a total cap of `3 × N`.
Count both generation and scope requests, and keep each attempt in its
run-specific journal. For a quality comparison, review source access, the
three arms and success criteria before any request goes out. Earlier model
results remain separate observational evidence. [Fresh model and Edge replay](../reports/actual-parent-child-retirement-20261125/review.html)

## Close a development iteration with an explicit decision

Use the existing parent timing review to decide whether the display change deserves
a test on an independent family discussion. Run the ordinary offline benchmark
first. The following command reads that run and the existing Edge measurement.
It works before anyone submits a review. Supply the optional `--ratings` export
after a parent completes the matching page and choose a new output filename.

```powershell
python -B -m evaluations.coaching_loop.iteration --comparison-dir reports/returning-glance-20261126 --stability .local/iteration-loop-20261126-baseline/report.json --out .local/timing-decision.json
```

The unit is a paired timing judgment on a fixed piece of wording. Both actual
display times and the shuffled arm order are bound to the review package.
Each session reports never-visible points, excerpt-end censoring and a parent's
optional report of missing help, including sessions with zero candidates.
The form records at most one unprompted missed opportunity per session. A
blank screen counts as a missed opportunity only when a human identifies the
need. The case-level answer cannot attribute that gap to either timing policy.
The form also collects a window for asking the child aloud. Parents can read
hints well before speaking; that window is kept out of the display verdict.

For this development diagnostic, a paired win means the parent judges only
the candidate's display timing acceptable. The reverse is a loss. An authored
timing control, a point first available after the excerpt, and an unanswered
comparison have separate counts. Regression failure stops the iteration.
Unrated moments, unresolved whole-conversation coverage or a missing parent
review leave the decision open. More paired wins than losses on a fully
reviewed packet justifies a new timing test on unused material. The reviewer
role is self-reported. Reviewers and family sources are the independent units;
several moments in one conversation do not represent several families.

Use the existing five-question quality review to compare generated wording,
including its evidence, usefulness and repetition. The fixed-wording exercise
can establish neither better generation nor actual family use. Register the
factor and group by whole source and family before opening an appropriate
holdout. If a holdout informs the next revision, put its whole group into
development for future iterations. Math-tutoring reserves can test engineering
transfer; a recommendation about family inquiry requires relevant family data.
