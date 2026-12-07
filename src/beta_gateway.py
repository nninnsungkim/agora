"""A public entry page and a private, browser-bound application per beta household."""
from contextlib import closing, contextmanager
from collections import OrderedDict, deque
from hashlib import sha256
import hmac
from http.client import HTTPMessage
from http.cookies import CookieError, SimpleCookie
from http.server import ThreadingHTTPServer
from ipaddress import ip_address
import json
import logging
from pathlib import Path
import re
from secrets import token_bytes, token_hex
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import urlsplit

from .companion_recording import CompanionRecording
from .http_utils import discard_small_request_body
from .iphone_experiment import COMPANION_RECORDING_ROUTES, Handler, poll_household
from .parent_accounts import AccountError, ParentAccounts, _login_id


BETA_PAGE = '/library?companion=1&beta=1'
_GUIDE_DIR = Path(__file__).resolve().parents[1] / 'reports' / 'context-storage-20261128'
_TEST_GUIDES = {
    '/beta/test-guide': ('claude-pilot.html', 'text/html; charset=utf-8'),
    '/beta/test-guide.txt': ('claude-pilot.txt', 'text/plain; charset=utf-8'),
}
COOKIE = '__Host-agora-beta'
ACCOUNT_COOKIE = '__Host-agora-device'
SETUP_LANGUAGE = '__Host-agora-setup-language'
_ACCOUNT_FILES = {
    '/account': ('account.html', 'text/html; charset=utf-8'),
    '/desktop': ('account.html', 'text/html; charset=utf-8'),
    '/account.js': ('companion-dist/account.js', 'text/javascript; charset=utf-8'),
    '/account.css': ('companion-dist/account.css', 'text/css; charset=utf-8'),
    '/account-device.mjs': ('account-device.mjs', 'text/javascript; charset=utf-8'),
    '/agora.webmanifest': ('agora.webmanifest', 'application/manifest+json'),
    '/agora-192.png': ('agora-192.png', 'image/png'),
    '/agora-512.png': ('agora-512.png', 'image/png'),
}
_RECOVERY_CHANGES = {
    '/family/setup', '/family/delete', '/family/memory/save', '/family/memory/review',
    '/family/project/remove-step', '/workbench/history/delete', '/correct',
    '/speakers/assign', '/recording/correct', '/recording/speakers/assign',
}
_PARENT_WORKBENCH = {'/workbench/open', '/workbench/gallery/open', '/workbench/evidence/open',
                     '/workbench/onboarding/view', '/workbench/onboarding/save'}
_LOG = logging.getLogger(__name__)
_ONBOARDING = {'/family/library', '/family/setup', '/family/language'}
_FAMILY = {'/family/' + path for path in (
    'child-age', 'recording-preferences', 'plans/list', 'plans/open', 'plans/preview', 'plans/preparation',
    'plans/from-source', 'plans/save', 'plans/revise', 'source', 'person', 'note', 'delete',
    'planning/open', 'planning/status', 'planning/turn', 'planning/finish', 'planning/discard', 'planning/material',
    'planning/voice/open', 'planning/voice/close',
    'search', 'memory', 'memory/save', 'memory/highlight', 'memory/review', 'memory/photo',
    'inquiry', 'project/start', 'project/step', 'project/conversation-ideas',
    'project/from-conversation', 'project/invitation', 'project/dismiss-offer', 'project/artifact',
    'project/note', 'project/remove-step', 'project/directions', 'project/choose-direction',
    'resume', 'voice-note', 'export', 'recording-readiness', 'coaching-readiness',
    'coaching-status', 'audio-readiness')}
_RECORDING = {'/recording' + path for path in COMPANION_RECORDING_ROUTES
              if path != '/diagnostics'}
_ROUTES = _ONBOARDING | _FAMILY | _RECORDING | {
    '/companion/inbox', '/companion/reply', '/conundrums/select', '/conundrums/prepare',
    '/session-ideas/recommend', '/session-ideas/generate', '/session-ideas/topic',
    '/session-ideas/prepare', '/preparation/status', '/session/chat', '/session/view',
    '/session/review', '/session/review/plan', '/guidance/rendered', '/control', '/correct',
    '/speakers/assign', '/stream/start', '/stream/chunk', '/stream/finish', '/stream/cancel',
    '/start', '/events', '/recording/export'}


