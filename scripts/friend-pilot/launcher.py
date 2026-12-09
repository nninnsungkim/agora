"""Start the packaged Windows single-family pilot in the current console."""
from getpass import getpass
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from secrets import token_hex
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


def account_status(entry):
    name, label, model, url = entry
    request = Request(url)
    # urllib does not forward unredirected headers to another URL.
    request.add_unredirected_header('Authorization', 'Bearer ' + os.environ[name])
    try:
        with urlopen(request, timeout=4) as response:
            data = json.load(response)
        available = data.get('id') == model if label == 'OpenAI' else any(
            item.get('id') == model for item in data.get('models', []))
        return 'READY' if available else 'MODEL_NOT_LISTED'
    except HTTPError as error:
        with error:
            return 'KEY_REJECTED' if error.code == 401 else 'MODEL_NOT_LISTED' if error.code == 404 else 'UNCONFIRMED'
    except (URLError, OSError, ValueError, TypeError, AttributeError):
        return 'UNCONFIRMED'


def open_window(url):
    # Do not pass the backend credentials on to the browser process.
    environment = {name: value for name, value in os.environ.items()
                   if name not in ('OPENAI_API_KEY', 'SONIOX_API_KEY', 'AGORA_EXPERIMENT_TOKEN')}
    for location in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
        if os.environ.get(location):
            edge = Path(os.environ[location]) / 'Microsoft/Edge/Application/msedge.exe'
            if edge.is_file():
                subprocess.Popen([str(edge), '--app=' + url, '--window-size=1440,900'], env=environment)
                return
    handler = Path(os.environ['SystemRoot']) / 'System32/rundll32.exe'
    subprocess.Popen([str(handler), 'url.dll,FileProtocolHandler', url], env=environment)


def start(open_app=open_window):
    from src.family.__main__ import main as serve
    from src.soniox_live import SETTINGS

    print('Agora | Family pilot\n')
    print('Live sessions use your OpenAI and Soniox accounts and can incur charges.')
    print('For English or Korean setup instructions, open START HERE.html.')
    for name, label in [('OPENAI_API_KEY', 'OpenAI'), ('SONIOX_API_KEY', 'Soniox')]:
        if not os.environ.get(name):
            value = getpass(f'{label} API key (hidden; Enter to cancel): ').strip()
            if not value:
                return 0
            os.environ[name] = value
    model = os.environ.get('EDE_MODEL') or 'gpt-6.1-terra'
    services = [('OPENAI_API_KEY', 'OpenAI', model,
                 'https://api.openai.com/v1/models/' + quote(model, safe='')),
                ('SONIOX_API_KEY', 'Soniox', SETTINGS['model'], 'https://api.soniox.com/v1/models')]
    print('Checking access to the models. No conversation or audio is sent.', flush=True)
    with ThreadPoolExecutor(max_workers=2) as checks:
        for entry, status in zip(services, checks.map(account_status, services)):
            name, label, model, _ = entry
            if status == 'KEY_REJECTED':
                print(f'{label} rejected the key.')
                replacement = getpass(f'Paste another {label} key (Enter to exit): ').strip()
                if not replacement:
                    return 0
                os.environ[name] = replacement
                status = account_status(entry)
                if status == 'KEY_REJECTED':
                    print(f'{label} rejected the replacement key. Check its project and reopen Agora.')
                    return 1
            if status == 'READY':
                print(f'{label}: {model} is available. Account balance is checked by the provider when you use it.')
            elif status == 'MODEL_NOT_LISTED':
                print(f'{label}: your account did not list {model}. Check access before starting a live session.')
            else:
                print(f'{label}: model access could not be checked. You can open your plans and check again before recording.')
    key = token_hex(24)
    os.environ['AGORA_EXPERIMENT_TOKEN'] = key
    family = Path(os.environ['LOCALAPPDATA']) / 'LittleAgora' / 'FriendPilot'
    vault = family / 'Vault'
    (vault / 'Inbox').mkdir(parents=True, exist_ok=True)
    print(f'Family records: {family}')
    print('Keep this window open. Press Ctrl+C here after you finish.')
    arguments = ['little-agora', '--family-voice', '--speech', 'soniox', '--models', 'openai',
                 '--allow-paid-api', '--family-id', 'local-voice-family', '--port', '8794',
                 '--init-test-sqlite', str(family / 'family.sqlite3'),
                 '--obsidian-vault', str(vault), '--obsidian-child-id', 'local-voice-child']
    previous_args = sys.argv
    try:
        sys.argv = arguments
        serve(on_ready=lambda port: open_app(f'http://127.0.0.1:{port}/library?companion=1#local-key={key}'))
    finally:
        sys.argv = previous_args
    return 0


if __name__ == '__main__':
    try:
        sys.exit(start())
    except (KeyboardInterrupt, EOFError):
        sys.exit(0)
    except OSError as error:
        if getattr(error, 'winerror', None) == 10048:
            print('Another copy is using port 8794. Return to that window, or close it and try again.')
        else:
            print(f'Could not start Agora: {error}')
        sys.exit(1)
