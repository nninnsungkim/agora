"""Serve Agora's shared browser beta from this Windows PC."""
from contextlib import ExitStack
from functools import partial
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.error import URLError


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if (ROOT / '.local' / 'prepared-encoder-python').is_dir():
    sys.path.append(str(ROOT / '.local' / 'prepared-encoder-python'))

from pilot_tunnel import public_response, tunnel
from src.beta_gateway import BETA_PAGE, create_beta_server
from src.family.beta_runtime import open_household
from src.timely_sessions import TimelySessions


def publish(origin, directory):
    url = origin + BETA_PAGE
    deadline = monotonic() + 120
    while True:
        try:
            if b'<title>Agora' not in public_response(url)[:600]:
                raise ValueError('Unexpected page at the beta URL.')
            break
        except (URLError, TimeoutError, ValueError, subprocess.SubprocessError):
            if monotonic() >= deadline:
                raise RuntimeError('The public beta did not respond over HTTPS.') from None
            sleep(2)
    tmp = directory / 'url.tmp'
    tmp.write_text(url + '\n', encoding='utf-8')
    tmp.replace(directory / 'url.txt')
    print(url, flush=True)


def main():
    for name in ('OPENAI_API_KEY', 'SONIOX_API_KEY'):
        if not os.environ.get(name):
            sys.exit(f'{name} is required on the host.')
    for filename in ('companion.js', 'companion.css', 'live-coach.js', 'live-coach.css'):
        if not (ROOT / 'web' / 'companion-dist' / filename).is_file():
            sys.exit('Build companion-web before starting the public beta.')
    directory = ROOT / '.local' / 'public-beta'
    directory.mkdir(parents=True, exist_ok=True)
    origin = os.environ.get('AGORA_BETA_ORIGIN')
    with ExitStack() as cleanup:
        feed = TimelySessions()
        cleanup.callback(feed.close)
        server = cleanup.enter_context(create_beta_server(
            '127.0.0.1', int(os.environ.get('AGORA_BETA_PORT', '8785')), directory,
            open_household=partial(open_household, timely_sessions=feed),
            cloudflare_tunnel=not bool(origin)))
        # Bind first; a second launch must not change the running service's link.
        (directory / 'url.txt').unlink(missing_ok=True)
        if not origin:
            origin = cleanup.enter_context(tunnel(server.server_port, directory))
        server.set_origin(origin)
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1})
        thread.start()
        cleanup.callback(thread.join)
        cleanup.callback(server.shutdown)
        publish(origin, directory)
        try:
            while thread.is_alive():
                thread.join(1)
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
