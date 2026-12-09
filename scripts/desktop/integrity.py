"""Verify the exact contents of a pinned desktop payload."""
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath


def safe_name(value):
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or '..' in path.parts or '\\' in value or ':' in value:
        raise ValueError(f'Unsafe package path: {value!r}')
    return path


def build_id(records):
    return sha256(json.dumps(records,sort_keys=True,separators=(',',':')).encode()).hexdigest()[:20]


def read_manifest(root):
    manifest = json.loads((root/'release.json').read_bytes())
    if manifest['channel'] != 'offline-rehearsal' or build_id(manifest['files']) != manifest['build']:
        raise ValueError('Invalid Agora release manifest.')
    return manifest


def verify(root, *, install_to=None):
    root = Path(root).resolve()
    manifest = read_manifest(root)
    actual = {path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file() or path.is_symlink()}
    if actual != set(manifest['files']) | {'release.json'}:
        raise ValueError('The Agora installation is incomplete or has extra files.')
    checked_directories={root}
    created_directories=set()
    for name, record in manifest['files'].items():
        parts = safe_name(name).parts
        path = root.joinpath(*parts)
        is_link=path.is_symlink()
        if is_link != record.get('symlink',False):
            raise ValueError(f'Unexpected package link: {name}')
        if path.parent not in checked_directories:
            if not path.parent.resolve().is_relative_to(root):
                raise ValueError(f'Package directory leaves the installation: {name}')
            checked_directories.add(path.parent)
        if is_link and not path.resolve().is_relative_to(root):
            raise ValueError(f'Package link leaves the installation: {name}')
        raw = str(path.readlink()).encode() if is_link else path.read_bytes()
        if sha256(raw).hexdigest() != record['sha256']:
            raise ValueError(f'Agora file has changed: {name}')
        if install_to is not None:
            if is_link:
                raise ValueError('The Windows installer does not copy package links.')
            installed = install_to.joinpath(*parts)
            if installed.parent not in created_directories:
                installed.parent.mkdir(parents=True, exist_ok=True)
                created_directories.add(installed.parent)
            installed.write_bytes(raw)
    if install_to is not None:
        (install_to/'release.json').write_text(json.dumps(manifest, sort_keys=True, indent=2), encoding='utf-8')
    return manifest
