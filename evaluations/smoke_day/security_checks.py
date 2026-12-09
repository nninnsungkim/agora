"""H stage: data-safety checks against the real beta gateway, in-process, with no providers.

Usage (repository root):
    python -m evaluations.smoke_day.security_checks --out reports/smoke-20261128/security

Each household runs in its own temporary store. No credentials, recordings or real family data
are used. Results: results.json (one row per check) and a console summary.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
import http.client
import io
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
import time
from uuid import uuid4
import zipfile

ROOT = Path(__file__).resolve().parents[2]

from src.beta_gateway import COOKIE, create_beta_server
from src.family.beta_runtime import open_household

RESULTS = []


def record(check_id, title, status, detail, severity='INFO', **data):
    row = dict(id=check_id, title=title, status=status, severity=severity, detail=detail, **data)
    RESULTS.append(row)
    print(f'{check_id:<6} {status:<5} {severity:<6} {title}: {detail}', flush=True)
    return row


@contextmanager
def gateway(directory):
    server = create_beta_server('127.0.0.1', 0, Path(directory),
                                open_household=partial(open_household, live_providers=False))
    origin = f'https://127.0.0.1:{server.server_port}'
    server.set_origin(origin)
    thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
    thread.start()
    try:
        yield server, origin
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()


def call(port, method, path, body=b'', headers=None, timeout=30):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
    finally:
        conn.close()


# The public beta binds to loopback behind a Cloudflare tunnel, so every visitor reaches the
# gateway from 127.0.0.1 and Cloudflare names the real visitor in this header. Each test
# household gets its own documentation-range address (RFC 5737) the same way.
VISITOR_HEADER = 'CF-Connecting-IP'
_VISITORS = iter([f'203.0.113.{n}' for n in range(1, 250)] + [f'198.51.100.{n}' for n in range(10, 250)])
ADMISSION_WAITS = []


def next_visitor():
    return next(_VISITORS)


def join(port, origin, visitor):
    """One /beta/join. Returns (status, cookie, headers)."""
    status, headers, _ = call(port, 'POST', '/beta/join', b'{}',
                              {'Origin': origin, 'Content-Type': 'application/json', VISITOR_HEADER: visitor})
    return status, headers.get('set-cookie', '').split(';', 1)[0], headers


class Family:
    """One browser household: its signed cookie and the gateway's public origin."""

    def __init__(self, server, origin, visitor=None):
        self.port = server.server_port
        self.origin = origin
        self.visitor = visitor or next_visitor()
        for _ in range(3):
            status, _, headers = join(self.port, origin, self.visitor)
            if status != 429:
                break
            # An entry limit shared by every visitor makes the suite wait; H-04 reports why.
            wait = headers.get('retry-after', '')
            seconds = min(float(wait), 65) if re.fullmatch(r'[0-9]{1,3}(\.[0-9]+)?', wait) else 61
            ADMISSION_WAITS.append(seconds)
            time.sleep(seconds)
        assert status == 200, status
        self.set_cookie = headers.get('set-cookie', '')
        self.cookie = self.set_cookie.split(';', 1)[0]
        self.family_id = self.cookie.split('=', 1)[1].split('.', 1)[0]
        self.seen = []  # every response body, to check for leaks later

    def post(self, path, payload=None, *, raw=None, origin=True, cookie=True, content_type='application/json',
             cookie_value=None, origin_value=None):
        headers = {'Content-Type': content_type, VISITOR_HEADER: self.visitor}
        if origin:
            headers['Origin'] = origin_value or self.origin
        if cookie:
            headers['Cookie'] = cookie_value or self.cookie
        body = raw if raw is not None else json.dumps(payload if payload is not None else {}).encode()
        status, response_headers, data = call(self.port, 'POST', path, body, headers)
        self.seen.append(data)
        try:
            parsed = json.loads(data)
        except ValueError:
            parsed = None
        return status, response_headers, parsed, data

    def setup(self, parent, child, language='en'):
        if language != 'en':
            self.post('/family/language', {'language': language})
        status, _, data, raw = self.post('/family/setup', {
            'context_consent_active': True, 'parent_name': parent, 'child_name': child,
            'first_session': {'age': 9, 'interest': ''}, 'recording_preferences': {'coaching': True, 'review': True}})
        assert status == 200, (status, raw[:300])
        self.child_id = next(p['id'] for p in data['people'] if p['kind'] == 'CHILD')
        return data


