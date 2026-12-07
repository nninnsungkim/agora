"""Reusable, exclusive HTTP/1.1 connections to the Responses API. No replay of requests."""
from contextlib import contextmanager
from atexit import register
import http.client
from io import BytesIO
import select
from threading import Lock
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener, getproxies, proxy_bypass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ProviderConnections:
    def __init__(self, factory=http.client.HTTPSConnection, *, max_idle=4, idle_seconds=25):
        self.factory = factory
        self.max_idle = max_idle
        self.idle_seconds = idle_seconds
        self.idle = []
        self.lock = Lock()

    def _acquire(self, timeout):
        with self.lock:
            while self.idle:
                returned, conn = self.idle.pop()
                if conn.sock is not None and monotonic() - returned < self.idle_seconds:
                    # A quiet idle peer has no bytes to read. Discard an announced close
                    # before sending. Once a POST is sent, it is never automatically retried.
                    try:
                        if not select.select([conn.sock], [], [], 0)[0]:
                            conn.timeout = timeout
                            conn.sock.settimeout(timeout)
                            return conn, True
                    except (OSError, ValueError):
                        pass
                conn.close()
        return self.factory('api.openai.com', timeout=timeout), False

    def _release(self, conn):
        with self.lock:
            if len(self.idle) < self.max_idle:
                self.idle.append((monotonic(), conn))
                return
        conn.close()

    def close(self):
        with self.lock:
            for _, conn in self.idle:
                conn.close()
            self.idle.clear()

    @contextmanager
    def open(self, request, *, timeout):
        url = urlsplit(request.full_url)
        if (url.scheme, url.netloc) != ('https', 'api.openai.com'):
            raise URLError('Unsupported provider origin')
        if getproxies().get('https') and not proxy_bypass(url.hostname):
            # Preserve system proxy routing/authentication and system certificate trust.
            with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
                yield response
            return
        conn, reused = self._acquire(timeout)
        response = None
        try:
            conn.request(request.get_method(), request.selector, request.data, dict(request.header_items()))
            response = conn.getresponse()
            response.agora_connection_reused = reused
            if not 200 <= response.status < 300:
                # Keep a bounded body for the existing error decoder. Never redirect
                # or resend a billed request.
                body = BytesIO(response.read(16385))
                if (request.get_method() == 'HEAD' and response.status in (401, 405)
                        and response.isclosed() and not response.will_close and conn.sock is not None):
                    # The app's key-free reachability probe can warm the first model call.
                    response.close()
                    self._release(conn)
                    conn = None
                raise HTTPError(request.full_url, response.status, response.reason, response.headers, body)
            yield response
            if (not response.isclosed() and not response.will_close and conn.sock is not None
                    and 'text/event-stream' in response.headers.get('Content-Type', '')):
                # The decoder returns at response.completed. Consume only a tiny,
                # prompt SSE trailer; an unfinished stream never goes back in the pool.
                deadline = monotonic() + 0.015
                remaining = 4096
                try:
                    while remaining and not response.isclosed() and monotonic() < deadline:
                        conn.sock.settimeout(max(0.001, deadline - monotonic()))
                        remaining -= len(response.read1(remaining))
                except (OSError, http.client.HTTPException):
                    return
            if (response.isclosed() and response.length in (None, 0)
                    and not response.will_close and conn.sock is not None):
                response.close()
                self._release(conn)
                conn = None
        except http.client.HTTPException as exc:
            raise URLError(exc) from None
        finally:
            if response is not None:
                response.close()
            if conn is not None:
                conn.close()


_connections = ProviderConnections()
register(_connections.close)
urlopen = _connections.open