class OriginAccess:
    origin = None
    def set_origin(self, origin):
        parts = urlsplit(origin)
        if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password
                or origin != 'https://' + parts.netloc):
            raise ValueError('Use the HTTPS origin of the public beta.')
        self.origin = origin

    def same_origin(self, headers):
        return self.origin is not None and headers.get('Origin') == self.origin

    def authorized(self, headers):
        return self.same_origin(headers) and bool(self.identify(headers))


class BrowserAccess(OriginAccess):
    def __init__(self, directory):
        # Concurrent launches use the same committed key. Public clients never receive it.
        with closing(sqlite3.connect(directory / 'beta-identity.sqlite3')) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS identity (id INTEGER PRIMARY KEY, signing_key BLOB NOT NULL)')
            db.execute('INSERT OR IGNORE INTO identity VALUES (1, ?)', (token_bytes(32),))
            self.key, = db.execute('SELECT signing_key FROM identity WHERE id = 1').fetchone()

    def _signature(self, family_id):
        return hmac.new(self.key, family_id.encode('ascii'), sha256).hexdigest()

    def identify(self, headers):
        cookies = SimpleCookie()
        try:
            cookies.load(headers.get('Cookie', ''))
        except CookieError:
            return None
        entry = cookies.get(COOKIE)
        match = re.fullmatch(r'([0-9a-f]{32})\.([0-9a-f]{64})', entry.value) if entry else None
        if match and hmac.compare_digest(self._signature(match[1]), match[2]):
            return match[1]
        return None

    def cookie(self, family_id):
        return (f'{COOKIE}={family_id}.{self._signature(family_id)}; Path=/; '
                'HttpOnly; Secure; SameSite=Strict; Max-Age=31536000')


class AccountAccess(OriginAccess):
    def __init__(self, directory):
        self.accounts = ParentAccounts(directory)

    @staticmethod
    def token(headers):
        try:
            cookie = SimpleCookie(headers.get('Cookie', '')).get(ACCOUNT_COOKIE)
        except CookieError:
            return None
        if cookie and re.fullmatch(r'[A-Za-z0-9_-]{43}', cookie.value):
            return cookie.value
        return None

    def session(self, headers):
        # The request handler creates a fresh HTTPMessage for each request. Keep its
        # device scope stable through dispatch and avoid repeated SQLite reads per audio chunk.
        if isinstance(headers, HTTPMessage):
            if not hasattr(headers, '_agora_device_session'):
                headers._agora_device_session = self.accounts.identity(self.token(headers))
            return headers._agora_device_session
        return self.accounts.identity(self.token(headers))

    def identify(self, headers):
        session = self.session(headers)
        return session[0] if session else None

    def child_grant_digest(self, headers):
        session = self.session(headers)
        return session[1] if session else None

    @staticmethod
    def cookie(token, lifetime):
        return (f'{ACCOUNT_COOKIE}={token}; Path=/; HttpOnly; Secure; '
                f'SameSite=Strict; Max-Age={lifetime}')

    def child_cookie(self, headers, grant):
        token = self.accounts.handoff(self.token(headers), grant)
        return self.cookie(token, self.accounts.child_lifetime)


class JoinLimit:
    """Limit new browser identities; keep only a bounded minute of recent arrivals."""
    def __init__(self, per_minute=10, max_addresses=4096, clock=monotonic):
        self.per_minute = per_minute
        self.max_addresses = max_addresses
        self.clock = clock
        self.lock = Lock()
        self.recent = OrderedDict()

    def allow(self, address):
        with self.lock:
            now = self.clock()
            while self.recent and next(iter(self.recent.values()))[-1] <= now - 60:
                self.recent.popitem(last=False)
            times = self.recent.get(address)
            if times is None:
                if len(self.recent) >= self.max_addresses:
                    return False
                times = self.recent[address] = deque()
            while times and times[0] <= now - 60:
                times.popleft()
            if len(times) >= self.per_minute:
                return False
            times.append(now)
            self.recent.move_to_end(address)
            return True


