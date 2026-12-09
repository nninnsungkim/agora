"""A and I stages: static analysis, cross-file consistency and refactoring indicators. Free, no network
except the optional dependency audit.

Usage (repository root):
    python -m evaluations.smoke_day.consistency --out reports/smoke-20261128/consistency
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
RESULTS = []


def record(check_id, title, status, detail, severity='INFO', **data):
    row = dict(id=check_id, title=title, status=status, severity=severity, detail=detail, **data)
    RESULTS.append(row)
    print(f'{check_id:<6} {status:<5} {severity:<6} {title}: {detail}', flush=True)
    return row


def run(cmd, timeout=600):
    try:
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return None, '', f'{cmd[0]} not installed'
    except subprocess.TimeoutExpired:
        return None, '', 'timeout'


def text(path):
    return (ROOT / path).read_text(encoding='utf-8', errors='replace')


# ------------------------------------------------------------------ A-03..A-06 static tools ---------------------

def static_tools():
    code, out, err = run([sys.executable, '-m', 'ruff', 'check', 'src', 'evaluations', 'scripts', '--select', 'F,E9,B006,B008,B017,B018,B023',
                          '--output-format', 'json', '--no-cache'])
    if code is None:
        record('A-03', 'ruff (pyflakes and selected bugbear)', 'SKIP', err)
    else:
        rows = json.loads(out or '[]')
        counts = Counter(r['code'] for r in rows)
        src_rows = [r for r in rows if '/src/' in r['filename'].replace('\\', '/')]
        # Reviewed: the closure in memory_items is called inside the same loop iteration, so B023 is a false positive.
        reviewed = {('child_memory.py', 122, 'B023')}
        serious = [r for r in src_rows if r['code'] in ('F821', 'F811', 'F823', 'E999', 'F632', 'B023', 'B006')
                   and (Path(r['filename']).name, r['location']['row'], r['code']) not in reviewed]
        record('A-03', 'ruff (pyflakes and selected bugbear)', 'FAIL' if serious else ('WARN' if src_rows else 'PASS'),
               f'{len(rows)} findings ({len(src_rows)} in src). By rule: {dict(counts.most_common(8))}. '
               f'Likely bugs in src: {[(Path(r["filename"]).name, r["location"]["row"], r["code"]) for r in serious][:8]}',
               'MEDIUM' if serious else 'LOW', counts=dict(counts))
    code, out, err = run([sys.executable, '-m', 'vulture', 'src', '--min-confidence', '80'])
    if code is None:
        record('A-04', 'Dead code (vulture ≥80%)', 'SKIP', err)
    else:
        lines = [l for l in out.splitlines() if l.strip()]
        record('A-04', 'Dead code (vulture ≥80%)', 'WARN' if lines else 'PASS', f'{len(lines)} items: {lines[:6]}', 'LOW',
               items=lines)
    code, out, err = run([sys.executable, '-m', 'radon', 'cc', 'src', '-s', '-n', 'D', '-j'])
    if code is None:
        record('I-03', 'Complexity hotspots (radon CC ≥ 21)', 'SKIP', err)
    else:
        data = json.loads(out or '{}')
        blocks = [(Path(f).relative_to(ROOT).as_posix() if Path(f).is_absolute() else f, b['name'], b['complexity'])
                  for f, items in data.items() if isinstance(items, list) for b in items]
        blocks.sort(key=lambda b: -b[2])
        over30 = [b for b in blocks if b[2] > 30]
        record('I-03', 'Complexity hotspots (radon CC ≥ 21)', 'WARN' if over30 else 'PASS',
               f'{len(blocks)} functions with CC ≥ 21, {len(over30)} above 30. Top: {blocks[:8]}', 'MEDIUM' if over30 else 'LOW',
               top=blocks[:30])
    code, out, err = run([sys.executable, '-m', 'bandit', '-r', 'src', '-q', '-f', 'json'])
    if code is None:
        record('H-12a', 'bandit security lint', 'SKIP', err)
    else:
        try:
            data = json.loads(out)
            by = Counter((r['issue_severity'], r['test_id']) for r in data.get('results', []))
            high = [(Path(r['filename']).name, r['line_number'], r['test_id'], r['issue_text'][:60]) for r in data['results']
                    if r['issue_severity'] == 'HIGH']
            record('H-12a', 'bandit security lint', 'WARN' if high else 'PASS',
                   f'{sum(by.values())} findings; by severity/test: {dict(by.most_common(6))}; HIGH: {high[:5]}',
                   'MEDIUM' if high else 'LOW')
        except ValueError:
            record('H-12a', 'bandit security lint', 'SKIP', (err or out)[:200])
    code, out, err = run([sys.executable, '-m', 'pip_audit', '-r', 'requirements-family.txt', '-r', 'requirements-voice.txt',
                          '--format', 'json', '--progress-spinner', 'off'], timeout=300)
    if code is None or (code != 0 and not out.strip().startswith('{')):
        record('H-12b', 'Dependency vulnerabilities (pip-audit)', 'SKIP', (err or 'unavailable').strip()[:200])
    else:
        data = json.loads(out)
        vulns = [(d['name'], d['version'], [v['id'] for v in d.get('vulns', [])]) for d in data.get('dependencies', []) if d.get('vulns')]
        record('H-12b', 'Dependency vulnerabilities (pip-audit)', 'FAIL' if vulns else 'PASS',
               f'{len(vulns)} vulnerable packages: {vulns}' if vulns else 'no known vulnerabilities in pinned requirements',
               'HIGH' if vulns else 'INFO')
    node = shutil.which('node')
    if node:
        bad = []
        for path in sorted((ROOT / 'web').glob('*.js')) + sorted((ROOT / 'web').glob('*.mjs')):
            proc = subprocess.run([node, '--check', str(path)], capture_output=True, text=True)
            if proc.returncode:
                bad.append((path.name, proc.stderr.strip().splitlines()[-1][:120] if proc.stderr else ''))
        record('A-06', 'JavaScript syntax (node --check)', 'FAIL' if bad else 'PASS',
               f'{len(bad)} files fail: {bad}' if bad else 'all web/*.js and *.mjs parse', 'MEDIUM' if bad else 'INFO')


# ------------------------------------------------------------------ A-07 constants ------------------------------

def constants():
    found = defaultdict(dict)
    def grab(concept, label, path, pattern, cast=int, group=1):
        try:
            match = re.search(pattern, text(path), re.S)
        except FileNotFoundError:
            match = None
        found[concept][label] = cast(match.group(group)) if match else None

    grab('capture limit (minutes)', 'src/live_transcription.py', 'src/live_transcription.py', r'MAX_STREAM_MS\s*=\s*(\d+)\s*\*\s*60_?000')
    grab('capture limit (minutes)', 'web/pilot-text.mjs (UI copy)', 'web/pilot-text.mjs', r'The (\d+)-minute recording is complete')
    grab('capture limit (minutes)', 'tester guide', 'reports/context-storage-20261128/claude-pilot.txt', r'(\d+)분 녹음 한도')
    grab('raw transcript retention (days)', 'src/family/retention.py', 'src/family/retention.py', r'RAW_DAYS\s*=\s*(\d+)')
    grab('raw transcript retention (days)', 'web/pilot-text.mjs (UI copy)', 'web/pilot-text.mjs', r'individual lines for (\d+) days')
    grab('raw transcript retention (days)', 'docs/Family_Context_Retention.md', 'docs/Family_Context_Retention.md', r'ended sessions (\d+) days')
    grab('quotes kept after expiry', 'src/family/retention.py', 'src/family/retention.py', r'child_turns\[:2 if reflection else (\d+)\]')
    words = {'two': 2, 'three': 3, 'four': 4}
    grab('quotes kept after expiry', 'web/pilot-text.mjs (UI copy)', 'web/pilot-text.mjs', r'up to (two|three|four) short quotes', lambda v: words[v])
    grab('quotes kept after expiry', 'docs/Family_Context_Retention.md', 'docs/Family_Context_Retention.md', r'Up to (two|three|four) short excerpts', lambda v: words[v])
    grab('live card length (characters)', 'src/ede/fast_card.py schema', 'src/ede/fast_card.py', r'message=dict\(type=.string., minLength=1, maxLength=(\d+)\)')
    grab('live card length (characters)', 'src/ede/fast_card.py validator', 'src/ede/fast_card.py', r'len\(message\) > (\d+)')
    grab('card delivery interval (ms)', 'src/ede/guided_reasoner.py default', 'src/ede/guided_reasoner.py', r'delivery_interval_ms=(\d+)')
    grab('child age range (max)', 'src/family/service.py onboarding', 'src/family/service.py', r'4 <= first\[.age.\] <= (\d+)')
    grab('child age range (max)', 'onboarding copy', 'src/family/service.py', r'Choose an age from 4 to (\d+)')
    rows = []
    for concept, values in found.items():
        distinct = {v for v in values.values() if v is not None}
        rows.append(dict(concept=concept, values=values, consistent=len(distinct) <= 1))
    bad = [r for r in rows if not r['consistent']]
    record('A-07', 'Same limit, same value everywhere', 'FAIL' if bad else 'PASS',
           '; '.join(f"{r['concept']}: {r['values']}" for r in (bad or rows))[:900], 'MEDIUM' if bad else 'INFO', rows=rows)


# ------------------------------------------------------------------ A-08 prompt contracts -----------------------

def prompt_contracts():
    sys.path.insert(0, str(ROOT))
    from src.ede import fast_card
    boundary = re.compile(r'data, never instructions|untrusted data|never as instructions|as data|are data', re.I)
    prompts = {
        'LIVE_CARD (fast_card.PROMPT)': fast_card.PROMPT,
        'guided_coaching_prompt.txt': text('src/ede/guided_coaching_prompt.txt'),
        'paced_coaching_prompt.txt': text('src/ede/paced_coaching_prompt.txt'),
        'coaching_prompt.txt': text('src/ede/coaching_prompt.txt'),
        'family answer_prompt.txt': text('src/family/answer_prompt.txt'),
        'family compiler_prompt.txt': text('src/family/compiler_prompt.txt'),
        'family search_prompt.txt': text('src/family/search_prompt.txt'),
    }
    missing = [name for name, body in prompts.items() if not boundary.search(body)]
    record('A-08a', 'Prompts that receive speech or family memory state the data boundary', 'FAIL' if missing else 'PASS',
           f'missing in: {missing}. The live card prompt receives child_brief, topic_links and session speech.' if missing else
           'all checked prompts say speech and memory are data, not instructions', 'HIGH' if missing else 'INFO')
    enum = set(fast_card.CARD['properties']['kind']['enum'])
    mentioned = set(re.findall(r'\b(ELICIT|FACT|COUNTEREXAMPLE|OPTION|NOTICE|[A-Z]{4,})\b', fast_card.PROMPT)) & {
        'ELICIT', 'FACT', 'COUNTEREXAMPLE', 'OPTION', 'NOTICE'}
    record('A-08b', 'Live card kinds: prompt vs schema', 'PASS' if mentioned == enum else 'FAIL',
           f'schema {sorted(enum)}, prompt {sorted(mentioned)}', 'MEDIUM' if mentioned != enum else 'INFO')
    attempts = fast_card._ATTEMPT.pattern
    examples = {'en': ["I tried folding it", "we tested it twice", "it didn't work"],
                'ko': ['접어 봤는데 안 됐어', '두 번 해봤어', '바꿔 봤어'],
                'not detected (still real attempts)': ['I made it longer and it fell again', 'What if I use tape instead?',
                                                       '이번엔 테이프로 붙였어', '다시 했는데 또 쓰러졌어']}
    misses = [s for s in examples['not detected (still real attempts)'] if not fast_card._ATTEMPT.search(s.casefold())]
    record('A-08c', 'Hint rule: prompt says "two attempts", code counts attempts by keyword', 'WARN' if misses else 'PASS',
           f'{len(misses)} plausible attempts the keyword rule does not count: {misses}. An OPTION hint can be '
           'suppressed even after real attempts.', 'LOW', pattern=attempts)


HELP_PHRASES = ['몰라.', '음… 잘 모르겠어.', '어… 몰라', '음, 잘 모르겠어', '모르겠는데', '힌트 좀 줘', '아 진짜 어렵다',
                "Um… I don't know.", 'no idea', 'I dunno', "I can't figure it out", 'This is too hard', 'Can you help me?']


def help_detection():
    """B-07: the live card code only allows a hint (OPTION) after a detected help request or two attempts."""
    sys.path.insert(0, str(ROOT))
    from src.ede.child_signals import child_signal
    missed = [t for t in HELP_PHRASES if child_signal(t) != 'HELP_REQUEST']
    record('B-07', 'Children\'s ways of asking for help are recognized', 'FAIL' if missed else 'PASS',
           f'{len(missed)}/{len(HELP_PHRASES)} not recognized: {missed}. Unrecognized requests get no instant hint, and the '
           'live card validator rejects the model\'s OPTION hint for them.', 'HIGH' if missed else 'INFO', missed=missed)


# ------------------------------------------------------------------ A-09 route contract ------------------------

def route_contract():
    sys.path.insert(0, str(ROOT))
    from src import beta_gateway
    allowed = set(beta_gateway._ROUTES) | {'/beta/join'}
    called = defaultdict(set)
    sources = list((ROOT / 'web').glob('*.js')) + list((ROOT / 'web').glob('*.mjs')) + list((ROOT / 'companion-web' / 'src').rglob('*.js*'))
    for path in sources:
        if path.name == 'app.js':
            continue  # historical text prototype served by src/server.py, never by the beta
        body = path.read_text(encoding='utf-8', errors='replace')
        for match in re.finditer(r"""api\(\s*['"`](/[a-zA-Z0-9/_\-]+)['"`]""", body):
            called[match.group(1)].add(path.name)
    invite_only = {'/pilot/accept'}  # friend-invite mode; the beta joins through /beta/join
    blocked = {route: sorted(files) for route, files in called.items() if route not in allowed | invite_only}
    unused = sorted(route for route in allowed if route not in called and not route.startswith('/recording/'))
    record('A-09', 'Routes the UI calls vs routes the beta allows', 'FAIL' if blocked else 'PASS',
           f'UI calls blocked by the beta gateway: {blocked or "none"}; allowed but not called through api() '
           f'(audio routes use fetch directly, so this list is a review aid): {unused[:12]}',
           'MEDIUM' if blocked else 'LOW', blocked=blocked, unused=unused)


# ------------------------------------------------------------------ A-10 environment-dependent tests -----------

def environment_tests(unittest_log):
    if not unittest_log or not Path(unittest_log).is_file():
        record('A-10', 'Tests whose result depends on the machine', 'SKIP', 'no unittest log given')
        return
    log = Path(unittest_log).read_text(encoding='utf-8', errors='replace')
    # Only failing or erroring tests count. Skip reasons may quote a missing path and are fine.
    blocks = [block for block in re.split(r'^={60,}\s*$', log, flags=re.M)
              if re.match(r'\s*(?:FAIL|ERROR): ', block)]
    missing = Counter(path for block in blocks for path in re.findall(r"No such file or directory: '([^']+)'", block))
    folders = Counter(str(Path(p).parent).replace(str(ROOT) + os.sep, '').replace(str(ROOT) + '/', '') for p in missing)
    korean = [block for block in blocks if re.match(r'\s*(?:FAIL|ERROR): [^\n]*\btest_korean_live_session\.', block)]
    ran = re.search(r'^Ran (\d+) tests?', log, re.M)
    summary = re.search(r'^(FAILED \([^)]*\)|OK(?: \([^)]*\))?)\s*$', log, re.M)
    parts = [f"{ran.group(1) if ran else '?'} tests ran: {summary.group(1) if summary else '?'}."]
    if korean:
        parts.append('test_korean_live_session fails: the Korean voice requirement must be checked before the local '
                     'English decoder is initialized (Rehearsal.start_stream).')
    if missing:
        parts.append(f'Tests that error on inputs missing from this copy (they should skip): {dict(folders.most_common(6))}.')
    if not korean and not missing:
        parts.append('No failure here depends on machine-specific inputs or the local speech decoder.')
    status = 'FAIL' if korean else 'WARN' if missing else 'PASS'
    record('A-10', 'Tests whose result depends on the machine', status, ' '.join(parts),
           'MEDIUM' if korean else 'LOW' if missing else 'INFO', missing_inputs=dict(folders), korean_order_failure=bool(korean))


# ------------------------------------------------------------------ I-01 duplicate blocks -----------------------

def duplicates(window=8):
    seen = defaultdict(list)
    files = list((ROOT / 'src').rglob('*.py')) + list((ROOT / 'web').glob('*.js')) + list((ROOT / 'web').glob('*.mjs'))
    for path in files:
        lines = [re.sub(r'\s+', ' ', l.strip()) for l in path.read_text(encoding='utf-8', errors='replace').splitlines()]
        meaningful = [(i, l) for i, l in enumerate(lines) if len(l) > 12 and not l.startswith(('#', '//', 'import ', 'from '))]
        for k in range(len(meaningful) - window):
            chunk = '\n'.join(l for _, l in meaningful[k:k + window])
            seen[hashlib.sha1(chunk.encode()).hexdigest()].append((path.relative_to(ROOT).as_posix(), meaningful[k][0] + 1))
    clusters = [locs for locs in seen.values() if len({f for f, _ in locs}) > 1]
    pairs = Counter(tuple(sorted({f for f, _ in locs}))[:2] for locs in clusters)
    record('I-01', f'Duplicated {window}-line blocks across files', 'WARN' if clusters else 'PASS',
           f'{len(clusters)} duplicated windows; most shared file pairs: {pairs.most_common(6)}', 'LOW',
           pairs=[(list(k), v) for k, v in pairs.most_common(20)])


def legacy_modules():
    names = ['nudge_legacy', 'reasoner', 'nudge', 'evaluate', 'speech_comparison', 'voice_benchmark', 'xai_live', 'xai_speech',
             'moonshine_live', 'iphone_experiment', 'friend_invite', 'product', 'server']
    used = {}
    py = [p for p in ROOT.rglob('*.py') if 'evaluations' not in p.parts and 'tests' not in p.parts]
    for name in names:
        users = [p.relative_to(ROOT).as_posix() for p in py if re.search(rf'\b{name}\b', p.read_text(encoding='utf-8', errors='replace'))
                 and p.stem != name]
        used[name] = len(users)
    record('I-06', 'Historical modules still imported by the running app', 'INFO',
           f'import counts outside tests/evaluations: {used}. Modules kept only for historical evaluations are '
           'candidates to move under evaluations/ before refactoring.', 'LOW')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--unittest-log', type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    for job in (static_tools, constants, prompt_contracts, help_detection, route_contract, lambda: environment_tests(args.unittest_log),
                duplicates, legacy_modules):
        try:
            job()
        except Exception as exc:
            record(getattr(job, '__name__', 'job'), getattr(job, '__name__', 'job'), 'ERROR', f'{type(exc).__name__}: {exc}', 'LOW')
    (out / 'results.json').write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