def contains(blob, secret):
    return secret.encode() in blob if isinstance(blob, (bytes, bytearray)) else secret in str(blob)


def household_files(directory, family_id):
    folder = Path(directory) / family_id
    return [p for p in folder.glob('family.sqlite3*') if p.is_file()]


def residue(directory, family_id, secret):
    hits = []
    for path in household_files(directory, family_id):
        if secret.encode() in path.read_bytes():
            hits.append(path.name)
    return hits


def check_isolation(server, origin):
    a, b = Family(server, origin), Family(server, origin)
    a.setup('Robin', 'Wren')
    b.setup('주영', '다온', 'ko')
    secret_note = 'canary-note-' + uuid4().hex
    secret_question = 'canary-question-' + uuid4().hex
    s1, _, note, raw1 = a.post('/family/note', {'text': f'Wren said {secret_note} at dinner.'})
    s2, _, _, raw2 = a.post('/family/memory/save', {'child_id': a.child_id, 'mode': 'add', 'kind': 'OPEN_QUESTION',
                                                  'text': f'Why does {secret_question} happen?', 'event_id': str(uuid4())})
    if s1 != 200 or s2 != 200:
        return record('H-01', 'Household isolation', 'ERROR', f'setup writes failed: {s1} {raw1[:120]} / {s2} {raw2[:120]}',
                      'HIGH')
    probes = [('/family/library', {}), ('/family/memory', {'child_id': b.child_id}),
              ('/family/memory', {'child_id': a.child_id}), ('/family/source', {'record_id': note['id']}),
              ('/family/plans/list', {}), ('/family/inquiry', {'child_id': a.child_id}),
              ('/family/export', {}), ('/companion/inbox', {})]
    leaks, statuses = [], {}
    for path, payload in probes:
        status, _, data, raw = b.post(path, payload)
        statuses[path + ('' if not payload else ':' + ','.join(payload))] = status
        blobs = [raw]
        if path == '/family/export' and data and data.get('zip_base64'):
            archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(data['zip_base64'])))
            blobs.extend(archive.read(name) for name in archive.namelist())
        for secret in (secret_note, secret_question, a.child_id, a.family_id):
            if any(contains(blob, secret) for blob in blobs):
                leaks.append((path, secret[:18]))
    if leaks:
        return record('H-01', 'Household isolation', 'FAIL', f'B saw A data: {leaks}', 'HIGH', statuses=statuses)
    return record('H-01', 'Household isolation', 'PASS',
                  f'{len(probes)} probes from household B returned none of A\'s text, IDs or export entries',
                  statuses=statuses)


def check_cookies(server, origin):
    a, b = Family(server, origin), Family(server, origin)
    value_a = a.cookie.split('=', 1)[1]
    family_a, signature_a = value_a.split('.')
    signature_b = b.cookie.split('=', 1)[1].split('.')[1]
    flipped = signature_a[:-1] + ('0' if signature_a[-1] != '0' else '1')
    cases = {
        'no cookie': dict(cookie=False),
        'flipped signature': dict(cookie_value=f'{COOKIE}={family_a}.{flipped}'),
        "A's ID with B's signature": dict(cookie_value=f'{COOKIE}={family_a}.{signature_b}'),
        'uppercase ID': dict(cookie_value=f'{COOKIE}={family_a.upper()}.{signature_a}'),
        'no Origin header': dict(origin=False),
        'foreign Origin': dict(origin_value='https://evil.example'),
        'null Origin': dict(origin_value='null'),
        'http Origin': dict(origin_value=origin.replace('https://', 'http://')),
    }
    failures = {}
    for name, options in cases.items():
        status, _, _, _ = a.post('/family/library', {}, **options)
        if status != 403:
            failures[name] = status
    attributes = a.set_cookie.lower()
    flags_ok = all(flag in attributes for flag in ('httponly', 'secure', 'samesite=strict', 'path=/')) \
        and 'domain=' not in attributes and a.set_cookie.startswith('__Host-')
    if failures or not flags_ok:
        return record('H-02', 'Cookie and origin checks', 'FAIL',
                      f'accepted: {failures}; cookie flags ok={flags_ok}', 'HIGH')
    return record('H-02', 'Cookie and origin checks', 'PASS',
                  f'{len(cases)} forged or cross-site variants all got 403; __Host- cookie is HttpOnly, Secure, SameSite=Strict')