class Household:
    def __init__(self, access):
        self.friend_invite = access
        self.account_mode = isinstance(access, AccountAccess)
        self.workbench_origin = access.origin if self.account_mode else None
        self.workbench = None
        self.request_lock = Lock()
        self.open_lock = Lock()
        self.runtime = None
        self.rehearsal = self.companion_recording = None
        self.in_use = 0
        self.last_request = monotonic()
        self.closing = False
        self.release_when_idle = False

    def activate(self, factory, directory, family_id):
        with self.open_lock:
            if self.runtime is None:
                runtime = factory(directory, family_id)
                try:
                    service = runtime.service
                    if not service.family_voice or not service.companion or service.family_id != family_id:
                        raise RuntimeError('Incorrect beta household binding.')
                    self.rehearsal = service.rehearsal
                    self.companion_recording = CompanionRecording(self.rehearsal, self.rehearsal)
                    if self.account_mode:
                        self.workbench = getattr(runtime, 'workbench', None)
                    self.runtime = runtime
                except BaseException:
                    runtime.close()
                    raise

    def can_sleep(self, now):
        idle = now - self.last_request
        if self.in_use or self.closing:
            return False
        if self.release_when_idle:
            return True
        if idle < 1800:
            return False
        if not self.runtime:
            return True
        review_job = (self.rehearsal.review or {}).get('future')
        if review_job and not review_job.done():
            return False
        if self.rehearsal.phase == 'live':
            # Browser polling counts as activity even when a conversation is paused.
            # Unload an abandoned runtime only after its capture is gone. The
            # database checkpoint keeps its original status for normal resume.
            return idle >= 86400 and not self.rehearsal.live and not self.rehearsal.suspended_capture
        return True


class HouseholdUnavailable(Exception):
    pass


class SetupRequired(Exception):
    pass


