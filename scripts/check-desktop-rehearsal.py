"""Verify a desktop ZIP. On its native OS, install and exercise the packaged app in Edge."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import plistlib
import posixpath
import stat
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'scripts/desktop')]
from integrity import build_id, safe_name


def structural(path):
    checksum=path.with_suffix('.sha256').read_text(encoding='ascii').split()[0]
    if sha256(path.read_bytes()).hexdigest()!=checksum:
        raise ValueError('The ZIP checksum does not match.')
    with ZipFile(path) as zip_file:
        names=zip_file.namelist()
        if len(set(names))!=len(names) or zip_file.testzip():
            raise ValueError('Invalid archive members.')
        for name in names:
            safe_name(name)
        manifest_name,=[name for name in names if name.endswith('release.json')]
        manifest=json.loads(zip_file.read(manifest_name))
        prefix=manifest_name.removesuffix('release.json')
        assert manifest['channel']=='offline-rehearsal' and build_id(manifest['files'])==manifest['build']
        assert {name.removeprefix(prefix) for name in names if name.startswith(prefix)} == set(manifest['files'])|{'release.json'}
        for name,receipt in manifest['files'].items():
            data=zip_file.read(prefix+name)
            assert sha256(data).hexdigest()==receipt['sha256'],name
            parts=Path(name).parts
            assert not any(value in ('.local','.git','Vault','reports','evaluations','node_modules') for value in parts)
            public_roots = 'runtime/lib/python3.14/site-packages/pip/_vendor/certifi/cacert.pem'
            assert name==public_roots or not name.endswith(('.sqlite','.sqlite3','.env','.pem','.key','.wav')),name
            item=zip_file.getinfo(prefix+name)
            assert stat.S_ISLNK(item.external_attr>>16)==receipt['symlink']
            if receipt['symlink']:
                destination=posixpath.normpath(posixpath.join(posixpath.dirname(name),data.decode()))
                assert destination.startswith('runtime/') and (
                    destination in manifest['files'] or any(p.startswith(destination+'/') for p in manifest['files']))
        required = ('web/companion-dist/workbench.js', 'content/catalog/works.tsv', 'content/catalog/editions.tsv')
        assert all(name in manifest['files'] for name in required)
        mic=zip_file.read(prefix+'web/library-audio.js')
        assert mic.count(b'export class BrowserMicrophone')==1 and b'fixture: true' in mic
        if prefix:
            plist=plistlib.loads(zip_file.read(prefix.replace('Resources/','Info.plist')))
            assert plist['CFBundleExecutable']=='Agora'
            assert zip_file.getinfo(prefix.replace('Resources/','MacOS/Agora')).external_attr>>16 & 0o111
            binary=zip_file.read(prefix+'runtime/bin/python3.14')
            assert binary[:4]==b'\xcf\xfa\xed\xfe'
            arch=int.from_bytes(binary[4:8],'little')
            assert arch==({'macos-arm64':0x0100000c,'macos-x64':0x01000007}[manifest['target']])
    return dict(target=manifest['target'],build=manifest['build'],archive_sha256=checksum,
                files=len(manifest['files']),structure='PASS')


def install(artifact, tmp, target):
    extract=tmp/'Extracted candidate'
    extract.mkdir()
    if target=='windows-x64':
        with ZipFile(artifact) as archive:
            archive.extractall(extract)
        output=subprocess.check_output([str(extract/'runtime/python.exe'),'-I','-B',str(extract/'install.py'),
            '--root',str(tmp/'Programs'),'--no-shortcut'],text=True,timeout=300,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        root=Path(output.strip())
        assert root.is_dir() and root.parent==tmp/'Programs'
        return root,root/'runtime/python.exe'
    subprocess.run(['/usr/bin/ditto','-x','-k',str(artifact),str(extract)],check=True,timeout=45)
    root=extract/'Agora Rehearsal.app/Contents/Resources'
    return root,root/'runtime/bin/python3.14'


@contextmanager
def server(root, executable, data, log):
    ready=data.parent/'ready.json'
    ready.unlink(missing_ok=True)
    args=[str(executable),'-I','-B',str(root/'launcher.py'),'--server-only','--data-dir',str(data),'--ready-file',str(ready)]
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    with log.open('w+b') as trace, subprocess.Popen(args,cwd=data.parent,stdout=trace,stderr=trace,creationflags=flags,
            env=dict(os.environ,OPENAI_API_KEY='unused-smoke',SONIOX_API_KEY='unused-smoke')) as proc:
        try:
            deadline=monotonic()+65
            while not ready.exists() and proc.poll() is None and monotonic()<deadline:
                sleep(.1)
            if not ready.exists():
                trace.seek(0)
                raise RuntimeError(trace.read().decode(errors='replace'))
            url=json.loads(ready.read_text(encoding='utf-8'))['url']
            yield url
        except Exception:
            trace.seek(0)
            print(trace.read().decode(errors='replace'),file=sys.stderr)
            raise
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            ready.unlink(missing_ok=True)


def request(url, path, body=None, *, key=True, grant=None):
    parts=urlsplit(url)
    headers={'Content-Type':'application/json'}
    if key:
        headers['X-Agora-Key']=parse_qs(parts.fragment)['local-key'][0]
    if grant:
        headers['X-Agora-Workbench']=grant
    if path.startswith('/workbench-preview?'):
        headers['Sec-Fetch-Dest']='iframe'
    call=Request(f'{parts.scheme}://{parts.netloc}{path}',headers=headers,
                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urlopen(call,timeout=5) as response:
            return response.status,response.read()
    except HTTPError as response:
        with response:
            return response.code,response.read()


def page_for(browser, url, width):
    page=browser.new_page(viewport=dict(width=width,height=850))
    page.set_default_timeout(12000)
    origin=url.split('/library',1)[0]
    page.route('**/*',lambda route:route.continue_() if route.request.url.startswith(origin+'/') else route.abort())
    page.add_init_script("""navigator.mediaDevices.getUserMedia=async()=>{
        window.__micAttempted=true; throw new Error('The desktop rehearsal must not open a microphone');
    }""")
    page.on('response', lambda response: print(f'{response.status} {urlsplit(response.url).path}', file=sys.stderr)
            if response.status >= 400 and urlsplit(response.url).hostname == '127.0.0.1' else None)
    page.goto(url)
    return page


def work(page):
    with page.context.expect_page() as result:
        page.get_by_role('button',name='Open workbench',exact=True).click()
    return result.value


def make(page, words):
    page.get_by_role('textbox',name='What would you like to make?').fill(words)
    page.get_by_role('button',name='Send',exact=True).click()


def play(page, title, button, result, *, keyboard=True):
    from playwright.sync_api import expect
    frame=page.frame_locator(f'iframe[title="{title}"]')
    control=frame.get_by_role('button',name=button)
    expect(control).to_be_visible(timeout=14000)
    if keyboard:
        control.press('Space')
    else:
        control.click()
    expect(frame.locator('#result')).to_have_text(result)


def native(artifact, report):
    from playwright.sync_api import expect,sync_playwright
    from tests.ui_onboarding import open_details

    with TemporaryDirectory(prefix='Agora installed ') as box,sync_playwright() as playwright:
        tmp=Path(box)
        root,executable=install(artifact,tmp,report['target'])
        print('Installed into a clean test profile.',file=sys.stderr,flush=True)
        data=tmp/'Separate family data'
        for launch in (1,2):
            with server(root,executable,data,tmp/'server.log') as url, closing(
                    playwright.chromium.launch(channel='msedge',headless=True)) as browser:
                page=page_for(browser,url,1440 if launch==1 else 420)
                code,payload=request(url,'/family/library',{})
                assert code==200 and json.loads(payload)['desktop_rehearsal'],(code,payload)
                expect(page.locator('#desktop-rehearsal')).to_be_visible()
                if launch==1:
                    flow=page.locator('#onboarding-flow')
                    expect(flow.get_by_role('heading')).to_be_visible()
                    workbench_setup=flow.get_by_role('heading',name='Set up a workbench').is_visible()
                    if not workbench_setup:  # Support previously distributed rehearsal ZIPs.
                        flow.locator('button[name="onboarding-age"][value="skip"]').click()
                        flow.locator('button[name="onboarding-interest"][value="skip"]').click()
                        flow.locator('.agora-onboarding-names summary').click()
                        flow.locator('input[name="onboarding-parent"]').fill('Casey')
                    flow.locator('input[name="onboarding-child"]').fill('Maya')
                    flow.get_by_role('checkbox').check()
                    with page.expect_response('**/family/setup') as setup:
                        flow.locator('button[type="submit"]').click()
                    assert setup.value.ok, setup.value.text()
                    if workbench_setup:
                        notes=page.locator('#workbench-onboarding')
                        notes.get_by_role('button',name='Save for later').click()
                        expect(notes).not_to_be_visible()
                    expect(page.locator('#workbench-open')).to_be_visible()
                    print('English onboarding and workbench entry verified.',file=sys.stderr,flush=True)
                    child=work(page)
                    make(child,'Build rain keys.')
                    play(child,'Rain keys','Play rain','440 Hz')
                    child.get_by_role('button',name='Add to gallery',exact=True).click()
                    expect(child.get_by_role('button',name='Edit gallery details')).to_be_visible()
                    with child.expect_response('**/workbench/chat/new'):
                        child.get_by_role('button',name='New project',exact=True).click()
                    expect(child.get_by_role('textbox',name='What would you like to make?')).to_have_value('')
                    make(child,'Build a bridge counter.')
                    play(child,'Bridge counter','Count','8')
                    assert request(url,'/family/library',{},key=False)[0] in (401,403)
                    report['installed_onboarding_two_projects']='PASS'
                    print('Two sample projects created and played.',file=sys.stderr,flush=True)
                else:
                    child=work(page)
                    child.get_by_role('button',name='Build rain keys.',exact=True).click()
                    expect(child.get_by_text('Build rain keys.',exact=True).last).to_be_visible()
                    child.get_by_role('button',name='Project',exact=True).click()
                    play(child,'Rain keys','Play rain','440 Hz')
                    child.get_by_role('button',name='Conversation',exact=True).click()
                    next_try='I want to try the rain sounds again tomorrow. Can the window make the first note quieter?'
                    make(child,next_try)
                    expect(child.get_by_text(next_try,exact=True).last).to_be_visible()
                    child.get_by_role('button',name='Project',exact=True).click()
                    play(child,'Rain keys','Play rain','220 Hz')
                    assert child.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
                    grant=child.evaluate("sessionStorage.getItem('agora.local.workbench')")
                    _,state=request(url,'/workbench/view',{},key=False,grant=grant)
                    restored=json.loads(state)
                    original=restored['gallery'][0]['preview_id']
                    assert restored['working']['id']!=original
                    assert request(url,'/workbench/history/delete',{'project_id':restored['project_id']},key=False,grant=grant)[0]==403
                    print('Restart, saved and working editions, and child permissions verified.',file=sys.stderr,flush=True)
                    page.bring_to_front()
                    page.locator('#family-language').select_option('ko')
                    expect(page.locator('#desktop-rehearsal')).to_contain_text('연습 모드')
                    _,recommendation=request(url,'/session-ideas/recommend',{'child_id':page.locator('#workbench-child').input_value()})
                    rows=json.loads(recommendation).get('rows',())
                    project_cards=[(row['id'],item['title']) for row in rows for item in row['items']
                                   if item['catalog_id'].startswith(('work_','return_'))]
                    assert project_cards==[('continue','Rain keys')],project_cards
                    idea=page.locator('.agora-feed-row[data-row-id="continue"] [data-action="choose-session"]').filter(has_text='Rain keys')
                    idea.click()
                    page.locator('[data-action="use-original"]').click()
                    page.get_by_role('button',name='아이가 작업실에 쓴 말').click()
                    page.get_by_role('button',name='당시 작품 열기').click()
                    play(page,'Rain keys','Play rain','440 Hz',keyboard=False)
                    print('Korean family plan and linked original work verified.',file=sys.stderr,flush=True)
                    start=page.locator('.agora-plan-actions button[data-variant="primary"]')
                    assert start.count()==1, page.locator('.agora-plan-detail').inner_text(timeout=2000)
                    expect(start).to_have_text('함께 시작')
                    if not start.is_visible():
                        print(start.evaluate("""button=>{
                          const ancestors=[];
                          for(let node=button;node;node=node.parentElement){
                            const style=getComputedStyle(node);
                            const box=node.getBoundingClientRect();
                            ancestors.push([node.tagName,node.id,typeof node.className==='string' ? node.className.split(' ').slice(0,3) : [],node.hidden,style.display,style.visibility,box.width,box.height]);
                          }
                          return ancestors;
                        }"""),file=sys.stderr,flush=True)
                    start.click()
                    page.locator('#recording-assent').check()
                    page.locator('#recording-coach').check()
                    open_details(page.locator('#recording-extras'))
                    page.locator('#recording-review').check()
                    page.locator('#start-recording').click()
                    print('Korean sample session started.',file=sys.stderr,flush=True)
                    expect(page.locator('#turns')).to_contain_text('처음 소리가 작으면 더 빗소리 같아.',timeout=16000)
                    print('Korean sample transcript verified.',file=sys.stderr,flush=True)
                    expect(page.locator('#coaching')).to_contain_text('어느 쪽이 창문 가까이',timeout=16000)
                    page.locator('#end').click()
                    expect(page.locator('#session-review-content')).to_contain_text('창문을 열고 닫았을 때',timeout=16000)
                    assert not page.evaluate('window.__micAttempted')
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
                    with page.context.expect_page() as opened:
                        page.get_by_role('button',name='가족 작품집',exact=True).click()
                    gallery=opened.value
                    gallery.get_by_role('button',name='작품 기록',exact=True).click()
                    gallery.get_by_role('button',name='Rain keys · Maya',exact=True).click()
                    gallery.once('dialog',lambda dialog:dialog.accept())
                    gallery.get_by_role('button',name='작품 삭제',exact=True).click()
                    expect(gallery.get_by_role('button',name='Rain keys · Maya',exact=True)).to_have_count(0)
                    _,view=request(url,'/workbench/view',{},key=False,grant=grant)
                    remaining=json.loads(view)
                    assert remaining['remaining']==restored['remaining'] and len(remaining['projects'])==1
                    assert request(url,'/workbench/preview/open',dict(preview_id=original),key=False,grant=grant)[0]==400
                    child.bring_to_front()
                    expect(child.get_by_text(next_try,exact=True)).to_have_count(0)
                    assert request(url,'/family/setup',dict(context_consent_active=False))[0]==200
                    assert request(url,'/workbench/view',{},key=False,grant=grant)[0]==403
                    report.update(restart_saved_edition='PASS', family_session_and_review='PASS',
                                  parent_delete_and_withdrawal='PASS', app_microphone_calls=0, outside_provider_calls=0)
            if launch==1:
                with closing(sqlite3.connect(data/'family.sqlite3')) as connection:
                    aged=(datetime.now(timezone.utc)-timedelta(days=32)).isoformat()
                    connection.execute('UPDATE fc_workbench_turns SET created_at=?',(aged,))
                    connection.commit()
                report['reopened_project_age_days']=32
        assert not any(p.suffix in ('.wav','.mp3','.pcm','.webm') for p in data.rglob('*'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package',type=Path)
    parser.add_argument('--native',action='store_true')
    args=parser.parse_args()
    result=structural(args.package.resolve())
    if args.native:
        os_name={'Windows':'windows','Darwin':'macos'}.get(platform.system())
        arch='arm64' if platform.machine().lower() in ('aarch64','arm64') else 'x64'
        if result['target']!=f'{os_name}-{arch}':
            parser.error('Native verification requires the operating system and chip named in the ZIP.')
        native(args.package.resolve(),result)
    print(json.dumps(result,ensure_ascii=False,indent=2))