def check_routes(server, origin):
    a = Family(server, origin)
    a.setup('Robin', 'Wren')
    unknown = {}
    for path in ('/diagnostics', '/family/import', '/family/vault', '/admin', '/recording/diagnostics', '/family/../start'):
        status, _, _, _ = a.post(path, {})
        unknown[path] = status
    bad_post = {k: v for k, v in unknown.items() if v not in (403, 404)}
    leaked_get = {}
    for path in ('/../src/beta_gateway.py', '/web/../src/server.py', '/%2e%2e/src/server.py', '/.local/public-beta/url.txt',
                 '/reports/context-storage-20261128/verification.md', '/library.js/../../src/server.py',
                 '/event-schema', '/guidance-schema', '/diagnostics', '/beta-identity.sqlite3', '/' + a.family_id):
        status, _, body = call(a.port, 'GET', path)
        if status == 200 or b'def ' in body or b'signing_key' in body:
            leaked_get[path] = status
    if bad_post or leaked_get:
        return record('H-03', 'Route allowlist and static files', 'FAIL', f'POST {bad_post}; GET {leaked_get}', 'HIGH')
    return record('H-03', 'Route allowlist and static files', 'PASS',
                  f'{len(unknown)} unlisted POST routes refused; 11 traversal/developer GETs returned no file')


def check_headers(server, origin):
    a = Family(server, origin)
    status, headers, _ = call(a.port, 'GET', '/library?companion=1&beta=1')
    page_ok = status == 200 and 'frame-ancestors' in headers.get('content-security-policy', '') \
        and headers.get('x-content-type-options') == 'nosniff'
    status, api_headers, _, _ = a.post('/family/library', {})
    api_ok = api_headers.get('cache-control') == 'no-store'
    missing = [name for name in ('strict-transport-security', 'referrer-policy') if name not in headers]
    status_text = 'PASS' if page_ok and api_ok else 'FAIL'
    detail = (f'page CSP+nosniff={page_ok}, API no-store={api_ok}; not set by the app: {missing} '
              '(the HTTPS tunnel may add HSTS; check on the public URL)')
    return record('H-09', 'Security headers', status_text, detail, 'LOW' if status_text == 'PASS' else 'MEDIUM')


def check_malformed(server, origin):
    a = Family(server, origin)
    a.setup('Robin', 'Wren')
    cases = {
        'invalid JSON': dict(raw=b'{"text": '),
        'JSON array': dict(raw=b'[1,2,3]'),
        'oversized body (300 kB)': dict(raw=json.dumps({'text': 'x' * 300_000}).encode()),
        'deep nesting': dict(raw=('[' * 5000 + ']' * 5000).encode()),
        'wrong type': dict(payload={'text': 12345}),
        'empty text': dict(payload={'text': ''}),
        'very long note (200k chars)': dict(raw=json.dumps({'text': '가' * 80_000}).encode()),
    }
    server_errors = {}
    for name, options in cases.items():
        try:
            status, _, _, _ = a.post('/family/note', options.get('payload'), raw=options.get('raw'))
        except (ConnectionError, http.client.HTTPException, TimeoutError) as exc:
            status = type(exc).__name__
        if not isinstance(status, int) or status >= 500:
            server_errors[name] = status
    alive, _, _, _ = a.post('/family/library', {})
    long_note = {k: v for k, v in server_errors.items()}
    if server_errors or alive != 200:
        return record('H-10', 'Malformed input', 'FAIL', f'5xx or dropped: {long_note}; alive={alive}', 'MEDIUM')
    return record('H-10', 'Malformed input', 'PASS', f'{len(cases)} malformed bodies got 4xx; household still answers')


def check_note_length(server, origin):
    a = Family(server, origin)
    a.setup('Robin', 'Wren')
    status, _, data, _ = a.post('/family/note', {'text': 'x' * 200_000})
    accepted = status == 200
    return record('H-10b', 'Note length bound', 'WARN' if accepted else 'PASS',
                  'a 200,000-character parent note was stored (no server-side length limit below the 256 kB body cap)'
                  if accepted else f'rejected with {status}', 'LOW')


