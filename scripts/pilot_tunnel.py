"""Loopback Windows sharing through the project's verified Cloudflare binary."""
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
CLOUDFLARED = ROOT / '.local/friend-remote-tools/cloudflared-2026.11.2.exe'
CLOUDFLARED_HASH = '555b46c85582461d189cac30d14ad05480d612613801be9f110b8ce08c5b2113'


def public_response(url):
    """Use public DNS for the smoke test if this PC's resolver filters preview domains."""
    try:
        with urlopen(url, timeout=4) as response:
            return response.read()
    except (URLError, TimeoutError):
        result = subprocess.run(['curl.exe', '--fail', '--silent', '--show-error', '--max-time', '8',
                                 '--doh-url', 'https://dns.google/dns-query', url],
                                capture_output=True, timeout=10, check=True)
        return result.stdout


@contextmanager
def tunnel(port, directory):
    if not CLOUDFLARED.is_file() or sha256(CLOUDFLARED.read_bytes()).hexdigest() != CLOUDFLARED_HASH:
        raise RuntimeError('The verified Cloudflare Tunnel binary is unavailable.')
    # Keep provider credentials and owner configuration out of the tunnel process.
    env = {name: value for name, value in os.environ.items() if name.upper() in
           {'SYSTEMROOT', 'WINDIR', 'PATH', 'TEMP', 'TMP'}}
    config = directory / 'tunnel.yml'
    config.write_text('{}\n', encoding='utf-8')
    log = directory / 'tunnel.log'
    with log.open('wb') as stream:
        process = subprocess.Popen([str(CLOUDFLARED), 'tunnel', '--config', str(config),
                                    '--no-autoupdate', '--protocol', 'http2',
                                    '--url', f'http://127.0.0.1:{port}'],
                                   env=env, stdout=stream, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        deadline = monotonic() + 40
        while monotonic() < deadline and process.poll() is None:
            message = log.read_text(encoding='utf-8', errors='replace')
            match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com', message)
            if match and 'Registered tunnel connection' in message:
                yield match[0]
                return
            sleep(.2)
        raise RuntimeError(f'Cloudflare did not connect. Details are in {log.name}.')
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=8)
