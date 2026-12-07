"""Private version attachments and bounded text differences."""
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from difflib import unified_diff
from hashlib import sha256
from pathlib import PurePath

from sqlalchemy import select

from .models import project_artifacts
from .repository import ContextError

MAX_BYTES = 768 * 1024
REQUEST_LIMIT = MAX_BYTES * 4 // 3 + 16000
FORMATS = {'.txt': 'text/plain', '.md': 'text/plain', '.csv': 'text/plain',
           '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp'}


def attachment(value):
    from .inquiry import bounded_text
    if not isinstance(value, dict) or set(value) != {'filename', 'base64'}:
        raise ContextError('INVALID_PROJECT_ARTIFACT')
    name = bounded_text(value['filename'], 120)
    extension = PurePath(name).suffix.lower()
    media_type = FORMATS.get(extension)
    encoded = value['base64']
    if (not media_type or any(char in name for char in '/\\:') or not name.isprintable()
            or not isinstance(encoded, str) or len(encoded) > MAX_BYTES * 4 // 3):
        raise ContextError('INVALID_PROJECT_ARTIFACT')
    try:
        content = b64decode(encoded, validate=True)
        if not 0 < len(content) <= MAX_BYTES:
            raise ValueError()
        if media_type == 'text/plain':
            if '\x00' in content.decode('utf-8-sig'):
                raise ValueError()
        else:
            recognized = ((extension in ('.jpeg', '.jpg') and content.startswith(b'\xff\xd8\xff') and content.endswith(b'\xff\xd9'))
                          or (extension == '.png' and content.startswith(b'\x89PNG\r\n\x1a\n'))
                          or (extension == '.webp' and content.startswith(b'RIFF') and content[8:12] == b'WEBP'))
            if not recognized:
                raise ValueError()
    except (Base64Error, ValueError):
        raise ContextError('INVALID_PROJECT_ARTIFACT') from None
    return dict(filename=name, media_type=media_type, digest=sha256(content).hexdigest(), content=content)


def artifact_query(table, family, project_id):
    return table.where(project_artifacts.c.family_id == family, project_artifacts.c.project_id == project_id)


def attach_metadata(connection, family, project_id):
    columns = project_artifacts.c
    return {row['step_id']:dict(row) for row in connection.execute(artifact_query(
        select(columns.step_id, columns.filename, columns.media_type, columns.digest), family, project_id)).mappings()}


def read_attachment(connection, family, project_id, step_id):
    row = connection.execute(artifact_query(select(project_artifacts), family, project_id)
        .where(project_artifacts.c.step_id == step_id)).mappings().first()
    if not row:
        raise ContextError('PROJECT_ARTIFACT_NOT_FOUND')
    return dict(filename=row['filename'], media_type=row['media_type'], base64=b64encode(row['content']).decode('ascii'))


def excerpts(connection, family, project_id, steps):
    ids = [step['id'] for step in steps if step.get('artifact', {}).get('media_type') == 'text/plain']
    if not ids:
        return {}
    rows = connection.execute(artifact_query(select(project_artifacts.c.step_id, project_artifacts.c.content),
        family, project_id).where(project_artifacts.c.step_id.in_(ids)))
    files = {row.step_id: row.content[:6400].decode('utf-8-sig', errors='ignore').splitlines()[:120] for row in rows}
    previous = []
    result = {}
    for step_id in ids:
        current = files[step_id]
        lines = list(unified_diff(previous, current, n=1))[2:] if previous else current
        result[step_id] = '\n'.join(lines)[:850]
        previous = current
    return result