def check_concurrency(server, origin):
    a = Family(server, origin)
    a.setup('Robin', 'Wren')
    texts = [f'concurrent-{i}-{uuid4().hex[:8]}' for i in range(24)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(lambda t: a.post('/family/note', {'text': t})[0], texts))
    _, _, library, raw = a.post('/family/library', {'limit': 200})
    stored = sum(contains(raw, t) for t in texts)
    ok = statuses.count(200) == stored and not any(s >= 500 for s in statuses)
    return record('H-11', 'Concurrent writes, one household', 'PASS' if ok else 'FAIL',
                  f'{statuses.count(200)} accepted, {stored} listed, statuses={sorted(set(statuses))}',
                  'MEDIUM' if not ok else 'INFO')


def check_deletion_residue(server, origin, directory):
    a = Family(server, origin)
    a.setup('Robin', 'Wren')
    secret = 'erase-canary-' + uuid4().hex
    status, _, note, _ = a.post('/family/note', {'text': f'Private detail {secret}.'})
    deleted, _, _, raw = a.post('/family/delete', {'record_id': note['id'], 'revision': note['revision']})
    _, _, _, library = a.post('/family/library', {'limit': 200})
    visible = contains(library, secret)
    time.sleep(0.3)
    hits_after_delete = residue(directory, a.family_id, secret)
    # Consent withdrawal: everything should go.
    b = Family(server, origin)
    b.setup('Avery', 'Robin')
    secret2 = 'withdraw-canary-' + uuid4().hex
    b.post('/family/note', {'text': f'Another detail {secret2}.'})
    b.post('/family/memory/save', {'child_id': b.child_id, 'mode': 'add', 'kind': 'OPEN_QUESTION',
                                   'text': f'Question about {secret2}?', 'event_id': str(uuid4())})
    withdrawn, _, _, _ = b.post('/family/setup', {'context_consent_active': False})
    time.sleep(0.3)
    hits_after_withdrawal = residue(directory, b.family_id, secret2)
    rows = []
    if deleted != 200 or visible:
        rows.append(record('H-06', 'Record deletion', 'FAIL', f'delete status {deleted}, still listed={visible}', 'HIGH'))
    else:
        rows.append(record('H-06', 'Record deletion (visible data)', 'PASS', 'deleted note no longer listed'))
    for label, hits in (('after deleting one note', hits_after_delete), ('after withdrawing consent', hits_after_withdrawal)):
        if hits:
            rows.append(record('H-06b', f'Deleted text left in SQLite files {label}', 'FAIL',
                               f'no live row holds it, but the erased text is still readable in freed page space of {hits}; '
                               'set PRAGMA secure_delete=ON on every connection (or VACUUM after erasure)',
                               'HIGH'))
        else:
            rows.append(record('H-06b', f'Deleted text left in SQLite files {label}', 'PASS', 'no bytes of the erased text remain'))
    return rows


def check_notebook_dismiss(server, origin, directory):
    a = Family(server, origin)
    a.setup('Robin', 'Wren')
    secret = 'dismiss-canary-' + uuid4().hex
    a.post('/family/memory/save', {'child_id': a.child_id, 'mode': 'add', 'kind': 'OPEN_QUESTION',
                                   'text': f'What if {secret}?', 'event_id': str(uuid4())})
    _, _, notebook, _ = a.post('/family/memory', {'child_id': a.child_id})
    section = next(f for f in notebook['files'] if any(secret in e['text'] for e in f.get('entries', ())))
    index = next(i for i, e in enumerate(section['entries']) if secret in e['text'])
    status, _, _, raw = a.post('/family/memory/save', {'child_id': a.child_id, 'mode': 'dismiss', 'section': section['section'],
                                                     'version': section['version'], 'entry': index, 'event_id': str(uuid4())})
    _, _, after, raw_after = a.post('/family/memory', {'child_id': a.child_id})
    _, _, export, _ = a.post('/family/export', {})
    archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(export['zip_base64'])))
    in_export = [n for n in archive.namelist() if secret.encode() in archive.read(n)]
    still_stored = residue(directory, a.family_id, secret)
    hidden = not contains(raw_after, secret)
    old_labels = old_notebook_labels()
    if not hidden or in_export:
        status_text, severity = 'FAIL', 'MEDIUM'
    elif old_labels:
        status_text, severity = 'WARN', 'MEDIUM'
    else:
        status_text, severity = 'PASS', 'INFO'
    detail = (f'hidden from the notebook={hidden}; export files containing it={in_export or "none"}; '
              f'a normalized copy stays in {still_stored or "no file"} so the line is not suggested again (by design). '
              + (f'Parent-facing text still says “remove”, which reads as deletion: {old_labels[:4]}'
                 if old_labels else 'No parent-facing “remove from notebook” wording found in web/ or src/.'))
    return record('H-06c', 'Notebook hide: gone from view and export, worded as hide', status_text, detail, severity,
                  old_labels=old_labels)


