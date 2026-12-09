"""Build the key-free operator distribution for the hosted desktop app."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
PILOT = runpy.run_path(str(ROOT / 'scripts/build-friend-pilot.py'))


def build(destination):
    patterns = (*PILOT['APP_GLOBS'], 'src/*prompt.txt', 'prompts/*.txt',
                'content/**/*.json', 'content/**/*.jsonl', 'content/catalog/*.tsv',
                'web/companion-dist/account.*', 'web/companion-dist/workbench.*',
                'web/agora-*.png', 'web/agora.webmanifest', 'deploy/accounts/*',
                'migrations/**/*.py', 'migrations/script.py.mako', 'alembic.ini',
                'requirements-family.txt', 'requirements-voice.txt', 'scripts/start-account-app.py',
                'scripts/account-ops.py', 'content/catalog/README.md', 'content/conundrums/README.md',
                'scripts/check-release-catalog.py', 'desktop/README.md')
    entries = {path for pattern in patterns for path in ROOT.glob(pattern)
               if path.is_file() and '.test.' not in path.name and '__pycache__' not in path.parts}
    required = {'web/account.html', 'web/agora-192.png', 'web/agora-512.png',
                'web/companion-dist/account.js', 'web/companion-dist/account.css',
                'web/companion-dist/workbench.js', 'web/companion-dist/workbench.css',
                'deploy/accounts/README.md', 'scripts/start-account-app.py', 'scripts/account-ops.py'}
    names = {path.relative_to(ROOT).as_posix() for path in entries}
    if missing := required - names:
        raise ValueError('Incomplete account release: ' + ', '.join(sorted(missing)))
    destination.parent.mkdir(parents=True, exist_ok=True)
    pending = destination.with_suffix('.partial')
    with ZipFile(pending, 'w', compression=ZIP_DEFLATED) as archive:
        for path in sorted(entries):
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError('Unexpected release file.')
            archive.write(path, path.relative_to(ROOT).as_posix())
        PILOT['browser_licenses'](archive)
    pending.replace(destination)
    digest = sha256(destination.read_bytes()).hexdigest()
    destination.with_suffix('.sha256').write_text(f'{digest}  {destination.name}\n', encoding='ascii')
    print(f'{destination.name}: {len(entries)} application files, SHA-256 {digest}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'artifacts/account-server/Agora-account-server.zip')
    parser.add_argument('--use-built-ui', action='store_true')
    args = parser.parse_args()
    if not args.use_built_ui:
        subprocess.run(['npm.cmd' if sys.platform == 'win32' else 'npm', 'run', 'build'],
                       cwd=ROOT / 'companion-web', check=True)
    build(args.out)
