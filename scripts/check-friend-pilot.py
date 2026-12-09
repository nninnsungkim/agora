"""Exercise the actual isolated interpreter, bundled assets and local family server from an extracted ZIP."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]


def check(artifact):
    with TemporaryDirectory(prefix='Agora friend ') as temporary:
        temp = Path(temporary)
        client = temp/'Family pilot'
        with ZipFile(artifact) as archive:
            names = archive.namelist()
            assert len(names) == len(set(names))
            for name in names:
                assert not any(part in ('.local','.git','reports','evaluations','tests','node_modules','Vault')
                               for part in Path(name).parts)
                assert not name.lower().endswith(('.db','.sqlite','.sqlite3','.env','.wav','.mp3','.webm','.pem','.key'))
            archive.extractall(client)
        marker = temp/'ready.json'
        smoke = temp/'client-check.py'
        smoke.write_text("""
import ipaddress, json, os, sys
from pathlib import Path
root = Path.cwd().resolve()
assert sys.flags.isolated and all(Path(p).is_relative_to(root) for p in sys.path)
def fence(event, args):
    if event == 'socket.connect' and not ipaddress.ip_address(args[1][0]).is_loopback:
        raise OSError('External network forbidden in this check')
    if event == 'socket.getaddrinfo' and args[0] not in (None,'localhost','127.0.0.1','::1'):
        raise OSError('External DNS forbidden in this check')
sys.addaudithook(fence)
import sqlalchemy, websockets.sync.client, greenlet, launcher
from src.iphone_experiment import WEB
assert WEB.resolve() == root/'web'
def ready(url):
    target=Path(sys.argv_marker)
    staging=target.with_suffix('.tmp')
    staging.write_text(json.dumps(dict(url=url, python=sys.version.split()[0])), encoding='utf-8')
    staging.replace(target)
sys.argv_marker=sys.argv[1]
launcher.start(open_app=ready)
""",encoding='utf-8')
        environ = {key:val for key,val in os.environ.items()
                   if not key.startswith(('AGORA_','EDE_','PYTHON','OPENAI_','SONIOX_','XAI_'))}
        environ.update(OPENAI_API_KEY='fixture-offline',SONIOX_API_KEY='fixture-offline',
                       LOCALAPPDATA=str(temp/'Guest profile'))
        for attempt in (1,2):
            marker.unlink(missing_ok=True)
            proc = subprocess.Popen([str(client/'runtime/python.exe'),'-I','-B',str(smoke),str(marker)],
                                    cwd=client,env=environ,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                until=monotonic()+25
                while not marker.exists() and proc.poll() is None and monotonic()<until:
                    sleep(.1)
                if not marker.exists():
                    detail=proc.stdout.read().decode(errors='replace') if proc.poll() is not None else 'timeout'
                    raise RuntimeError('Portable launcher did not become ready: '+detail)
                ready=json.loads(marker.read_bytes())
                link=urlsplit(ready['url'])
                assert link.hostname=='127.0.0.1' and link.path=='/library' and link.query=='companion=1'
                base=f'{link.scheme}://{link.netloc}'
                key=parse_qs(link.fragment)['local-key'][0]

                def post(path, data, token=key):
                    req=Request(base+path, data=json.dumps(data).encode(),
                                headers={'Content-Type':'application/json','X-Agora-Key':token})
                    with urlopen(req, timeout=5) as response:
                        return json.load(response)

                info=post('/family/library',{})
                assert info['family_voice'] and info['companion_pilot']
                if attempt == 1:
                    assert info['language']=='en' and not info['consent'] and not info['sources']
                    try:
                        post('/family/library',{},token='wrong')
                    except HTTPError as error:
                        assert error.code in (401,403)
                    else:
                        raise AssertionError('Unexpected access with the wrong token')
                    post('/family/setup',dict(context_consent_active=True,parent_name='Pilot Adult',child_name='Pilot Child'))
                else:
                    assert info['consent'] and {p['name'] for p in info['people']}=={'Pilot Adult','Pilot Child'}
                for asset in ('/library?companion=1','/companion.js','/companion.css','/live.mjs',
                              '/live-coach.js','/live-coach.css','/library-audio.js'):
                    with urlopen(base+asset,timeout=4) as response:
                        assert response.status == 200 and len(response.read())>300
                print('Portable launch',attempt,'Python',ready['python'],'onboarding and built UI verified')
            finally:
                proc.terminate()
                proc.wait(timeout=10)
                proc.stdout.close()


if __name__ == '__main__':
    check(Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'artifacts/friend-pilot/Little-Agora-Windows-x64.zip')
