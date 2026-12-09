"""Run the public catalog and real account gateway against isolated, offline fixtures."""
from contextlib import contextmanager
from csv import DictReader
from functools import partial
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
from pathlib import Path
from secrets import token_urlsafe
import sys
from tempfile import TemporaryDirectory
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.beta_gateway import create_beta_server
from src.family.beta_runtime import open_household
from src.session_catalog import catalog_items
from src.timely_sessions import TimelySessions


@contextmanager
def server_at(directory):
    latest = TimelySessions(fetch=lambda: [])
    try:
        with create_beta_server('127.0.0.1', 0, directory, account_mode=True,
                                allow_local_origin=True, open_household=partial(
                                    open_household, timely_sessions=latest, account_workbench=True,
                                    live_providers=False)) as server:
            port = server.server_port
            origin = f'http://localhost:{port}'
            server.set_origin(origin)
            worker = Thread(target=server.serve_forever, args=(.02,), daemon=True)
            worker.start()
            try:
                yield port, origin
            finally:
                server.shutdown()
                worker.join()
    finally:
        latest.close()


def request(server, path, data=None, cookie=None):
    port, origin = server
    headers = {'Host': f'localhost:{port}', 'Origin': origin, 'Content-Type': 'application/json'}
    if cookie:
        headers['Cookie'] = cookie
    connection = HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        connection.request('GET' if data is None else 'POST', path,
                           json.dumps(data).encode() if data is not None else None, headers)
        reply = connection.getresponse()
        raw = reply.read()
        if reply.status != 200:
            raise AssertionError(f'{path} returned {reply.status}')
        return reply.headers, (json.loads(raw) if reply.headers.get_content_type() == 'application/json' else raw)
    finally:
        connection.close()


def login(server, action, login_data):
    headers, _ = request(server, f'/account/{action}', login_data)
    cookie, = SimpleCookie(headers['Set-Cookie']).values()
    return f'{cookie.key}={cookie.value}'


def run():
    credentials = {'email': 'parent@example.invalid', 'password': token_urlsafe(24)}
    demo = ('AG001', 'AG002', 'AG003')
    with (Path(__file__).resolve().parents[1] / 'content/catalog/works.tsv').open(
            encoding='utf-8-sig', newline='') as stream:
        works = {row['catalog_id'] for row in DictReader(stream, delimiter='\t')}
    for language in ('en', 'ko'):
        rows = catalog_items(language)
        assert len(rows) == len(works) and {row['catalog_id'] for row in rows} == works, language
        assert set(demo).issubset(works)
    with TemporaryDirectory(prefix='agora-public-preview-') as directory:
        with server_at(Path(directory)) as server:
            for path in ('/account', '/desktop', '/fonts/PretendardVariable-1.3.9.woff2', '/account.js'):
                _, body = request(server, path)
                assert body, path
            cookie = login(server, 'register', credentials)
            request(server, '/family/setup', {'context_consent_active': True, 'child_name': 'Test child'}, cookie)
            for path in ('/companion.css', '/live-coach.js', '/workbench.js'):
                _, body = request(server, path, cookie=cookie)
                assert body, path
            _, inbox = request(server, '/companion/inbox', {}, cookie)
            child_id = inbox['child_id']
            _, saved = request(server, '/family/plans/save',
                               {'child_id': child_id, 'starter': {'id': demo[0]}}, cookie)
        with server_at(Path(directory)) as server:
            cookie = login(server, 'login', credentials)
            plan = saved['plan']
            _, reopened = request(server, '/family/plans/open',
                                  {'child_id': child_id, 'plan_id': plan['plan_id'], 'version': plan['version']}, cookie)
            assert reopened['plan'] == plan
    print(f'PASS {len(works)} catalog entries in both languages, built assets, family setup, '
          'save and reopen after restart.')


if __name__ == '__main__':
    run()
