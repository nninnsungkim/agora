"""Run the desktop rehearsal with a private local database and zero external calls."""
import argparse
from contextlib import ExitStack, closing, contextmanager
import ipaddress
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
if sys.platform == 'darwin':
    sys.path.insert(0, str(ROOT/'runtime/vendor'))

from integrity import verify


def application_data():
    if os.name == 'nt':
        return Path(os.environ['LOCALAPPDATA'])/'AgoraRehearsal'
    return Path.home()/'Library/Application Support/Agora Rehearsal'


@contextmanager
def household_lock(directory):
    with (directory/'running.lock').open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def local_only(event, arguments):
    if event == 'socket.connect':
        address = arguments[1]
        if isinstance(address, tuple) and not ipaddress.ip_address(address[0]).is_loopback:
            raise PermissionError('External network is disabled in the Agora rehearsal.')
    elif event == 'socket.getaddrinfo' and arguments[0] not in (None,'localhost','127.0.0.1','::1'):
        raise PermissionError('External DNS is disabled in the Agora rehearsal.')


def browser_window(url, profile):
    options = ['--app='+url,'--window-size=1440,900','--user-data-dir='+str(profile),
               '--disable-background-networking','--no-first-run']
    if os.name == 'nt':
        for folder in ('ProgramFiles(x86)','ProgramFiles','LOCALAPPDATA'):
            if os.environ.get(folder):
                try:
                    base = Path(os.environ[folder])
                    edge = base/'Microsoft/Edge/Application/msedge.exe'
                    chrome = base/'Google/Chrome/Application/chrome.exe'
                    for browser in (edge,chrome):
                        if browser.is_file():
                            return subprocess.Popen([str(browser),*options],creationflags=subprocess.CREATE_NO_WINDOW)
                except OSError:
                    continue
    else:
        for base in (Path('/Applications'), Path.home()/'Applications'):
            for name in ('Microsoft Edge','Google Chrome'):
                browser=base/(name+'.app')/'Contents/MacOS'/name
                if browser.is_file():
                    return subprocess.Popen([str(browser),*options],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    raise OSError('Install Microsoft Edge or Google Chrome to open Agora.')


def serve(directory, *, launch=True, ready_file=None):
    from rehearsal import SampleCoach, SampleSpeech, SampleWorkbench
    from src.ede.guided_reasoner import GuidedReasoner
    from src.family.beta_runtime import attach_voice_companion
    from src.family.repository import Repository
    from src.family.service import FamilyService
    from src.family.workbench import Workbench
    from src.iphone_experiment import create_server

    directory.mkdir(parents=True,exist_ok=True)
    with household_lock(directory), ExitStack() as stack:
        repo=stack.enter_context(closing(Repository('sqlite:///'+(directory/'family.sqlite3').as_posix(),initialize=True)))
        coach=GuidedReasoner(enable_search=False,context_enabled=True,delivery_interval_ms=0,provider=SampleCoach())
        service=stack.enter_context(closing(FamilyService(repo,'desktop-rehearsal',reasoner=coach,
            transcribe=SampleSpeech(),family_voice=True,guided_pilot=True)))
        service.desktop_rehearsal=True
        attach_voice_companion(service)
        workbench=Workbench(service,SampleWorkbench(),max_turns=8)
        key=secrets.token_hex(16)
        server=stack.enter_context(create_server('127.0.0.1',0,key,service.rehearsal,workbench=workbench))
        url=f'http://127.0.0.1:{server.server_port}/library?companion=1#local-key={key}'
        service.worker.start()
        if ready_file:
            signal_file=ready_file.with_suffix('.partial')
            signal_file.write_text(json.dumps(dict(url=url)),encoding='utf-8')
            signal_file.replace(ready_file)
        print('Agora rehearsal is ready. Sample dialogue and responses only.',flush=True)
        browser = browser_window(url,directory/'Browser') if launch else None
        if browser:
            server.timeout = .2
            while browser.poll() is None:
                server.handle_request()
        else:
            server.serve_forever(poll_interval=.05)


def interrupt(_signal, _frame):
    raise KeyboardInterrupt


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path)
    parser.add_argument('--ready-file',type=Path)
    parser.add_argument('--server-only',action='store_true')
    parser.add_argument('--verify',action='store_true')
    args=parser.parse_args()
    manifest=verify(ROOT)
    if args.verify:
        print(manifest['target'],manifest['build'])
        return
    for key in list(os.environ):
        if key.startswith(('OPENAI_','SONIOX_','XAI_','EDE_','AGORA_','PYTHON')):
            del os.environ[key]
    sys.addaudithook(local_only)
    signal.signal(signal.SIGTERM,interrupt)
    directory=(args.data_dir or application_data()).resolve()
    try:
        serve(directory,launch=not args.server_only,ready_file=args.ready_file)
    except KeyboardInterrupt:
        pass


if __name__=='__main__':
    main()