class BetaServer(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = False

    def __init__(self, bind, port, directory, open_household, cloudflare_tunnel=False,
                 *, account_mode=False, allow_local_origin=False, account_proxy_address=False,
                 account_operations=None, account_support=None):
        if not ip_address(bind).is_loopback:
            raise ValueError('Bind the beta gateway to a loopback address behind the HTTPS tunnel.')
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.account_mode = account_mode
        self.account_operations = account_operations
        self.account_support = account_support or {}
        self.allow_local_origin = allow_local_origin and account_mode
        self.account_proxy_address = account_proxy_address and account_mode
        self.friend_invite = AccountAccess(self.directory) if account_mode else BrowserAccess(self.directory)
        self.open_household = open_household
        self.cloudflare_tunnel = cloudflare_tunnel
        self.join_limit = JoinLimit()
        if account_mode:
            self.login_limit = JoinLimit(per_minute=30)
            self.account_attempt_limit = JoinLimit(per_minute=10)
        self.households = {}
        self.households_lock = Lock()
        self.retention_stop = Event()
        self.retention_thread = None
        super().__init__((bind, port), BetaHandler)

    def set_origin(self, origin):
        if self.allow_local_origin and origin == f'http://localhost:{self.server_port}':
            self.friend_invite.origin = origin
            return
        self.friend_invite.set_origin(origin)

    @property
    def workbench_origin(self):
        return self.friend_invite.origin if self.account_mode else None

    def join_address(self, peer, headers):
        # Only a dedicated loopback proxy that overwrites this header may enable it.
        if self.account_proxy_address or self.cloudflare_tunnel:
            name = 'X-Agora-Client-IP' if self.account_proxy_address else 'CF-Connecting-IP'
            try:
                return str(ip_address(headers.get(name, '')))
            except ValueError:
                pass
        return peer

    def stored_consent(self, family_id):
        database = self.directory / family_id / 'family.sqlite3'
        if not database.is_file() or database.resolve() != database:
            return False
        try:
            with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
                return bool(db.execute('SELECT 1 FROM fc_families WHERE id=? AND consent=1',
                                       (family_id,)).fetchone())
        except sqlite3.Error as exc:
            raise HouseholdUnavailable from exc

    @contextmanager
    def use(self, family_id, *, allow_create=False):
        if not allow_create:
            with self.households_lock:
                resident = self.households.get(family_id)
                if resident and resident.release_when_idle:
                    raise SetupRequired
            if (resident is None or resident.runtime is None) and not self.stored_consent(family_id):
                raise SetupRequired
        with self.households_lock:
            household = self.households.get(family_id)
            if household is None:
                # A concurrency limit protects the host; signed memberships have no count limit.
                if len(self.households) >= 128:
                    raise HouseholdUnavailable
                household = self.households[family_id] = Household(self.friend_invite)
            if household.closing:
                raise HouseholdUnavailable
            household.in_use += 1
        try:
            try:
                household.activate(self.open_household, self.directory, family_id)
            except Exception as exc:
                _LOG.error('Household open failed (%s)', type(exc).__name__)
                raise HouseholdUnavailable from exc
            yield household
        finally:
            with self.households_lock:
                household.in_use -= 1
                household.last_request = monotonic()
                if household.runtime is None and not household.in_use:
                    self.households.pop(family_id, None)

    def service_actions(self):
        if self.retention_thread is None:
            self.retention_thread = Thread(target=self.sweep_closed_stores,daemon=True,name='beta-retention')
            self.retention_thread.start()
        with self.households_lock:
            entries = list(self.households.items())
        for family_id, household in entries:
            with self.households_lock:
                if household.can_sleep(monotonic()):
                    household.closing = True
            if household.closing:
                try:
                    if household.runtime:
                        household.runtime.close()
                finally:
                    with self.households_lock:
                        self.households.pop(family_id, None)
            elif household.runtime:
                try:
                    poll_household(household.request_lock, household.rehearsal, household.companion_recording)
                except Exception as exc:
                    # A single provider/session failure must not stop the listener for every family.
                    _LOG.error('Household poll failed (%s)', type(exc).__name__)

    def sweep_closed_stores(self):
        """A family does not have to revisit the beta for its text to expire."""
        while not self.retention_stop.is_set():
            self.sweep_closed_stores_once()
            self.retention_stop.wait(3600)

    def sweep_closed_stores_once(self):
        from .family.repository import Repository
        from .family.retention import sweep
        for directory in self.directory.iterdir():
            if self.retention_stop.is_set():
                return
            family=directory.name
            database=directory/'family.sqlite3'
            if (not re.fullmatch(r'[0-9a-f]{32}',family) or not database.is_file()
                    or database.resolve()!=database):
                continue
            with self.households_lock:
                if family in self.households:
                    continue
                # A simultaneous visit must wait for this family's sweep before
                # restoring a checkpoint. Other families continue normally.
                reserved=Household(self.friend_invite)
                reserved.in_use=1
                reserved.open_lock.acquire()
                self.households[family]=reserved
            repo=None
            try:
                repo=Repository('sqlite:///'+database.as_posix(),initialize=True)
                if repo.status(family)['consent']:
                    sweep(repo,family,live_session=lambda:False)
            except Exception as exc:
                _LOG.error('Household retention failed (%s)',type(exc).__name__)
            finally:
                try:
                    if repo is not None:
                        repo.close()
                finally:
                    with self.households_lock:
                        reserved.in_use-=1
                        if not reserved.in_use:
                            self.households.pop(family,None)
                        reserved.open_lock.release()

    def server_close(self):
        self.retention_stop.set()
        if self.retention_thread:
            self.retention_thread.join()
        # ThreadingMixIn waits for requests (including uploads) before we close their databases.
        super().server_close()
        for household in self.households.values():
            if household.runtime:
                household.runtime.close()
        self.households.clear()


class BetaHandler(Handler):
    def __init__(self, *args):
        super().__init__(*args, rehearsal=None, token=None)

    def reply(self, status, payload, *, cookie=None):
        if (status == 200 and getattr(self.server, 'account_mode', False)
                and self.path in ('/family/library', '/workbench/view', '/workbench/gallery/view')):
            payload = {**payload, 'account_mode': True}
        return super().reply(status, payload, cookie=cookie)

    def redirect(self, location):
        self.send_response(302)
        self.send_header('Location', location)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def serve_account_asset(self, path):
        filename, mime = _ACCOUNT_FILES[path]
        file = Path(__file__).resolve().parents[1] / 'web' / filename
        if not file.is_file():
            return self.reply(404, {'error': 'Account asset unavailable.'})
        body = file.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; manifest-src 'self'; "
                         "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def account_get(self):
        gateway = self.server
        access = gateway.friend_invite
        if not access.origin or self.headers.get('Host') != urlsplit(access.origin).netloc:
            return self.reply(403, {'error': 'ACCOUNT_ORIGIN'})
        path = urlsplit(self.path).path
        if path == '/healthz':
            if self.headers.get('X-Agora-Client-IP') is not None:
                return self.reply(404, {'error': 'Unavailable'})
            return self.reply(200, {'service': 'agora-account', 'status': 'up'})
        if path == '/desktop/support':
            return self.reply(200, gateway.account_support)
        if path in _ACCOUNT_FILES:
            return self.serve_account_asset(path)
        if path in _TEST_GUIDES:
            return self.reply(404, {'error': 'Unavailable'})
        if path in ('/', '/beta', '/library', '/workbench', '/workbench-gallery', '/workbench.js',
                    '/workbench.css', '/workbench-preview'):
            identity = access.session(self.headers)
            if not identity:
                if path in ('/workbench-preview', '/workbench.js', '/workbench.css'):
                    return self.reply(401, {'error': 'ACCOUNT_REQUIRED'})
                return self.redirect('/account')
            if gateway.account_operations and not gateway.account_operations.approved(identity[0]):
                if path in ('/workbench-preview', '/workbench.js', '/workbench.css'):
                    return self.reply(403, {'error': 'ACCOUNT_APPROVAL_PENDING'})
                return self.redirect('/account')
            if path in ('/', '/beta', '/library'):
                if identity[1]:
                    return self.redirect('/account')
                if self.path != BETA_PAGE:
                    return self.redirect(BETA_PAGE)
                # Onboarding must render before a family store exists.
                self.path = '/library?companion=1'
            elif path == '/workbench-gallery' and identity[1]:
                return self.redirect('/account')
            else:
                try:
                    with gateway.use(identity[0]) as household:
                        self.server = household
                        self.rehearsal = household.rehearsal
                        try:
                            return super().do_GET()
                        finally:
                            self.server = gateway
                except SetupRequired:
                    return self.redirect(BETA_PAGE)
                except HouseholdUnavailable:
                    return self.reply(503, {'error': 'Family service unavailable.'})
        return super().do_GET()

    def do_GET(self):
        if self.server.account_mode:
            return self.account_get()
        if self.path in _TEST_GUIDES:
            filename, mime = _TEST_GUIDES[self.path]
            body = (_GUIDE_DIR / filename).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path in ('/', '/beta', '/library', '/library?companion=1'):
            self.send_response(302)
            self.send_header('Location', BETA_PAGE)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if self.path in (BETA_PAGE, '/library?companion=1&pilot=1&beta=1'):
            self.path = '/library?companion=1'
        # The parent handler's GET routes are static; pilot mode hides developer schemas.
        super().do_GET()

    def do_POST(self):
        gateway = self.server
        access = gateway.friend_invite
        if (not access.same_origin(self.headers) or gateway.account_mode
                and self.headers.get('Host') != urlsplit(access.origin).netloc):
            discard_small_request_body(self)
            return self.reply(403, dict(error='Open the beta in this browser.'))
        if gateway.account_mode and self.path.startswith('/account/'):
            return self.handle_account()
        if self.path == '/beta/join' and not gateway.account_mode:
            return self.join(access)
        workbench_api = gateway.account_mode and self.path.startswith('/workbench/')
        if gateway.account_mode:
            identity = access.session(self.headers)
            if not identity:
                discard_small_request_body(self)
                return self.reply(401, {'error': 'ACCOUNT_REQUIRED', 'code': 'ACCOUNT_REQUIRED'})
            family_id, child_grant = identity
            if child_grant:
                provided = self.headers.get('X-Agora-Workbench', '')
                if (not workbench_api or self.path in _PARENT_WORKBENCH or not provided.isascii()
                        or not hmac.compare_digest(child_grant, sha256(provided.encode('ascii')).hexdigest())):
                    discard_small_request_body(self)
                    return self.reply(403, {'error': 'ACCOUNT_REQUIRED', 'code': 'ACCOUNT_REQUIRED'})
            elif self.path == '/beta/join':
                discard_small_request_body(self)
                return self.reply(200, {'accepted': True, 'account_mode': True})
        else:
            family_id = access.identify(self.headers)
        if not family_id or self.path not in _ROUTES and not workbench_api:
            discard_small_request_body(self)
            return self.reply(403 if not family_id else 404, dict(error='This request is unavailable.'))
        try:
            if self.path == '/family/setup':
                return self.configure(gateway, family_id)
            if gateway.account_operations:
                if (self.path != '/family/delete' or child_grant) and not gateway.account_operations.approved(family_id):
                    discard_small_request_body(self)
                    return self.reply(403, {'code': 'ACCOUNT_APPROVAL_PENDING'})
                if self.path in _RECOVERY_CHANGES:
                    gateway.account_operations.before_sensitive_change()
            with gateway.use(family_id) as household:
                # The handler is per request. The listening server is never rebound.
                self.server = household
                self.rehearsal = household.rehearsal
                try:
                    if self.path in ('/session/chat', '/recording/session/chat') and not self.has_consent():
                        discard_small_request_body(self)
                        return self.reply(403, dict(error='Complete family setup first.'))
                    return super().do_POST()
                finally:
                    self.server = gateway
        except SetupRequired:
            return self.before_setup()
        except HouseholdUnavailable:
            if self.path != '/family/setup':
                discard_small_request_body(self)
            return self.reply(503, dict(error='The beta is busy. Please try again shortly.'))

    def setup_language(self):
        try:
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
        except CookieError:
            return None
        value = cookies.get(SETUP_LANGUAGE)
        return value.value if value and value.value in ('en', 'ko') else None

    def onboarding_input(self):
        length = int(self.headers.get('Content-Length', '0'))
        if not 1 <= length <= 256000:
            raise ValueError('Invalid setup request size.')
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError('Expected a JSON object.')
        return data

    def before_setup(self):
        if self.path not in ('/family/library', '/family/language'):
            discard_small_request_body(self)
            return self.reply(403, dict(error='Complete family setup first.'))
        from .family.service import onboarding_library
        try:
            payload = self.onboarding_input()
            if self.path == '/family/language':
                lang = payload.get('language')
                if set(payload) != {'language'} or lang not in ('en', 'ko'):
                    raise ValueError('Choose English or Korean.')
                cookie = f'{SETUP_LANGUAGE}={lang}; Path=/; HttpOnly; Secure; SameSite=Strict'
                return self.reply(200, dict(language=lang), cookie=cookie)
            data = onboarding_library(self.setup_language() or 'en', family_voice=True,
                                      uses_recording_preferences=True)
            data['companion_recording'] = True
            return self.reply(200, data)
        except ValueError as exc:
            return self.reply(400, dict(error=str(exc)))

    def configure(self, gateway, family_id):
        from .family.service import FamilyService
        try:
            payload = self.onboarding_input()
            FamilyService.validate_setup(payload, family_voice=True, uses_recording_preferences=True)
            consent = payload['context_consent_active']
            if gateway.account_operations:
                if consent and not gateway.account_operations.approved(family_id):
                    return self.reply(403, {'code': 'ACCOUNT_APPROVAL_PENDING'})
                if not consent or gateway.stored_consent(family_id):
                    gateway.account_operations.before_sensitive_change()
            with gateway.use(family_id, allow_create=consent) as household, household.request_lock:
                family = household.runtime.service
                data = family.onboard(payload, initial_language=self.setup_language())
                if data.get('deleted') and household.workbench:
                    household.workbench.clear()
                household.release_when_idle = not consent
                household.rehearsal.refresh_context()
            clear = f'{SETUP_LANGUAGE}=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0'
            return self.reply(200, data, cookie=clear)
        except SetupRequired:
            return self.reply(200, dict(consent=False, deleted=True))
        except ValueError as exc:
            return self.reply(400, dict(error=str(exc)))

    def has_consent(self):
        family = self.rehearsal.context_service
        return family.repo.status(family.family_id)['consent']

    def handle_account(self):
        gateway = self.server
        access = gateway.friend_invite
        accounts = access.accounts
        token = access.token(self.headers)
        action = self.path.removeprefix('/account/')
        fields = {'status': set(), 'login': {'email', 'password'}, 'register': {'email', 'password'},
                  'recover': {'email', 'password', 'recovery_code'}, 'logout': set(), 'logout-all': set()}
        if gateway.account_operations:
            fields['register'].add('invite_code')
        if action not in fields:
            discard_small_request_body(self)
            return self.reply(404, {'error': 'Unavailable'})
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 1 <= size <= 4096 or self.headers.get_content_type() != 'application/json':
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict) or set(data) != fields[action]:
                raise ValueError
            if action == 'status':
                email = accounts.parent_email(token)
                body = {'account_mode': True, 'authenticated': bool(email)}
                if gateway.account_operations:
                    body['invite_required'] = True
                if email:
                    body['email'] = email
                    identity = access.session(self.headers)
                    body['family_ready'] = (not gateway.account_operations or bool(identity
                        and gateway.account_operations.approved(identity[0])))
                return self.reply(200, body)
            if action in ('logout', 'logout-all'):
                if action == 'logout-all' and not accounts.parent_email(token):
                    raise AccountError('ACCOUNT_REQUIRED', 401)
                accounts.logout(token, all_devices=action == 'logout-all')
                return self.reply(200, {'accepted': True}, cookie=access.cookie('', 0))
            address = gateway.join_address(self.client_address[0], self.headers)
            limiter = gateway.join_limit if action == 'register' else gateway.login_limit
            if not limiter.allow(address):
                raise AccountError('ACCOUNT_RATE_LIMIT', 429)
            email = data['email']
            if not isinstance(email, str):
                raise ValueError
            key = sha256(email.strip().lower().encode('utf-8')).digest()
            if not gateway.account_attempt_limit.allow(key):
                raise AccountError('ACCOUNT_RATE_LIMIT', 429)
            body = {'accepted': True}
            if action == 'register':
                if gateway.account_operations and not gateway.account_operations.invite_valid(_login_id(email), data['invite_code']):
                    raise AccountError('ACCOUNT_INVITE_REQUIRED', 403)
                token, body['recovery_code'] = accounts.register(email, data['password'], token)
                if gateway.account_operations:
                    gateway.account_operations.close_invitation(_login_id(email), data['invite_code'])
            elif action == 'recover':
                guard = gateway.account_operations.before_sensitive_change if gateway.account_operations else None
                token, body['recovery_code'] = accounts.recover(email, data['recovery_code'], data['password'], token,
                                                               before_recovery=guard)
            else:
                token = accounts.login(email, data['password'], token)
            return self.reply(200, body, cookie=access.cookie(token, accounts.parent_lifetime))
        except AccountError as exc:
            return self.reply(exc.status, {'error': str(exc), 'code': str(exc)})
        except (ValueError, TimeoutError, ConnectionError):
            return self.reply(400, {'error': 'ACCOUNT_INPUT', 'code': 'ACCOUNT_INPUT'})

    def _dispatch_post(self, body, recording, recording_request):
        # Called under this household's mutation lock, including for recording-prefixed routes.
        if self.path not in _ONBOARDING and not self.has_consent():
            return 403, dict(error='Complete family setup first.')
        return super()._dispatch_post(body, recording, recording_request)

    def join(self, access):
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 1 <= size <= 64 or self.headers.get_content_type() != 'application/json':
                raise ValueError
            if json.loads(self.rfile.read(size)) != {}:
                raise ValueError
        except (ValueError, ConnectionError, TimeoutError):
            return self.reply(400, dict(error='Reload the beta page to join.'))
        family_id = access.identify(self.headers)
        if family_id is None:
            address = self.server.join_address(self.client_address[0], self.headers)
            if not self.server.join_limit.allow(address):
                return self.reply(429, dict(error='Please try again in a minute.'))
            family_id = token_hex(16)
        return self.reply(200, dict(accepted=True), cookie=access.cookie(family_id))


def create_beta_server(bind, port, directory, *, open_household, cloudflare_tunnel=False,
                       account_mode=False, allow_local_origin=False, account_proxy_address=False,
                       account_operations=None, account_support=None):
    return BetaServer(bind, port, directory, open_household, cloudflare_tunnel,
                      account_mode=account_mode, allow_local_origin=allow_local_origin,
                      account_proxy_address=account_proxy_address, account_operations=account_operations,
                      account_support=account_support)
