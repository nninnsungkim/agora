"""Build versioned, offline Agora desktop candidates with pinned runtimes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import plistlib
import posixpath
import runpy
import stat
import subprocess
import sys
import tarfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT=Path(__file__).resolve().parents[1]
DESKTOP=ROOT/'scripts/desktop'
sys.path.insert(0,str(DESKTOP))
from integrity import build_id, safe_name

LEGACY=runpy.run_path(str(ROOT/'scripts/build-friend-pilot.py'))
MAC_URL='https://github.com/astral-sh/python-build-standalone/releases/download/20261201/'
MAC_PYTHON={
    'macos-arm64': ('aarch64','3106ec6408d5b9ebbb759ca09a1206e5191223d571af57de5fb34fe8c30fa703'),
    'macos-x64': ('x86_64','644e71fbc22f61118444e0efaa3a20ef1d427c4ebe345916acded7f02f44d8ad'),
}
MAC_WHEELS=(
    ('https://files.pythonhosted.org/packages/b3/3f/3582293d1e185e71d19d7c731c3e2ee20ba21981c4a1115c0806c1f62120/sqlalchemy-2.0.52-py3-none-any.whl',
     '3b81b8363a919ce53453591cdb93702e6bd54ade6c4fa2f468fc053baee5ed89'),
    ('https://files.pythonhosted.org/packages/66/c0/d254544ae2b8bdd311aef000fafc02828c2771b17d994b3075620ea7cc6e/greenlet-3.5.6-cp314-cp314-macosx_11_0_universal2.whl',
     '8cddea1b8339451c2fb3388e138347b6126744f33b611bdb55b7357361cfef46'),
    LEGACY['RUNTIME'][3],
    ('https://files.pythonhosted.org/packages/1f/5b/085530961668661300de7248f9bf3ba84e98f47875f0fcc87637d024f82b/websockets-17.4-cp314-cp314-macosx_10_15_universal2.whl',
     'd0f943b53bb1d7389d72a5380078670e5fcc34a1328142148b72d20fd82031c7'),
)
APP='Agora Rehearsal.app/Contents/'


def dependencies(target):
    if target=='windows-x64':
        return LEGACY['RUNTIME']
    arch,digest=MAC_PYTHON[target]
    return ((MAC_URL+f'cpython-3.14.10%2B20261201-{arch}-apple-darwin-install_only_stripped.tar.gz',digest),*MAC_WHEELS)


def zip_entry(archive, name, data, mode=0o100644):
    safe_name(name)
    entry=ZipInfo(name,date_time=(2026,12,4,0,0,0))
    entry.create_system=3
    entry.external_attr=mode<<16
    archive.writestr(entry,data,compress_type=ZIP_DEFLATED,compresslevel=6)


def runtime_files(target, packages):
    for filename,data in packages:
        if filename.endswith('.tar.gz'):
            with tarfile.open(fileobj=BytesIO(data),mode='r:gz') as runtime:
                for item in runtime:
                    name=safe_name(item.name)
                    if item.isdir():
                        continue
                    if name.parts[0]!='python':
                        raise ValueError('Unexpected Python installation path.')
                    if item.issym():
                        link=posixpath.normpath(posixpath.join(name.parent.as_posix(),item.linkname))
                        if not link.startswith('python/'):
                            raise ValueError('Runtime link leaves the bundled installation.')
                        raw,mode=item.linkname.encode(),stat.S_IFLNK|0o777
                    elif item.isfile() or item.islnk():
                        with runtime.extractfile(item) as content:
                            raw=content.read()
                        mode=stat.S_IFREG|(0o755 if item.mode&0o111 else 0o644)
                    else:
                        raise ValueError('Unexpected Python installation member.')
                    yield 'runtime/'+'/'.join(name.parts[1:]),raw,mode
        else:
            with ZipFile(BytesIO(data)) as runtime:
                for item in runtime.infolist():
                    name=safe_name(item.filename)
                    if item.is_dir() or name.name=='python314._pth':
                        continue
                    if filename.endswith('.whl') and ('tests' in name.parts or '.data' in name.parts[0]):
                        continue
                    prefix='runtime/vendor/' if filename.endswith('.whl') else 'runtime/'
                    yield prefix+name.as_posix(),runtime.read(item),0o100644
    if target=='windows-x64':
        yield 'runtime/python314._pth',b'python314.zip\n.\nvendor\n..\n',0o100644


def app_files(target):
    patterns=(*LEGACY['APP_GLOBS'],'prompts/*.txt','content/**/*.json','content/**/*.jsonl',
              'content/catalog/works.tsv','content/catalog/editions.tsv',
              'web/companion-dist/workbench.js','web/companion-dist/workbench.css')
    files=set()
    for pattern in patterns:
        matches=list(ROOT.glob(pattern))
        if not matches:
            raise FileNotFoundError(pattern)
        files.update(path for path in matches if path.is_file() and '.test.' not in path.name)
    for path in sorted(files):
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f'Unexpected product path {path}')
        name=path.relative_to(ROOT).as_posix()
        if name=='web/library-audio.js':
            source=path.read_text(encoding='utf-8')
            marker='export class BrowserMicrophone'
            if source.count(marker)!=1:
                raise ValueError('Cannot locate the microphone export for offline replacement.')
            fixture=(DESKTOP/'sample-microphone.js').read_text(encoding='utf-8')
            raw=(source.replace(marker,'class DeviceMicrophone')+'\n'+fixture).encode()
        else:
            raw=path.read_bytes()
        yield name,raw,0o100644
    helpers=['launcher.py','rehearsal.py','integrity.py','START HERE.html']
    if target=='windows-x64':
        helpers+=['install.py','Install Agora.cmd','Start Agora.cmd']
    for name in helpers:
        yield name,(DESKTOP/name).read_bytes(),0o100644
    license_data=BytesIO()
    with ZipFile(license_data,mode='w') as licenses:
        LEGACY['browser_licenses'](licenses)
    with ZipFile(license_data) as licenses:
        for name in sorted(licenses.namelist()):
            yield name,licenses.read(name),0o100644


def build(target, output):
    specs=dependencies(target)
    LEGACY['DOWNLOADS'].mkdir(parents=True,exist_ok=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        packages=list(pool.map(LEGACY['dependency'],specs))
    path=output/('Agora-Rehearsal-'+target+'.zip')
    prefix='' if target=='windows-x64' else APP+'Resources/'
    pending=path.with_suffix('.partial')
    with ZipFile(pending,'w') as archive:
        files={}
        for source in (app_files(target),runtime_files(target,packages)):
            for name,raw,mode in source:
                if name in files:
                    raise ValueError(f'Duplicate package member {name}')
                files[name]=dict(sha256=sha256(raw).hexdigest(),symlink=stat.S_ISLNK(mode))
                zip_entry(archive,prefix+name,raw,mode)
        manifest=dict(version='0.1.0',channel='offline-rehearsal',target=target,files=files,build=build_id(files),
                      runtimes=[dict(url=url,sha256=digest) for url,digest in specs])
        zip_entry(archive,prefix+'release.json',json.dumps(manifest,sort_keys=True,indent=2).encode())
        if prefix:
            zip_entry(archive,APP+'Info.plist',plistlib.dumps(dict(CFBundleName='Agora Rehearsal',
                CFBundleIdentifier='org.agora.rehearsal',CFBundlePackageType='APPL',CFBundleExecutable='Agora',
                CFBundleShortVersionString='0.1.0',CFBundleVersion='20261204',LSMinimumSystemVersion='11.0')))
            zip_entry(archive,APP+'MacOS/Agora',(DESKTOP/'macos-launch.sh').read_bytes().replace(b'\r\n',b'\n'),0o100755)
            zip_entry(archive,'START HERE.html',(DESKTOP/'START HERE.html').read_bytes())
    pending.replace(path)
    digest=sha256(path.read_bytes()).hexdigest()
    path.with_suffix('.sha256').write_text(f'{digest}  {path.name}\n',encoding='ascii')
    print(f'{path} · {manifest["build"]} · {digest}',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target',choices=('windows-x64',*MAC_PYTHON),action='append')
    parser.add_argument('--out',type=Path,default=ROOT/'artifacts/desktop-rehearsal')
    parser.add_argument('--use-built-ui',action='store_true')
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    if not args.use_built_ui:
        web=ROOT/'companion-web'
        for mode in (None,'live-coach','workbench'):
            subprocess.run(['node','node_modules/vite/bin/vite.js','build','--logLevel','error',
                            *(['--mode',mode] if mode else [])],cwd=web,check=True)
    for target in args.target or ('windows-x64',*MAC_PYTHON):
        build(target,args.out)