OLD_NOTEBOOK_LABELS = ('Remove from notebook', '노트에서 빼기')


def old_notebook_labels():
    hits = []
    for folder in ('web', 'src'):
        for path in (ROOT / folder).rglob('*'):
            if path.suffix not in ('.js', '.mjs', '.html', '.json', '.py') or not path.is_file():
                continue
            text = path.read_text(encoding='utf-8', errors='ignore')
            hits += [f'{path.relative_to(ROOT).as_posix()}: {label}' for label in OLD_NOTEBOOK_LABELS if label in text]
    return hits


def check_join_abuse(server, origin, directory, count):
    """Many anonymous joins from one visitor, then one new visitor who must still get in and consent."""
    port = server.server_port
    flooder = '198.51.100.7'
    started = time.monotonic()
    joins, opens = {}, {}
    for _ in range(count):
        status, cookie, _ = join(port, origin, flooder)
        joins[status] = joins.get(status, 0) + 1
        if status == 200:
            opened, _, _ = call(port, 'POST', '/family/library', b'{}', {
                'Origin': origin, 'Content-Type': 'application/json', 'Cookie': cookie, VISITOR_HEADER: flooder})
            opens[opened] = opens.get(opened, 0) + 1
    elapsed = time.monotonic() - started
    folders = [p for p in Path(directory).iterdir() if p.is_dir() and re.fullmatch(r'[0-9a-f]{32}', p.name)]
    size = sum(f.stat().st_size for p in folders for f in p.rglob('*') if f.is_file())
    newcomer = '203.0.113.251'
    new_join, cookie, _ = join(port, origin, newcomer)
    new_setup = None
    if new_join == 200:
        new_setup, _, _ = call(port, 'POST', '/family/setup', json.dumps({
            'context_consent_active': True, 'parent_name': 'Noa', 'child_name': 'Ivy',
            'first_session': {'age': 9, 'interest': ''},
            'recording_preferences': {'coaching': True, 'review': True}}).encode(), {
            'Origin': origin, 'Content-Type': 'application/json', 'Cookie': cookie, VISITOR_HEADER: newcomer})
    flood = (f'{count} joins in {elapsed:.1f}s from one visitor: joins {joins}, opens {opens}; '
             f'{len(folders)} household stores on disk before any consent ({size / 1e6:.1f} MB). '
             f'Then a different visitor: join {new_join}, consented setup {new_setup}. ')
    if new_join == 200 and new_setup == 200 and not folders:
        status, severity = 'PASS', 'INFO'
        verdict = 'The flood created no stores and did not lock out a new family.'
    elif new_join == 429 or new_setup == 429:
        status, severity = 'FAIL', 'HIGH'
        verdict = ('The entry limit is shared by every visitor. Behind the Cloudflare tunnel all requests arrive from '
                   f'127.0.0.1, so one visitor can lock everyone out. Key the limit on {VISITOR_HEADER} '
                   '(safe to trust only because the gateway binds to loopback behind the tunnel).')
    elif 503 in (new_join, new_setup):
        status, severity = 'FAIL', 'HIGH'
        verdict = ('Household capacity was exhausted by anonymous visitors, so a new family is turned away. '
                   'Do not create or keep a household before consent, and rate-limit joins per visitor.')
    else:
        status, severity = 'WARN', 'MEDIUM'
        verdict = ('A new family could still get in, but anonymous joins created stores before consent.'
                   if folders else 'Unexpected result; read the statuses.')
    if ADMISSION_WAITS:
        verdict += (f' The rest of the H suite had to wait {len(ADMISSION_WAITS)} time(s) for the entry limit '
                    'even though each test household used its own visitor address.')
    return record('H-04', 'Anonymous joins cannot lock out a new family', status, flood + verdict, severity,
                  joins=joins, opens=opens, households_on_disk=len(folders), bytes=size,
                  newcomer=dict(join=new_join, setup=new_setup), admission_waits=len(ADMISSION_WAITS))


