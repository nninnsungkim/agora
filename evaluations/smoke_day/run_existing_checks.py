"""B-03: run every scripts/check-*.py UI/flow check with fixture providers and record the outcome.

Usage (repository root):
    python -m evaluations.smoke_day.run_existing_checks --out reports/smoke-20261128/existing-checks

No provider credentials are used: OPENAI_API_KEY/EDE_MODEL/SONIOX_API_KEY are set to the
placeholder 'fixture', as CLAUDE-HANDOFF.md describes. Scripts that need a real provider fail
with a provider error and are reported as ENVIRONMENT, not as a product failure.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
SHIM = Path(__file__).resolve().parent / 'shim'

# Text in a failing log that points at the machine, not the product.
ENVIRONMENT_MARKERS = (
    'OPENAI_API_KEY', 'EDE_MODEL', 'SONIOX_API_KEY', 'XAI_API_KEY', 'No such file or directory',
    'FileNotFoundError', 'Executable doesn\'t exist', 'msedge', 'winreg', 'ModuleNotFoundError',
    'CALL_BUDGET', 'PAID_API', 'allow_paid_api', 'getaddrinfo', 'Name or service not known',
    'Connection refused', 'urlopen error', 'moonshine', 'Moonshine', 'requires Windows',
)


def make_certificate(folder):
    cert, key = folder / 'cert.pem', folder / 'key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key),
                    '-out', str(cert), '-days', '1', '-subj', '/CN=127.0.0.1',
                    '-addext', 'subjectAltName=IP:127.0.0.1'], check=True, capture_output=True)
    return cert, key


def classify(code, log):
    if code == 0:
        return 'PASS'
    if code == 'TIMEOUT':
        return 'TIMEOUT'
    tail = log[-6000:]
    if any(marker in tail for marker in ENVIRONMENT_MARKERS):
        return 'ENVIRONMENT'
    return 'FAIL'


# Arguments each script needs. {out} becomes a per-run folder. Several entries = several runs.
ARGUMENTS = {
    'check-background-coaching': [['chrome', 'en'], ['chrome', 'ko']],
    'check-child-led-project-ui': [['--out', '{out}']],
    'check-family-onboarding-ui': [['--out', '{out}']],
    'check-featured-conundrums-ui': [['--out', '{out}']],
    'check-first-session-recovery-ui': [['--out', '{out}']],
    'check-friend-pilot-ui': [['--out', '{out}', '--language', 'en'], ['--out', '{out}', '--language', 'ko']],
    'check-inquiry-routes-ui': [['--out', '{out}']],
    'check-pilot-layout': [['--output', '{out}']],
    'check-project-challenges-ui': [['--out', '{out}']],
    'check-project-continuity-ui': [['--out', '{out}']],
    'check-project-workspace-ui': [['--language', 'en', '--out', '{out}'], ['--language', 'ko', '--out', '{out}']],
    'check-session-end-label': [['--output', '{out}']],
    'check-photo-personalization': [['--out', '{out}']],
    'check-session-planning-ui': [['--out', '{out}']],
}
# Scripts that only run with paid provider calls or with inputs excluded from the source package.
SKIPPED = {
    'check-coaching-startup': 'PAID: needs --allow-paid-api',
    'check-session-openings': 'PAID: needs --allow-paid-api',
    'check-live-coaching': 'PAID: needs --allow-paid-api',
    'check-live-knowledge': 'PAID: needs --allow-paid-api',
    'check-materials-real': 'PAID: real photos and model calls',
    'check-coaching-review': 'INPUT: needs a saved review artifact path (excluded from the package)',
    'check-friend-pilot': 'INPUT: needs the built Windows friend-pilot ZIP',
}


def run_one(script, out, extra_args, timeout, label=None):
    env = dict(os.environ, OPENAI_API_KEY='fixture', EDE_MODEL='fixture', SONIOX_API_KEY='fixture',
               PYTHONPATH=os.pathsep.join([str(SHIM), str(ROOT)]), PYTHONDONTWRITEBYTECODE='1',
               PYTHONIOENCODING='utf-8')
    started = time.monotonic()
    label = label or script.stem
    log_path = out / (label + '.log')
    try:
        proc = subprocess.run([sys.executable, str(script), *extra_args], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=timeout, encoding='utf-8',
                              errors='replace')
        code, log = proc.returncode, proc.stdout + '\n' + proc.stderr
    except subprocess.TimeoutExpired as exc:
        code = 'TIMEOUT'
        log = (exc.stdout or '') if isinstance(exc.stdout, str) else ''
    log_path.write_text(log, encoding='utf-8')
    status = classify(code, log)
    last = [line for line in log.strip().splitlines() if line.strip()][-3:]
    return dict(script=label, status=status, exit=code, seconds=round(time.monotonic() - started, 1),
                last_lines=last, log=log_path.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--only', nargs='*', help='Script names (without .py) to run')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--timeout', type=int, default=420)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    scripts = sorted((ROOT / 'scripts').glob('check-*.py'))
    if args.only:
        wanted = set(args.only)
        scripts = [s for s in scripts if s.stem in wanted]
    temp = Path(tempfile.mkdtemp(prefix='agora-checks-'))
    try:
        cert, key = make_certificate(temp)
        variants = dict(ARGUMENTS, **{'check-beta-web-ui': [['--local-tls', str(cert), str(key)]]})
        results = [dict(script=s.stem, status='SKIPPED', exit=None, seconds=0, last_lines=[SKIPPED[s.stem]], log=None)
                   for s in scripts if s.stem in SKIPPED]
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            jobs = []
            for s in scripts:
                if s.stem in SKIPPED:
                    continue
                for n, arguments in enumerate(variants.get(s.stem, [[]])):
                    values = [a for a in arguments if not a.startswith(('{', '--', '/'))]
                    label = s.stem + (f'[{"-".join(values)}]' if len(variants.get(s.stem, [])) > 1 else '')
                    run_dir = out / 'artifacts' / (s.stem + f'-{n}')
                    run_dir.parent.mkdir(parents=True, exist_ok=True)  # scripts create their own folder
                    filled = [a.replace('{out}', str(run_dir)) for a in arguments]
                    jobs.append(pool.submit(run_one, s, out, filled, args.timeout, label.replace('/', '_')))
            for job in jobs:
                row = job.result()
                results.append(row)
                print(f"{row['status']:<12} {row['seconds']:>6}s  {row['script']}", flush=True)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    summary = {k: sum(r['status'] == k for r in results) for k in ('PASS', 'FAIL', 'ENVIRONMENT', 'TIMEOUT', 'SKIPPED')}
    (out / 'results.json').write_text(json.dumps(dict(summary=summary, results=results), ensure_ascii=False,
                                                 indent=2), encoding='utf-8')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
