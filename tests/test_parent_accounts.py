"""Exercise the parent device session and the persisted family through real HTTP."""
from functools import partial
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from src.account_operations import AccountOperations
from src.beta_gateway import ACCOUNT_COOKIE, BETA_PAGE, JoinLimit, create_beta_server
from src.family.beta_runtime import open_household


class ParentAccessTests(unittest.TestCase):
    email = 'casey@example.test'
    password = 'test account password'
    origin = 'https://accounts.agora.test'

    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.start()
        self.addCleanup(self.stop)

    def start(self):
        self.server = create_beta_server(
            '127.0.0.1', 0, Path(self.directory.name), account_mode=True,
            open_household=partial(open_household, live_providers=False, account_workbench=True))
        self.server.set_origin(self.origin)
        self.thread = Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.thread.join(5)
        self.server.server_close()

    def request(self, path, body=None, cookie=None, **headers):
        headers = {'Host': 'accounts.agora.test', 'Origin': self.origin, 'Content-Type': 'application/json', **headers}
        if cookie:
            headers['Cookie'] = cookie
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            connection.request('GET' if body is None else 'POST', path,
                               json.dumps(body) if body is not None else None, headers)
            reply = connection.getresponse()
            raw = reply.read()
            value = json.loads(raw) if reply.headers.get_content_type() == 'application/json' else raw
            return reply.status, reply.headers, value
        finally:
            connection.close()

    def credentials(self, action='register', email=None, password=None, **extra):
        status, headers, result = self.request('/account/' + action,
            {'email': email or self.email, 'password': password or self.password, **extra})
        self.assertEqual(status, 200, result)
        cookie = SimpleCookie(headers['Set-Cookie'])[ACCOUNT_COOKIE]
        self.assertTrue(cookie['httponly'] and cookie['secure'] and cookie['max-age'])
        self.assertEqual((cookie['samesite'], cookie['path']), ('Strict', '/'))
        return f'{ACCOUNT_COOKIE}={cookie.value}', result

    def test_hosted_consent_gate_and_parent_erasure_after_revocation(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        operations = AccountOperations(root / 'guard.sqlite3', self.directory.name)
        self.server.account_operations = operations
        self.server.account_support = {'support': 'https://example.test/help'}
        self.assertEqual(self.request('/desktop')[0], 200)
        self.assertEqual(self.request('/desktop/support')[2], self.server.account_support)
        self.assertEqual(self.request('/healthz')[2]['status'], 'up')
        self.assertEqual(self.request('/healthz', **{'X-Agora-Client-IP': '192.0.2.4'})[0], 404)

        code = operations.issue_invitation(self.email)
        payload = {'email': 'other@example.test', 'password': self.password, 'invite_code': code}
        self.assertEqual(self.request('/account/register', payload)[0], 403)
        cookie, _ = self.credentials(invite_code=code)
        self.assertFalse(operations.invite_valid(self.email, code))
        family = self.server.friend_invite.identify({'Cookie': cookie})
        setup = {'context_consent_active': True, 'child_name': 'Test child'}
        self.assertFalse(self.request('/account/status', {}, cookie)[2]['family_ready'])
        self.assertEqual(self.request('/family/setup', setup, cookie)[0], 403)
        self.assertFalse((Path(self.directory.name) / family).exists())
        self.assertEqual(self.request('/family/library', {}, cookie)[0], 403)
        operations.set_approval(family, 'test-receipt')
        self.assertTrue(self.request('/account/status', {}, cookie)[2]['family_ready'])
        self.assertEqual(self.request('/family/setup', setup, cookie)[0], 200)
        self.assertEqual(self.request('/family/note', {'text': 'A fictional day'}, cookie)[0], 200)
        operations.set_approval(family)
        self.assertEqual(self.request('/family/library', {}, cookie)[0], 403)
        before = operations.generation()
        self.assertTrue(self.request('/family/setup', {'context_consent_active': False}, cookie)[2]['deleted'])
        self.assertNotEqual(operations.generation(), before)
        operations.set_approval(family, 'second-receipt')
        self.assertFalse(self.request('/family/library', {}, cookie)[2]['consent'])

    def test_independent_devices_resume_same_family_after_server_restart_and_can_logout(self):
        first, registered = self.credentials(email='Casey@Example.Test')
        self.assertTrue(registered['recovery_code'])
        self.assertFalse(list(Path(self.directory.name).glob('*/family.sqlite3')))
        self.assertEqual(self.request('/family/setup', {'context_consent_active': True,
            'child_name': 'Ari'}, first)[0], 200)
        self.assertEqual(self.request('/family/note', {'text': 'Our paper kite'}, first)[0], 200)
        self.stop()
        self.start()
        second, result = self.credentials('login')
        self.assertNotEqual(first, second)
        self.assertNotIn('recovery_code', result)
        for cookie in (first, second):
            self.assertEqual(self.request('/account/status', {}, cookie)[2]['email'], self.email)
            self.assertIn('Our paper kite', str(self.request('/family/library', {}, cookie)[2]))
        other, _ = self.credentials(email='second@example.test')
        other_library = self.request('/family/library', {}, other)[2]
        self.assertFalse(other_library['consent'])
        self.assertNotIn('Our paper kite', str(other_library))
        self.assertEqual(self.request('/account/logout', {}, first)[0], 200)
        self.assertEqual(self.request('/family/library', {}, first)[0], 401)
        self.assertEqual(self.request('/family/library', {}, second)[0], 200)
        third, _ = self.credentials('login')
        self.assertEqual(self.request('/account/logout-all', {}, second)[0], 200)
        self.assertFalse(self.request('/account/status', {}, third)[2]['authenticated'])
        self.assertTrue(self.request('/account/status', {}, other)[2]['authenticated'])

    def test_recovery_replaces_password_recovery_code_and_all_devices_without_changing_family(self):
        first, data = self.credentials()
        second, _ = self.credentials('login')
        identity = self.server.friend_invite.identify({'Cookie': first})
        code = data['recovery_code']
        new, updated = self.credentials('recover', recovery_code=code, password='changed test password')
        self.assertNotEqual(updated['recovery_code'], code)
        self.assertEqual(self.server.friend_invite.identify({'Cookie': new}), identity)
        for cookie in (first, second):
            self.assertEqual(self.request('/family/library', {}, cookie)[0], 401)
        self.assertEqual(self.request('/account/recover', {'email': self.email, 'password': self.password,
                                                         'recovery_code': code})[0], 401)
        self.assertEqual(self.request('/account/login', {'email': self.email, 'password': self.password})[0], 401)
        saved = (Path(self.directory.name) / 'parent-accounts.sqlite3').read_bytes()
        for secret in (code, updated['recovery_code'], self.password, new.split('=', 1)[1]):
            self.assertNotIn(secret.encode(), saved)

    def test_child_handoff_cannot_use_parent_sessions_or_other_grants(self):
        first, _ = self.credentials()
        other_device, _ = self.credentials('login')
        access = self.server.friend_invite
        grant = 'test-child-a'
        cookie = access.child_cookie({'Cookie': first}, grant).split(';', 1)[0]
        self.assertIsNone(access.identify({'Cookie': first}))
        self.assertTrue(self.request('/account/status', {}, other_device)[2]['authenticated'])
        self.assertFalse(self.request('/account/status', {}, cookie)[2]['authenticated'])
        self.assertEqual(self.request('/account/logout-all', {}, cookie)[0], 401)
        for path in ('/family/library', '/family/setup', '/workbench/open', '/workbench/gallery/open',
                     '/workbench/onboarding/save', '/beta/join'):
            self.assertEqual(self.request(path, {}, cookie, **{'X-Agora-Workbench': grant})[0], 403, path)
        self.assertEqual(self.request('/workbench/view', {}, cookie, **{'X-Agora-Workbench': 'wrong'})[0], 403)
        self.assertEqual(self.request('/', cookie=cookie)[1]['Location'], '/account')
        restored, _, _ = self.request('/account/login', {'email': self.email, 'password': self.password}, cookie)
        self.assertEqual(restored, 200)
        self.assertIsNone(access.identify({'Cookie': cookie}))

    def test_account_mode_rejects_unsigned_guest_access_and_bounds_sign_in_attempts(self):
        self.assertEqual(self.request('/')[1]['Location'], '/account')
        self.assertEqual(self.request(BETA_PAGE)[1]['Location'], '/account')
        self.assertEqual(self.request('/beta/join', {})[0], 401)
        self.assertEqual(self.request('/account/status', {}, Origin='https://wrong.test')[0], 403)
        self.assertEqual(self.request('/account/status', {}, Host='wrong.test')[0], 403)
        self.assertEqual(self.request('/account', Host='wrong.test')[0], 403)
        self.assertEqual(self.request('/account/register', {'email': self.email,
                         'password': self.password, 'family_id': 'ignored'})[0], 400)
        cookie, _ = self.credentials()
        self.assertEqual(self.request('/beta/join', {}, cookie)[2], {'accepted': True, 'account_mode': True})
        self.server.login_limit = JoinLimit(per_minute=1)
        wrong = {'email': self.email, 'password': 'wrong password guess'}
        self.assertEqual(self.request('/account/login', wrong)[0], 401)
        self.assertEqual(self.request('/account/login', wrong)[0], 429)

    def test_plan_and_workbench_share_family_with_handoff_and_parent_sign_in_after_restart(self):
        parent, _ = self.credentials()
        self.assertEqual(self.request('/family/setup', {'context_consent_active': True,
                                                        'child_name': 'Ari'}, parent)[0], 200)
        library = self.request('/family/library', {}, parent)[2]
        child = next(p['id'] for p in library['people'] if p['kind'] == 'CHILD')
        plan = self.request('/family/plans/save', {'child_id':child, 'starter':{'id':'EA247'}}, parent)[2]['plan']
        status, headers, opened = self.request('/workbench/open', {'child_id':child}, parent)
        self.assertEqual(status, 200, opened)
        child_cookie = headers['Set-Cookie'].split(';', 1)[0]
        self.assertNotEqual(child_cookie, parent)
        self.assertEqual(self.request('/workbench/view', {}, child_cookie,
                                     **{'X-Agora-Workbench':opened['grant']})[0], 200)
        self.assertEqual(self.request('/family/library', {}, child_cookie)[0], 403)
        self.assertEqual(self.request('/family/library', {}, parent)[0], 401)
        self.stop()
        self.start()
        next_day, _ = self.credentials('login')
        result = self.request('/family/plans/open',
                              {'child_id':child, 'plan_id':plan['plan_id'], 'version':plan['version']}, next_day)
        self.assertEqual(result[2]['plan'], plan)
        self.assertEqual(self.request('/workbench/gallery/open', {}, next_day)[0], 200)

    def test_http_localhost_requires_explicit_development_setting_and_bound_port(self):
        origin = f'http://localhost:{self.server.server_port}'
        with self.assertRaises(ValueError):
            self.server.set_origin(origin)
        self.server.allow_local_origin = True
        for wrong in ('http://127.0.0.1:1234', 'http://localhost:2', 'http://example.org'):
            with self.assertRaises(ValueError):
                self.server.set_origin(wrong)
        self.server.set_origin(origin)
        status = self.request('/account/status', {}, Origin=origin, Host=origin.split('//')[1])
        self.assertEqual(status[0], 200)

    def test_proxy_address_is_opt_in_and_falls_back_to_peer(self):
        peer = '127.0.0.1'
        headers = {'X-Agora-Client-IP': '192.0.2.45', 'X-Forwarded-For': '192.0.2.54',
                   'CF-Connecting-IP': '192.0.2.63'}
        self.assertEqual(self.server.join_address(peer, headers), peer)
        self.server.account_proxy_address = True
        self.assertEqual(self.server.join_address(peer, headers), '192.0.2.45')
        self.assertEqual(self.server.join_address(peer, {**headers, 'X-Agora-Client-IP': 'invalid'}), peer)
