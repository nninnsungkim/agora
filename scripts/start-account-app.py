"""Serve the installable, parent-account edition behind one stable origin."""
import argparse
from contextlib import ExitStack
from functools import partial
import os
from pathlib import Path
import signal
import socket
import sys
import importlib
import json
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for name in ('family-python', 'web-python', 'prepared-encoder-python'):
    dependencies = ROOT / '.local' / name
    if dependencies.is_dir():
        sys.path.append(str(dependencies))

from src.account_operations import AccountOperations, exclusive_store
from src.beta_gateway import create_beta_server
from src.family.beta_runtime import account_codex_runner, open_household
from src.timely_sessions import TimelySessions


def public_links():
    result = {}
    for key in ('privacy', 'support'):
        value = os.getenv(f'AGORA_ACCOUNT_{key.upper()}_URL', '')
        url = urlsplit(value)
        if (url.scheme != 'https' or not url.hostname or url.username or url.password
                or any(char.isspace() for char in value)):
            raise ValueError(f'Set AGORA_ACCOUNT_{key.upper()}_URL to the published HTTPS address.')
        result[key] = value
    if source := os.getenv('AGORA_ACCOUNT_SOURCE_URL'):
        url = urlsplit(source)
        if (url.scheme != 'https' or not url.hostname or url.username or url.password
                or any(char.isspace() for char in source)):
            raise ValueError('Set AGORA_ACCOUNT_SOURCE_URL to the HTTPS address of the corresponding source.')
        result['source'] = source
    for key, extension in (('windows', '.exe'), ('mac', '.dmg')):
        value = os.getenv(f'AGORA_ACCOUNT_{key.upper()}_INSTALLER', '')
        if value:
            parsed = urlsplit(value)
            if not (value == parsed.path and value.startswith('/downloads/') and
                    value.endswith(extension) and all(
                    part and part not in ('.','..') and part.isascii() and
                    all(char.isalnum() or char in '_-.' for char in part)
                    for part in value.removeprefix('/downloads/').split('/'))):
                raise ValueError(f'Set AGORA_ACCOUNT_{key.upper()}_INSTALLER to its release file path under /downloads/.')
            result[key] = value
    return result


def check_install():
    missing = [name for name in ('account.html', 'agora.webmanifest', 'agora-192.png', 'agora-512.png',
               *(f'companion-dist/{base}.{ext}' for base in ('account','companion','live-coach','workbench')
                 for ext in ('js','css'))) if not (ROOT / 'web' / name).is_file()]
    if missing:
        raise ValueError('The account web build is incomplete: ' + ', '.join(missing))


def check_providers():
    for name in ('OPENAI_API_KEY', 'SONIOX_API_KEY'):
        if not os.environ.get(name):
            raise ValueError(f'Set {name} on the server.')
    importlib.import_module('websockets.sync.client')
    adapter = account_codex_runner(live_providers=True)
    if adapter is None:
        raise ValueError('Set AGORA_WORKBENCH_CODEX to the Codex executable on the server.')
    # Initialize the local app-server protocol and verify tool isolation. This
    # does not create a thread, send a prompt or access either provider.
    try:
        adapter.connect()
    finally:
        adapter.close()


def hosted_budget_limits():
    keys = ('AGORA_FREE_FAMILY_DAY_CENTS', 'AGORA_FREE_SERVICE_DAY_CENTS', 'AGORA_CODEX_TURN_HOLD_CENTS')
    family, service, codex = (int(os.getenv(key, default))*10_000 for key, default in zip(keys, ('150','2000','20')))
    if not 0 < codex <= family <= service:
        raise ValueError('Set positive hosted cost holds with Codex turn <= family day <= service day.')
    return family, service, codex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--local', action='store_true', help='Use this PC only at http://localhost:PORT.')
    mode.add_argument('--origin', help='Permanent HTTPS origin served by a local reverse proxy.')
    parser.add_argument('--port', type=int)
    parser.add_argument('--account-proxy-address', action='store_true',
                        help='Use the client address overwritten by the dedicated loopback proxy.')
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--offline', action='store_true', help='Disable providers for an isolated rehearsal.')
    parser.add_argument('--check', action='store_true', help='Check host dependencies without starting a server.')
    args = parser.parse_args()
    if args.port is None:
        args.port = 18076 if args.local else 8796
    if not 1 <= args.port <= 65535:
        parser.error('Choose a valid local port.')
    if args.local and args.account_proxy_address:
        parser.error('Local mode connects directly to the gateway.')
    os.environ.setdefault('AGORA_WORKBENCH_MODEL', 'gpt-6.2-sol')
    check_install()
    if args.check:
        check_providers()
        print('Account UI, server provider configuration and isolated Codex handshake verified. No model turn sent.')
        return
    origin = f'http://localhost:{args.port}' if args.local else (args.origin or os.getenv('AGORA_ACCOUNT_ORIGIN'))
    data_dir = args.data_dir or os.getenv('AGORA_ACCOUNT_DATA')
    if not origin or (not args.local and not data_dir):
        parser.error('Supply --origin and persistent --data-dir for hosting, or use --local for this PC.')
    directory = Path(data_dir or ROOT / '.local' / 'desktop-accounts').resolve()
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex(('127.0.0.1', args.port)) == 0:
            parser.error(f'Port {args.port} already belongs to another server.')
    operations = None
    hosted_limits = None
    links = {}
    if not args.local:
        operations_file = os.getenv('AGORA_ACCOUNT_OPERATIONS_DB')
        if not operations_file:
            parser.error('Set AGORA_ACCOUNT_OPERATIONS_DB outside the account data directory.')
        links = public_links()
        operations = AccountOperations(operations_file, directory)
        hosted_limits = hosted_budget_limits()
    with exclusive_store(directory), ExitStack() as cleanup:
        restored = directory / 'restored-generation.json'
        if restored.exists():
            if not operations or json.loads(restored.read_bytes()) != operations.generation():
                raise ValueError('The restored data no longer matches the recovery journal.')
            restored.unlink()
        feed = TimelySessions(fetch=lambda: []) if args.offline else TimelySessions()
        cleanup.callback(feed.close)
        server = cleanup.enter_context(create_beta_server('127.0.0.1', args.port, directory,
            open_household=partial(open_household, timely_sessions=feed, account_workbench=True,
                                   live_providers=not args.offline, hosted_limits=hosted_limits),
            account_mode=True, allow_local_origin=args.local, account_proxy_address=args.account_proxy_address,
            account_operations=operations, account_support=links))
        server.set_origin(origin)
        print(f'Agora is ready at {origin}/account', flush=True)
        server.serve_forever(poll_interval=0.15)


if __name__ == '__main__':
    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(str(error))
