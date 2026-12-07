"""Bounded cleanup before rejecting small HTTP requests without processing them."""


def discard_small_request_body(handler):
    try:
        size = int(handler.headers.get('Content-Length', '0'))
    except ValueError:
        return
    if not 0 < size <= 32768:
        return
    previous_timeout = handler.connection.gettimeout()
    body = bytearray()
    try:
        handler.connection.settimeout(.25)
        body.extend(handler.rfile.read(size))
    except (OSError, TimeoutError):
        pass
    finally:
        body[:] = b'\0' * len(body)
        body.clear()
        handler.connection.settimeout(previous_timeout)
