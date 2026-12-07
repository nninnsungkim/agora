"""Single-family access for a short HTTPS pilot."""
from http.cookies import CookieError, SimpleCookie
from secrets import compare_digest, token_urlsafe
from threading import Lock
from time import time
from urllib.parse import urlsplit


PILOT_PAGE = '/library?companion=1&pilot=1'
INVITE_COOKIE = '__Host-agora-pilot'


class FriendInvite:
    def __init__(self, lifetime_seconds):
        self.deadline = time() + lifetime_seconds
        self.secret = token_urlsafe(32)
        self.origin = None
        self.cookie = None
        self.lock = Lock()

    def set_origin(self, origin):
        url = urlsplit(origin)
        if url.scheme != 'https' or not url.hostname or origin != f'https://{url.netloc}' or url.username:
            raise ValueError('Use a single HTTPS origin for the friend pilot.')
        self.origin = origin

    def same_origin_post(self, headers):
        return bool(self.origin and time() < self.deadline and headers.get('Origin') == self.origin)

    def redeem(self, secret):
        with self.lock:
            if (time() >= self.deadline or self.cookie is not None
                    or not isinstance(secret, str) or not secret.isascii()
                    or not compare_digest(secret, self.secret)):
                return None
            self.cookie = token_urlsafe(32)
            return (f'{INVITE_COOKIE}={self.cookie}; Path=/; Secure; HttpOnly; SameSite=Strict; '
                    f'Max-Age={max(0, int(self.deadline - time()))}')

    def authorized(self, headers):
        if not self.same_origin_post(headers) or not self.cookie:
            return False
        cookies = SimpleCookie()
        try:
            cookies.load(headers.get('Cookie', ''))
        except CookieError:
            return False
        entry = cookies.get(INVITE_COOKIE)
        return bool(entry and entry.value.isascii() and compare_digest(entry.value, self.cookie))
