"""Package Agora's development source and attributed lesson catalog."""
from hashlib import sha256
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / 'artifacts' / 'opensource'
SOURCE_GROUPS = {
    'src': {'.py', '.txt'},
    'migrations': {'.py'},
    'companion-web/src': {'.js', '.jsx', '.mjs', '.ts', '.tsx', '.css', '.md', ''},
    'web': {'.html', '.css', '.js', '.mjs', '.svg', '.png', '.ico', '.webmanifest', '.woff2', '.txt'},
    'desktop': {'.cjs', '.html', '.json', '.md', '.plist'},
    'scripts': {'.py', '.ps1', '.cmd', '.mjs', '.js', '.sh', '.html'},
    'tests': {'.py', '.mjs', '.json', '.jsonl'},
    'evaluations': {'.py', '.js', '.mjs', '.json', '.jsonl', '.csv', '.txt', '.md'},
    'iphone-experiment': {'.json', '.js', '.jsx', '.mjs', '.ts', '.tsx', '.md', '.png'},
    'prompts': {'.txt', '.md'},
    'content': {'.json', '.jsonl', '.md', '.tsv'},
    'release/opensource': {'.md', '.txt', '.yml', '.example', ''},
}
FILES = (
    'LICENSE', 'pyproject.toml', 'alembic.ini', 'requirements-family.txt', 'requirements-voice.txt',
    'requirements-moonshine.txt', 'CHANGELOG.md', 'README_Development.md',
    'iphone-experiment/.gitignore',
    'companion-web/package.json', 'companion-web/package-lock.json', 'companion-web/vite.config.mjs',
    'deploy/accounts/Caddyfile', 'deploy/accounts/agora.service',
    'docs/Editorial_Voice.md', 'docs/04_Product_Architecture.md', 'docs/07_Evaluation_Guide.md',
    'docs/82_Evaluation_Workflow.md', 'docs/83_Live_Guidance_Stack.md',
    'docs/84_Planned_Guided_Conversation.md', 'docs/86_Family_Projects.md',
    'docs/ASR_OPEN_SOURCE_NOTICES.md', 'docs/Family_Context_Retention.md',
)
PUBLIC_DOCUMENTS = ('README.md', 'AGENTS.md', 'SECURITY.md', 'CONTRIBUTING.md', 'THIRD_PARTY.md')
LOCAL_DIRECTORIES = frozenset({'__pycache__', 'companion-dist', 'node_modules', 'dist',
                                'validation_sources', 'development_sources'})
LOCAL_EVALUATION_FILES = frozenset({
    'evaluations/coaching_loop/fast_moments_family_help.json',
    'evaluations/coaching_loop/fast_moments_tutor.json',
    'evaluations/coaching_loop/returning_glance_book.json',
})
SECRET = re.compile(rb'(?:sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{35,}|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{45,}|AKIA[A-Z0-9]{16}|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----)')


def public_files():
    files = {name: (ROOT / name).read_bytes() for name in FILES}
    for directory, suffixes in SOURCE_GROUPS.items():
        for path in (ROOT / directory).rglob('*'):
            name = path.relative_to(ROOT)
            key = name.as_posix()
            if (path.is_file() and path.suffix in suffixes and
                    not path.is_symlink() and not set(name.parts).intersection(LOCAL_DIRECTORIES) and
                    key not in LOCAL_EVALUATION_FILES and
                    not any(part.startswith('.') for part in name.parts)):
                files[key] = path.read_bytes()
    template = ROOT / 'release' / 'opensource'
    files.update({name: (template / name).read_bytes() for name in PUBLIC_DOCUMENTS})
    files['.env.example'] = (template / 'env.example').read_bytes()
    files['.gitignore'] = (template / 'gitignore').read_bytes()
    files['.github/workflows/preview.yml'] = (template / 'preview.yml').read_bytes()
    files['deploy/accounts/README.md'] = (template / 'hosting.md').read_bytes()
    files['licenses/Astryx-MIT.txt'] = (template / 'astryx-license.txt').read_bytes()
    for name, data in files.items():
        if name.rsplit('.', 1)[-1] not in ('ico', 'png', 'woff2') and SECRET.search(data):
            raise ValueError(f'Review a potential credential in {name}')
    return files


def main():
    files = public_files()
    DEST.mkdir(parents=True, exist_ok=True)
    archive = DEST / 'Agora-AGPL-preview.zip'
    with ZipFile(archive, 'w', ZIP_DEFLATED) as bundle:
        for name, data in sorted(files.items()):
            bundle.writestr(name, data)
    digest = sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix('.sha256').write_text(f'{digest}  {archive.name}\n', encoding='utf-8')
    print(f'Exported {len(files)} files to {archive}')


if __name__ == '__main__':
    main()
