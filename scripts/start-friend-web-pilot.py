"""Host one invited family from this Windows PC with the existing billing accounts."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
from secrets import token_hex
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import URLError


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if (ROOT / '.local' / 'prepared-encoder-python').is_dir():
    sys.path.append(str(ROOT / '.local' / 'prepared-encoder-python'))
from src.family.__main__ import main as serve
from src.friend_invite import FriendInvite, PILOT_PAGE


sys.path.insert(0, str(ROOT / 'scripts'))
from pilot_tunnel import public_response, tunnel


PROVIDER_KEYS = ('OPENAI_API_KEY', 'SONIOX_API_KEY')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hours', type=int, choices=range(1, 49), default=48)
    options = parser.parse_args()
    for name in PROVIDER_KEYS:
        if not os.environ.get(name):
            parser.error(f'{name} must already be set on this PC.')
    os.environ['AGORA_EXPERIMENT_TOKEN'] = token_hex(32)
    data = ROOT / '.local/friend-web-pilots' / token_hex(10)
    data.mkdir(parents=True)
    invite = FriendInvite(options.hours * 3600)
    sys.argv = [sys.argv[0], '--port', '0', '--family-id', 'invited-family', '--family-voice',
                '--init-test-sqlite', str(data/'family.sqlite3'),
                '--models', 'openai', '--speech', 'soniox', '--allow-paid-api']
    from contextlib import ExitStack
    from threading import Thread

    with ExitStack() as resources:
        def ready(port):
            origin = resources.enter_context(tunnel(port, data))
            invite.set_origin(origin)
            url = origin + PILOT_PAGE + '#invite=' + invite.secret
            (data/'pending-invite.txt').write_text(url+'\n', encoding='utf-8')

            def verify_and_publish():
                # The backend starts serving when this callback returns.
                deadline = monotonic() + 120
                while monotonic() < deadline:
                    try:
                        if b'<title>Agora' not in public_response(origin + PILOT_PAGE)[:600]:
                            raise ValueError('Wrong page returned by the tunnel.')
                        (data/'invite.txt').write_text(url+'\n', encoding='utf-8')
                        (data/'pending-invite.txt').unlink(missing_ok=True)
                        expires = datetime.fromtimestamp(invite.deadline, timezone.utc).isoformat(timespec='minutes')
                        print(f'Friend invitation ({expires} UTC):\n{url}', flush=True)
                        return
                    except (URLError, TimeoutError, ValueError, subprocess.SubprocessError):
                        sleep(3)
                print('Could not confirm the public HTTPS page.', file=sys.stderr, flush=True)

            Thread(target=verify_and_publish, daemon=True).start()

        serve(on_ready=ready, friend_invite=invite)


if __name__ == '__main__':
    main()
