"""Exercise two browser households on the same public URL, without provider traffic."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest

if find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional application dependencies absent.')

from src.beta_gateway import BETA_PAGE, COOKIE, SETUP_LANGUAGE, JoinLimit, create_beta_server
from src.family.beta_runtime import open_household


class PublicBetaTests(unittest.TestCase):
    origin = 'https://agora.example'

    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.start_server()
        self.addCleanup(self.stop_server)

    def start_server(self):
        self.server = create_beta_server('127.0.0.1', 0, Path(self.directory.name),
                                         open_household=partial(open_household, live_providers=False))
        self.server.set_origin(self.origin)
        self.thread = Thread(target=self.server.serve_forever, args=(.025,), daemon=True)
        self.thread.start()

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(5)
        self.server.server_close()

    def request(self, path, value=None, cookie=None, **extra_headers):
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=8)
        try:
            headers = {'Origin': self.origin, 'Content-Type': 'application/json', **extra_headers}
            if cookie:
                headers['Cookie'] = cookie
            connection.request('GET' if value is None else 'POST', path,
                               json.dumps(value).encode() if value is not None else None, headers)
            response = connection.getresponse()
            body = response.read()
            if response.headers.get_content_type() == 'application/json':
                body = json.loads(body)
            return response.status, response.headers, body
        finally:
            connection.close()

    def join(self, existing=None):
        status, headers, body = self.request('/beta/join', {}, existing)
        self.assertEqual((status, body), (200, {'accepted': True}))
        cookie = SimpleCookie(headers['Set-Cookie'])[COOKIE]
        self.assertTrue(cookie['httponly'] and cookie['secure'])
        self.assertEqual((cookie['samesite'], cookie['path']), ('Strict', '/'))
        return f'{COOKIE}={cookie.value}'

    def ok(self, path, value, cookie):
        status, _, body = self.request(path, value, cookie)
        self.assertEqual(status, 200, body)
        return body

    def onboard(self, cookie, name):
        return self.ok('/family/setup', {'context_consent_active': True, 'child_name': name}, cookie)

    def test_public_pilot_guides_open_without_creating_a_household(self):
        for path,mime in [('/beta/test-guide','text/html'),('/beta/test-guide.txt','text/plain')]:
            status,headers,body=self.request(path)
            self.assertEqual((status,headers.get_content_type()),(200,mime))
            self.assertNotIn('Set-Cookie',headers)
            self.assertIn('부모처럼 한 번 써보기',body.decode('utf-8'))
        self.assertEqual(self.request('/reports/context-storage-20261128/verification.md')[0],404)
        self.assertEqual(self.server.households,{})

    def test_entry_and_join_do_not_create_any_household_runtime(self):
        status, headers, _ = self.request('/')
        self.assertEqual((status, headers['Location']), (302, BETA_PAGE))
        self.assertEqual(self.request(BETA_PAGE)[0], 200)
        self.assertEqual(self.request('/companion.js')[0], 200)
        status, headers, _ = self.request('/beta/join', {}, Origin='https://elsewhere.example')
        self.assertEqual(status, 403)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(self.request('/beta/join', {'family_id': 'supplied'})[0], 400)
        cookie = self.join()
        self.assertEqual(self.join(cookie), cookie)
        self.assertNotEqual(self.join(), cookie)
        self.assertFalse(self.server.households)
        self.assertFalse(list(Path(self.directory.name).glob('*/family.sqlite3')))

    def test_language_and_first_visit_are_stateless_until_valid_consent(self):
        cookie = self.join()
        first = self.ok('/family/library', {}, cookie)
        self.assertFalse(first['consent'])
        self.assertTrue(first['uses_recording_preferences'])
        status, headers, _ = self.request('/family/language', {'language': 'ko'}, cookie)
        self.assertEqual(status, 200)
        language = SimpleCookie(headers['Set-Cookie'])[SETUP_LANGUAGE].coded_value
        cookie = f'{cookie}; {SETUP_LANGUAGE}={language}'
        self.assertEqual(self.ok('/family/library', {}, cookie)['language'], 'ko')
        self.assertEqual(self.request('/family/setup', {'context_consent_active': False}, cookie)[0], 200)
        self.assertEqual(self.request('/family/setup', {'context_consent_active': True,
                                     'parent_name': ' '}, cookie)[0], 400)
        self.assertFalse(self.server.households)
        self.assertFalse([p for p in Path(self.directory.name).iterdir() if p.is_dir()])
        self.stop_server()
        self.start_server()
        self.assertEqual(self.ok('/family/library', {}, cookie)['language'], 'ko')
        result = self.onboard(cookie, 'Mina')
        self.assertTrue(result['consent'])
        self.assertEqual(result['language'], 'ko')
        self.assertEqual(len(list(Path(self.directory.name).glob('*/family.sqlite3'))), 1)

    def test_join_quota_allows_an_issued_identity_to_complete_setup(self):
        self.server.join_limit = JoinLimit(per_minute=1)
        self.server.cloudflare_tunnel = True
        cookie = self.join()
        self.assertEqual(self.request('/beta/join', {})[0], 429)
        self.assertEqual(self.join(cookie), cookie)
        self.assertTrue(self.onboard(cookie, 'Robin')['consent'])
        status, headers, _ = self.request('/beta/join', {}, **{'CF-Connecting-IP': '192.0.2.22'})
        self.assertEqual(status, 200)
        second = SimpleCookie(headers['Set-Cookie'])[COOKIE].value
        self.assertTrue(self.onboard(f'{COOKIE}={second}', 'Ari')['consent'])

    def test_join_quota_expires_per_address_and_only_trusts_the_owned_tunnel(self):
        clock = [0]
        limit = JoinLimit(per_minute=1, max_addresses=2, clock=lambda: clock[0])
        self.assertTrue(limit.allow('a'))
        self.assertFalse(limit.allow('a'))
        self.assertTrue(limit.allow('b'))
        self.assertFalse(limit.allow('c'))
        clock[0] = 60
        self.assertTrue(limit.allow('a'))
        self.assertTrue(limit.allow('c'))
        headers = {'CF-Connecting-IP': '192.0.2.15'}
        self.assertEqual(self.server.join_address('127.0.0.1', headers), '127.0.0.1')
        self.server.cloudflare_tunnel = True
        self.assertEqual(self.server.join_address('127.0.0.1', headers), '192.0.2.15')

    def test_access_requires_same_origin_and_issued_cookie_and_consent(self):
        cookie = self.join()
        self.assertEqual(self.request('/family/library', {})[0], 403)
        self.assertEqual(self.request('/family/library', {}, cookie, Origin='')[0], 403)
        self.assertEqual(self.request('/family/library', {}, cookie[:-1])[0], 403)
        self.assertEqual(self.request('/diagnostics')[0], 404)
        for path in ('/diagnostics', '/recording/diagnostics', '/pilot/accept', '/unknown'):
            self.assertEqual(self.request(path, {}, cookie)[0], 404, path)
        for path in ('/companion/reply', '/session/chat', '/recording/session/chat', '/stream/start'):
            self.assertEqual(self.request(path, {}, cookie)[0], 403, path)

    def test_two_households_keep_independent_records_across_restart_and_withdrawal(self):
        a, b = self.join(), self.join()
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(self.onboard, (a, b), ('Rowan', 'Lily')))
        self.ok('/family/note', {'text': 'One family saw an owl.'}, a)
        a_library = self.ok('/family/library', {}, a)
        source_id = a_library['sources'][0]['id']
        a_family_id = a_library['sources'][0]['family_id']
        status, _, value = self.request('/family/source', {'record_id': source_id, 'family_id': a_family_id}, b,
                                        **{'X-Agora-Key': a_family_id})
        self.assertNotIn('One family saw an owl.', str(value))
        self.assertIn(status, (400, 404))
        self.stop_server()
        self.start_server()
        self.assertEqual(self.join(a), a)
        self.assertEqual(self.ok('/family/library', {}, a)['sources'][0]['id'], source_id)
        b_library = self.ok('/family/library', {'family_id': a_family_id}, b)
        self.assertEqual([p['name'] for p in b_library['people'] if p['kind'] == 'CHILD'], ['Lily'])
        self.assertFalse(b_library['sources'])
        self.ok('/family/setup', {'context_consent_active': False}, b)
        self.assertTrue(self.ok('/family/library', {}, a)['consent'])
        self.assertFalse(self.ok('/family/library', {}, b)['consent'])

    def test_idle_runtime_sleeps_and_resumes_with_same_private_data(self):
        cookie = self.join()
        self.onboard(cookie, 'Sage')
        family = self.server.friend_invite.identify({'Cookie': cookie})
        with self.server.use(family) as resident:
            resident.last_request = monotonic() - 7200
            self.assertFalse(resident.can_sleep(monotonic()))
        # Receiving an HTTP body can precede release of its household lease.
        # Set idle time only after all requests have finished updating it.
        released=monotonic()+4
        while True:
            with self.server.households_lock:
                if not resident.in_use:
                    resident.last_request = monotonic() - 7200
                    break
            self.assertLess(monotonic(),released,'Onboarding still owns the household')
            sleep(.01)
        deadline = monotonic() + 4
        while family in self.server.households and monotonic() < deadline:
            sleep(.025)
        self.assertNotIn(family, self.server.households)
        people = self.ok('/family/library', {}, cookie)['people']
        self.assertEqual([p['name'] for p in people if p['kind'] == 'CHILD'], ['Sage'])
