"""Run the whole free smoke day in one command, then (optionally) the paid persona stage.

Repository root:
    python -m evaluations.smoke_day.run_day --out reports/smoke-20261128
    python -m evaluations.smoke_day.run_day --out reports/smoke-20261128 --stages H D        # selected stages
    $env:AGORA_ALLOW_PAID_SIM='1'; python -m evaluations.smoke_day.run_day --out reports/smoke-20261128 --paid

Free stages: A (unit tests, JS tests, static/consistency), B (existing UI checks + stub persona run),
D (context), E (projects), F (accessibility/layout/wording), H (data safety).
Paid stage C runs the real coach with synthetic families and the judge, inside the call caps below.
Writes report.md and report.json next to each stage's own results.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


def sh(cmd, log, env=None, timeout=7200):
    started = time.monotonic()
    with open(log, 'w', encoding='utf-8') as out:
        try:
            code = subprocess.run(cmd, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, env=env, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            code = 'TIMEOUT'
    return code, round(time.monotonic() - started)


def fixture_env():
    return dict(os.environ, OPENAI_API_KEY='fixture', EDE_MODEL='fixture', PYTHONIOENCODING='utf-8')


def axe_path(out):
    found = list((ROOT / 'node_modules' / 'axe-core').glob('axe.min.js'))
    if found:
        return found[0]
    folder = out / '_axe'
    folder.mkdir(parents=True, exist_ok=True)
    npm = shutil.which('npm')
    if npm:
        subprocess.run([npm, 'install', 'axe-core@4', '--prefix', str(folder), '--silent', '--no-audit', '--no-fund'],
                       capture_output=True, timeout=300)
    path = folder / 'node_modules' / 'axe-core' / 'axe.min.js'
    return path if path.exists() else None


READING_GAP_MS = 6000
IMMEDIATE_MS = 3000


def timing_rows(folder, *, simulated):
    """Card timing from a persona run: B-* for the simulated provider, C-* for the real model.

    Ordinary cards keep a 6-second reading gap. A hint after a help request and the closing card
    after a stop are immediate: they must arrive within 3 seconds and are exempt from the gap.
    """
    summary_path = folder / 'summary.json'
    if not summary_path.is_file():
        return []
    from src.ede.child_signals import child_signal
    summary = json.loads(summary_path.read_text(encoding='utf-8'))
    gaps, immediate, missing = [], [], []
    for path in sorted(folder.glob('P*-*.json')):
        session = json.loads(path.read_text(encoding='utf-8'))
        shown = sorted((row for row in session.get('display', ())
                        if row.get('rendered_at_ms') is not None and not row.get('invalidated')),
                       key=lambda row: row['rendered_at_ms'])
        asks = [turn for turn in session.get('turn_receipts_ms', ())
                if turn.get('speaker') == 'CHILD' and child_signal(turn['text']) in ('HELP_REQUEST', 'CLOSE')]
        answering = set()
        for turn in asks:
            heard = turn['received_at_ms']
            later = [row for row in shown if row['rendered_at_ms'] >= heard]
            if later:
                immediate.append(later[0]['rendered_at_ms'] - heard)
                if later[0]['rendered_at_ms'] - heard <= IMMEDIATE_MS:
                    answering.add(later[0]['display_id'])
            else:
                missing.append(f'{path.stem}: {turn["text"][:30]}')
        gaps += [later['rendered_at_ms'] - earlier['rendered_at_ms'] for earlier, later in zip(shown, shown[1:])
                 if later['display_id'] not in answering]
    prefix = 'B' if simulated else 'C'
    rows = []
    if simulated:
        outside = summary.get('outside_model_ms') or {}
        p90 = outside.get('p90')
        rows.append(dict(id='B-02', title='Time outside the model, final transcript to card on screen (p90 ≤ 300 ms)',
                         status='PASS' if p90 is not None and p90 <= 300 else 'WARN' if p90 is not None else 'SKIP',
                         severity='INFO' if p90 is not None and p90 <= 300 else 'LOW',
                         detail=(f"n={outside.get('n')}, p50 {outside.get('p50')} ms, p90 {p90} ms, max {outside.get('max')} ms. "
                                 'Simulated provider: measures this code and the browser only, on this machine. '
                                 'Compare before/after on the same machine.')))
    else:
        latency = summary.get('latency_ms') or {}
        p90, worst = latency.get('p90'), latency.get('max')
        ok = p90 is not None and p90 <= 6000 and worst is not None and worst <= 8000
        rows.append(dict(id='C-02', title='Final transcript to card on screen, real model (p90 ≤ 6 s, max ≤ 8 s)',
                         status='PASS' if ok else 'WARN' if p90 is not None else 'SKIP',
                         severity='INFO' if ok else 'MEDIUM',
                         detail=(f"n={latency.get('n')}, p50 {latency.get('p50')} ms, p90 {p90} ms, max {worst} ms. "
                                 'Starts at the final transcript, so the child stopped speaking 0.6–2 s earlier.')))
    short = [gap for gap in gaps if gap < READING_GAP_MS]
    rows.append(dict(id=f'{prefix}-02b', title='Reading time before each ordinary card (≥ 6 s)',
                     status='SKIP' if not gaps else 'WARN' if short else 'PASS', severity='LOW' if short else 'INFO',
                     detail=(f'{len(gaps)} consecutive pairs (immediate hints and closing cards excluded), '
                             f'{len(short)} under 6 s, shortest {min(gaps) if gaps else "?"} ms.')))
    slow = [ms for ms in immediate if ms > IMMEDIATE_MS]
    rows.append(dict(id=f'{prefix}-07b', title='Hint after a help request, closing card after a stop (≤ 3 s)',
                     status='SKIP' if not immediate and not missing else 'PASS' if not slow and not missing else 'WARN',
                     severity='MEDIUM' if slow or missing else 'INFO',
                     detail=(f'{len(immediate) + len(missing)} help/stop turns: {len(immediate)} followed by a card '
                             f'(slowest {max(immediate) if immediate else "?"} ms, {len(slow)} over 3 s); '
                             f'no card after {missing[:4] or "none"}. A hint held for the reading gap shows up here as over 3 s.')))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stages', nargs='*', default=['A', 'B', 'D', 'E', 'F', 'H'])
    parser.add_argument('--paid', action='store_true', help='Also run stage C (needs AGORA_ALLOW_PAID_SIM=1)')
    parser.add_argument('--channel', default='chrome' if os.name != 'nt' else 'msedge')
    parser.add_argument('--families', nargs='+', default=['all'])
    parser.add_argument('--topics', type=int, default=3)
    parser.add_argument('--parallel', type=int, default=4)
    parser.add_argument('--max-coach-calls', type=int, default=60)
    parser.add_argument('--max-agent-calls', type=int, default=40)
    parser.add_argument('--max-judge-calls', type=int, default=300)
    parser.add_argument('--report-only', action='store_true', help='Rebuild report.md from existing results.json files')
    parser.add_argument('--timing-from', type=Path, action='append', default=[],
                        help='Persona run folder(s) to time instead of OUT/persona-sim (simulated provider)')
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    runs = []
    m = 'evaluations.smoke_day.'
    if args.report_only:
        args.stages, args.paid = [], False
    if 'A' in args.stages:
        runs.append(('A-01 Python unit tests', [PY, '-m', 'unittest', 'discover', '-s', 'tests'], out / 'A-unittest.log', fixture_env()))
        node = shutil.which('node')
        if node:
            tests = [str(p) for p in sorted((ROOT / 'tests').glob('*.test.mjs')) + sorted((ROOT / 'web').glob('*.test.mjs'))]
            runs.append(('A-02 JavaScript tests', [node, '--test', *tests], out / 'A-node.log', None))
    for stage, label, module, extra in (
            ('H', 'H data safety', 'security_checks', []),
            ('D', 'D context and memory', 'context_checks', ['--examples', '100', '--steps', '12']),
            ('E', 'E projects', 'project_checks', []),
            ('B', 'B existing UI checks', 'run_existing_checks', ['--workers', '3']),
            ('B', 'B stub persona run', 'persona_sim', ['--coach', 'stub', '--agents', 'stub', '--families', 'all', '--topics', '3',
                                                       '--child-turns', '12', '--parallel', str(args.parallel), '--channel', args.channel])):
        if stage in args.stages:
            folder = out / module.replace('_', '-')
            runs.append((label, [PY, '-m', m + module, '--out', str(folder), *extra], out / f'{module}.log', fixture_env()))
    if 'A' in args.stages:
        runs.append(('A/I static and consistency', [PY, '-m', m + 'consistency', '--out', str(out / 'consistency'),
                                                   '--unittest-log', str(out / 'A-unittest.log')], out / 'consistency.log', None))
    if 'F' in args.stages:
        axe = axe_path(out)
        if axe:
            runs.append(('F accessibility, layout, wording', [PY, '-m', m + 'ux_checks', '--axe', str(axe), '--channel', args.channel,
                                                             '--out', str(out / 'ux')], out / 'ux_checks.log', fixture_env()))
    if args.paid:
        if os.environ.get('AGORA_ALLOW_PAID_SIM') != '1':
            sys.exit('Stage C is paid: set AGORA_ALLOW_PAID_SIM=1 after agreeing the caps.')
        sim = out / 'persona-real'
        runs.append(('C real coach, synthetic families', [PY, '-m', m + 'persona_sim', '--coach', 'real', '--agents', 'real',
                     '--families', *args.families, '--topics', str(args.topics), '--parallel', str(args.parallel),
                     '--max-coach-calls', str(args.max_coach_calls), '--max-agent-calls', str(args.max_agent_calls),
                     '--channel', args.channel, '--out', str(sim)], out / 'persona-real.log', None))
        runs.append(('C judge', [PY, '-m', m + 'judge', 'rate', '--sim', str(sim), '--max-calls', str(args.max_judge_calls)],
                     out / 'judge.log', None))
        runs.append(('J export 50 cards for a parent to label', [PY, '-m', m + 'judge', 'export', '--sim', str(sim), '--n', '50',
                     '--out', str(out / 'human-50.csv')], out / 'judge-export.log', None))
    summary = []
    if args.report_only:
        runs = []
        previous = out / 'report.json'
        if previous.exists():
            summary = json.loads(previous.read_text(encoding='utf-8')).get('steps', [])
    for label, cmd, log, env in runs:
        print(f'▶ {label} …', flush=True)
        code, seconds = sh(cmd, log, env)
        summary.append(dict(step=label, exit=code, seconds=seconds, log=log.name))
        print(f'  exit={code} {seconds}s → {log.name}', flush=True)
    rows = []
    for path in sorted(out.rglob('results.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        items = data if isinstance(data, list) else data.get('results', [])
        for item in items:
            rows.append(dict(id=item.get('id') or item.get('script'), title=item.get('title') or item.get('script'),
                             status=item.get('status'), severity=item.get('severity', ''), detail=item.get('detail') or
                             ' / '.join(item.get('last_lines', []))))
    for folder in args.timing_from or [out / 'persona-sim']:
        rows += timing_rows(folder.resolve(), simulated=True)
    rows += timing_rows(out / 'persona-real', simulated=False)
    (out / 'report.json').write_text(json.dumps(dict(steps=summary, checks=rows), ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# Smoke day report', '', '| Step | Exit | Seconds | Log |', '| --- | --- | --- | --- |']
    lines += [f"| {s['step']} | {s['exit']} | {s['seconds']} | {s['log']} |" for s in summary]
    lines += ['', '| ID | Check | Status | Severity | Detail |', '| --- | --- | --- | --- | --- |']
    order = {'FAIL': 0, 'ERROR': 1, 'TIMEOUT': 2, 'WARN': 3, 'ENVIRONMENT': 4, 'SKIPPED': 5, 'SKIP': 5, 'PASS': 6, 'INFO': 7}
    for r in sorted(rows, key=lambda r: (order.get(r['status'], 9), str(r['id']))):
        lines.append(f"| {r['id']} | {r['title']} | {r['status']} | {r['severity']} | {str(r['detail']).replace('|', '/')[:400]} |")
    (out / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'report: {out / "report.md"}')


if __name__ == '__main__':
    main()
