# Smoke day kit (11/28, revision 2 of 11/29)

A one-day test kit for the Little Agora smoke test plan of November 28, 2026 (shared as a Claude doc).
Copy this folder to `evaluations/smoke_day/` in the Agora repository root.

## Free run (no API calls)

```powershell
python -m pip install playwright hypothesis ruff vulture radon bandit pip-audit
python -m evaluations.smoke_day.run_day --out reports/smoke-20261128
```

On Windows the browser defaults to Edge (`--channel msedge`). The accessibility check installs `axe-core` with npm if it is missing.
`report.md` lists every check, failures first.

Rebuild the report from existing results (for example a run made with the first kit) without running anything:

```powershell
python -m evaluations.smoke_day.run_day --out reports/smoke-after --report-only
```

Add `--timing-from <persona run folder>` to time a persona run stored somewhere other than `OUT/persona-sim`.
Statuses from `security_checks` and `consistency` come from their saved results, so rerun those two modules (both free and local) to get revision 2 statuses.

| Module | Stage | What it does |
| --- | --- | --- |
| `security_checks.py` | H | Beta gateway in-process: household isolation, forged cookies, routes, headers, malformed input, concurrent writes, deletion residue in SQLite files, notebook "remove", household creation abuse, key canaries |
| `context_checks.py` | D | Hypothesis random edit/delete sequences, 30-day expiry residue, eight-week planted-fact recall, preference change, all-or-nothing compiler validation |
| `project_checks.py` | E | Project restart persistence, concurrent notes, pause/resume, export |
| `run_existing_checks.py` | B | Every `scripts/check-*.py` with fixture providers, Edge→Chrome shim on machines without Edge |
| `persona_sim.py` | B/C | Synthetic parent+child agents use the real parent screen; stub, real or no coach |
| `judge.py` | C/J | LLM judge rubric, human export (50 cards) and Cohen's kappa |
| `consistency.py` | A/I | ruff, vulture, radon, bandit, pip-audit, JS syntax, same-limit-same-value, prompt contracts, route contract, duplicates |
| `ux_checks.py` | F | axe-core, 390 px overflow, tap targets, Korean wording tone/jargon |
| `run_day.py` | all | Runs the stages and writes `report.md`; adds card timing rows from the persona runs (below) |

Card timing rows added by `run_day.py`:

| ID | Pass when |
| --- | --- |
| B-02 | Time outside the model, final transcript to card on screen, p90 at most 300 ms (simulated provider; compare on the same machine) |
| B-02b / C-02b | At least 6 s of reading time before each ordinary card (hints and closing cards excluded) |
| B-07b / C-07b | A hint after a help request, and the closing card after a stop, appear within 3 s |
| C-02 | Real model: final transcript to card on screen, p90 at most 6 s and max at most 8 s |

## Revision 2 (11/29)

- H-04 now floods joins from one visitor and then checks that a different visitor can still join and consent. The public beta runs behind a Cloudflare tunnel, so every request reaches the gateway from 127.0.0.1; test households send their own documentation-range address in `CF-Connecting-IP`, as the tunnel does. A limit keyed on the socket address fails H-04 because one visitor can then lock everyone out.
- H-06c passes when the hidden line is gone from the notebook and the export and no parent-facing text says "Remove from notebook". It no longer embeds the old label.
- A-10 is computed from the unit test log instead of always warning.
- Hints and closing cards are timed separately (B-07b) so the 6-second reading gap cannot silently delay them.

## Paid run (stage C)

Only after agreeing the caps. Keys stay in the Windows environment; nothing writes them to disk.

```powershell
$env:AGORA_ALLOW_PAID_SIM = '1'
# 1 session first, to measure cost per session
python -m evaluations.smoke_day.persona_sim --coach real --agents real --families P1 --topics 1 --child-turns 12 --max-coach-calls 60 --max-agent-calls 40 --channel msedge --out reports/smoke-20261128/pilot-1
# then the full set
python -m evaluations.smoke_day.run_day --out reports/smoke-20261128 --stages --paid --parallel 4
```

Optional environment: `SIM_MODEL` (child/parent agents), `JUDGE_MODEL` (judge). Both default to `EDE_MODEL`.
