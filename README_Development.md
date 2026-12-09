# Agora development guide

Start with the [current architecture](README.md) and the [Windows family experience](docs/75_Family_Voice_Context_Loop.md). The November 8 note and the baseline commands below document earlier development stages.

**November 8 update:** the current [Family Context/coaching design](docs/31_Family_Context_and_Continuous_Coaching.md), [input migration report](reports/family-context-20261108/REPORT.md) and [earlier cleanup report](reports/cleanup-20261108/REPORT.md) supersede retired recognizer/rules-mode and per-record memory-approval instructions. Guided is explicitly unconfigured or real LLM. Onboarding consent replaces recurring memory-selection tasks; actual durable context storage and Obsidian integration remain to build. The instructions below describe the retained original text prototype/evaluation tools; historical actual-call counts are not current totals.


Agora helps parents and children explore a question together and carry their own ideas into a later inquiry. This handoff describes EDE Baseline v0.1, the local text prototype and the SDK 58 iPhone development app. On 2026-11-04 the founder removed the 30-second reflection and paused the script-reading test. The sequence at the time was live transcription, speaker attribution and context recording, then actual coaching. [Guided MVP architecture review](docs/13_Guided_MVP_Architecture_Review.md).

## Open the parent screen

For shared conversation events and context, run `scripts/start-guided-diagnostics.ps1` on a PC. The diagnostics screen accepts synthetic text events. [Guided diagnostics guide](docs/14_Guided_Events_and_Diagnostics.md).

The historical text prototype requires Python 3.10 or later and no external packages. From the repository root, run:

```powershell
python -m src.server
```

Open [the local app](http://127.0.0.1:8765/). Choose today’s question or a topic and confirm that parent and child want to participate in the text session. The original Korean prototype recognized a child utterance equivalent to “Give me a hint” and offered parent actions. Use the conversation review control to correct wording or speaker. Ending the session returns home. Previously saved questions can be viewed, edited, deleted or resumed there. The automatic post-session question-saving screen was removed.

This prototype binds only to `127.0.0.1`. It captures no audio and makes no external model calls. Utterances stay in session memory. Only confirmed questions are written to `.local/agora.sqlite3`. Set `--db-path` to use a different SQLite file. If the default path is in a synchronized folder, operating-system synchronization settings apply. Use synthetic conversations for initial validation. Edit, delete and export saved questions from Home.

## Run the baseline and original evaluation tools

```powershell
python -m unittest discover -s tests
python -m src.ede.evaluate
Push-Location evaluations/ede_v05
python evaluate.py --validate-data
python -m unittest test_harness.py
python replay.py --out ../../reports/original_replay_events.jsonl
python evaluate.py --predictions ../../reports/offline-v01/predictions.jsonl --output ../../reports/offline-v01/original_harness_report.json
Pop-Location
```

The evaluation commands send 32 cases and 55 turns through the engine. The historical default Reasoner uses an offline implementation of Korean surface rules. A PASS in the [run report](reports/offline-v01/REPORT.md) means a synthetic DRAFT contract passed. `predictions.jsonl` contains observations, evidence, reasons and final decisions. `state_audit.jsonl` contains versions, invalidations and display history. `replay_report.json` gives checkpoints and the decision distribution. `EXAMPLES.jsonl` illustrates evaluator formatting and supplies neither engine input nor model responses.

## Real LLM evaluation path

The adapter sends a JSON Schema to the Responses API, then validates returned JSON, evidence and versions locally. It reports provider refusals, malformed output and connection errors separately. [OpenAI Structured Outputs documentation](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses).

After confirming model and cost, set `OPENAI_API_KEY` and `EDE_MODEL` in the environment. The following command uses synthetic material only. `.env.example` lists the variables and is not loaded automatically.

```powershell
python -m src.ede.evaluate --provider openai --allow-paid-api --max-calls 100
```

Results default to the Git-ignored `reports/real-*` area. Inspect the request count, model, prompt hash, usage and request duration. Cost estimates require official rates in the environment. No real API calls had been made at the time of the original handoff. A text request’s duration cannot establish the 3-second goal from speech end to screen display.
