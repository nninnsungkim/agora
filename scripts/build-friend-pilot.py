"""Build the standalone Windows x64 family pilot from public, hash-pinned runtime files."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import subprocess
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS = ROOT / '.local/friend-pilot-downloads'
# CPython's hash is published on python.org/downloads/release/python-31410/.
# Wheel hashes are published by PyPI. No developer interpreter or site-packages are copied.
RUNTIME = (
    ('https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip',
     '90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159'),
    ('https://files.pythonhosted.org/packages/96/d7/8ac6ffa1e36169e762ef65bd835046abb2251b1bc17f8f6708e14ed8d31f/sqlalchemy-2.0.52-cp314-cp314-win_amd64.whl',
     'a593db51b3bae75db17a5738ad5f992244b3a03863f83c28117ee482c6a3f76d'),
    ('https://files.pythonhosted.org/packages/c9/9e/019642432e6ae283301df1361227d47610709d2dc69a38f95edef266d713/greenlet-3.5.6-cp314-cp314-win_amd64.whl',
     'f8f0bd690e1a41294ac87905e8121c81a3761ec2583c768f13467428606c8c7a'),
    ('https://files.pythonhosted.org/packages/49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl',
     '481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8'),
    ('https://files.pythonhosted.org/packages/6d/85/2496a24de80c215b55a15f037bc368a2ed0ce7ecb1e909039ff4e76395de/websockets-17.4-cp314-cp314-win_amd64.whl',
     '70293c25d79d1f084fdd665894481547575e429d2a75e8d72caec2f6b6b07af8'),
)
APP_GLOBS = ('src/*.py', 'src/ede/*.py', 'src/family/*.py', 'src/ede/*prompt.txt', 'src/ede/*-MIT.txt',
             'src/family/*prompt.txt', 'prompts/*_creation.txt', 'prompts/session_revision.txt',
             'web/*.html', 'web/*.css', 'web/*.js', 'web/*.mjs', 'web/agora-icon.svg', 'web/favicon.ico',
             'iphone-experiment/live.mjs',
             'web/fonts/*.woff2', 'web/fonts/*-OFL.txt',
             'web/companion-dist/companion.js', 'web/companion-dist/companion.css',
             'web/companion-dist/live-coach.js', 'web/companion-dist/live-coach.css',
             'content/conundrums/catalog.jsonl', 'content/conundrums/settings.json',
             'content/everyday_starters/*.json', 'content/learning_guides/creative_*.json',
             'content/learning_guides/discussion.json', 'content/learning_guides/homeschool.json')


def dependency(spec):
    url, expected = spec
    file = DOWNLOADS / url.rsplit('/', 1)[1]
    if file.is_file():
        data = file.read_bytes()
    else:
        with urlopen(url, timeout=45) as response:
            data = response.read()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f'Incorrect official checksum for {file.name}')
    if not file.is_file():
        file.write_bytes(data)
    return file.name, data


def browser_licenses(archive):
    modules = ROOT / 'companion-web/node_modules'
    queue = list(json.loads((ROOT/'companion-web/package.json').read_bytes())['dependencies'])
    included = {}
    while queue:
        name = queue.pop()
        if name in included:
            continue
        package = modules / name
        info = json.loads((package/'package.json').read_bytes())
        included[name] = {key: info.get(key) for key in ('name', 'version', 'license', 'repository')}
        queue.extend(info.get('dependencies', {}))
        for path in package.iterdir():
            if path.is_file() and path.name.upper().startswith(('LICENSE','LICENCE','COPYING','NOTICE')):
                archive.write(path, f'licenses/browser/{name}/{path.name}')
    archive.writestr('licenses/browser/packages.json', json.dumps(included, indent=2))
    archive.write(ROOT/'companion-web/src/sds/vendor/LICENSE', 'licenses/browser/figma-sds/LICENSE')


def build(output):
    # Only the developer-side build needs Node. Friend machines use checked bundles.
    subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',
                    str(ROOT/'scripts/ensure-companion-ui.ps1')], check=True)
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        packages = list(pool.map(dependency, RUNTIME))
    output.parent.mkdir(parents=True, exist_ok=True)
    pending = output.with_suffix('.partial')
    with ZipFile(pending, 'w', compression=ZIP_DEFLATED, compresslevel=6) as archive:
        paths = set()
        for pattern in APP_GLOBS:
            matches = list(ROOT.glob(pattern))
            if not matches:
                raise FileNotFoundError(pattern)
            paths.update(path for path in matches if '.test.' not in path.name)
        for path in sorted(paths):
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError(f'Unexpected product path: {path}')
            archive.write(path, path.relative_to(ROOT).as_posix())
        for name in ('Start Agora.cmd', 'START HERE.html', 'launcher.py'):
            archive.write(ROOT/'scripts/friend-pilot'/name, name)
        browser_licenses(archive)
        for filename, data in packages:
            is_python = filename.endswith('.zip')
            with ZipFile(BytesIO(data)) as package:
                for item in package.infolist():
                    name = PurePosixPath(item.filename)
                    if '..' in name.parts or name.is_absolute() or '\\' in item.filename:
                        raise ValueError(f'Unexpected runtime member {name}')
                    if item.is_dir() or name.name == 'python314._pth':
                        continue
                    if not is_python and ('tests' in name.parts or '.data' in name.parts[0]):
                        continue
                    dest = 'runtime/' if is_python else 'runtime/vendor/'
                    archive.writestr(dest + name.as_posix(), package.read(item))
        # Embedded Python ignores PYTHONPATH, user site-packages and the Windows registry.
        archive.writestr('runtime/python314._pth', 'python314.zip\n.\nvendor\n..\n')
    pending.replace(output)
    print(f'{output} ({output.stat().st_size:,} bytes)')
    print('SHA256', sha256(output.read_bytes()).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT/'artifacts/friend-pilot/Agora-Windows-x64.zip')
    build(parser.parse_args().out.resolve())