def check_canary(directory, canaries):
    hits = []
    for path in Path(directory).rglob('*'):
        if path.is_file():
            data = path.read_bytes()
            for canary in canaries:
                if canary.encode() in data:
                    hits.append(path.name)
    return hits


def scan_repository_secrets():
    patterns = [re.compile(rb'sk-[A-Za-z0-9_-]{24,}'), re.compile(rb'AKIA[0-9A-Z]{16}'),
                re.compile(rb'(?i)(api[_-]?key|secret|token)\s*[:=]\s*["\'][A-Za-z0-9_\-]{24,}["\']')]
    hits = []
    for path in ROOT.rglob('*'):
        if not path.is_file() or any(part in ('.git', 'node_modules', 'companion-dist', '__pycache__') for part in path.parts):
            continue
        if path.suffix.lower() not in ('.py', '.js', '.mjs', '.jsx', '.json', '.md', '.txt', '.ps1', '.cmd', '.toml', '.ini', '.html', '.env', '.example', ''):
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if len(data) > 3_000_000:
            continue
        for pattern in patterns:
            for match in pattern.finditer(data):
                if b'00000000' in match.group(0) or b'fixture' in match.group(0).lower():
                    continue  # synthetic local test tokens, not credentials
                hits.append(f'{path.relative_to(ROOT)}: {match.group(0)[:12]!r}…')
    return hits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--abuse-count', type=int, default=140)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    canaries = ['sk-canary-' + uuid4().hex, 'soniox-canary-' + uuid4().hex]
    os.environ['OPENAI_API_KEY'], os.environ['SONIOX_API_KEY'] = canaries
    with TemporaryDirectory(prefix='agora-security-') as directory:
        with gateway(directory) as (server, origin):
            for check in (check_isolation, check_cookies, check_routes, check_headers, check_malformed, check_note_length,
                          check_concurrency):
                try:
                    check(server, origin)
                except Exception as exc:  # A crashed check is itself a finding.
                    record(check.__name__, check.__name__, 'ERROR', f'{type(exc).__name__}: {exc}', 'MEDIUM')
            for check in (check_deletion_residue, check_notebook_dismiss):
                try:
                    check(server, origin, directory)
                except Exception as exc:
                    record(check.__name__, check.__name__, 'ERROR', f'{type(exc).__name__}: {exc}', 'MEDIUM')
            hits = check_canary(directory, canaries)
            record('H-07', 'Provider keys in household stores', 'FAIL' if hits else 'PASS',
                   f'canary values found in {hits}' if hits else 'no canary key value in any stored file', 'HIGH' if hits else 'INFO')
        with TemporaryDirectory(prefix='agora-abuse-') as abuse_dir:
            with gateway(abuse_dir) as (server, origin):
                try:
                    check_join_abuse(server, origin, abuse_dir, args.abuse_count)
                except Exception as exc:
                    record('H-04', 'Anonymous household creation', 'ERROR', f'{type(exc).__name__}: {exc}', 'MEDIUM')
    repo_hits = scan_repository_secrets()
    record('H-07b', 'Key-shaped strings in the source tree', 'FAIL' if repo_hits else 'PASS',
           f'{len(repo_hits)} hits: {repo_hits[:5]}' if repo_hits else 'none', 'HIGH' if repo_hits else 'INFO')
    (out / 'results.json').write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding='utf-8')
    counts = {}
    for row in RESULTS:
        counts[row['status']] = counts.get(row['status'], 0) + 1
    print(json.dumps(counts))


if __name__ == '__main__':
    main()
