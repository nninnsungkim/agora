"""Approve a verified parent, or snapshot and restore a stopped account server."""
import argparse
from contextlib import closing
from datetime import UTC, datetime
from getpass import getpass
from hashlib import file_digest
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for name in ('family-python', 'web-python'):
    local = ROOT / '.local' / name
    if local.is_dir():
        sys.path.append(str(local))

from src.account_operations import AccountOperations, exclusive_store


def open_database(path):
    return closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True))


def digest(path):
    with path.open('rb') as content:
        return file_digest(content, 'sha256').hexdigest()


def database_name(name):
    return name in ('parent-accounts.sqlite3', 'planning-usage.sqlite3', 'session-usage.sqlite3') or bool(
        re.fullmatch(r'[a-f0-9]{32}/family\.sqlite3', name))


def ensure_separate(data, directory):
    if directory.is_relative_to(data) or data.is_relative_to(directory):
        raise ValueError('Choose a separate directory.')
    if directory.exists():
        raise ValueError('Choose a new directory. Existing data is never replaced.')
    directory.parent.mkdir(parents=True, exist_ok=True, mode=0o700)


def copy_database(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open_database(source) as original, closing(sqlite3.connect(destination)) as copy:
        original.backup(copy)
        if copy.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError('A database failed its integrity check.')


def under(root, name):
    relative = PurePosixPath(name)
    if not database_name(name):
        raise ValueError('Unexpected database in the snapshot.')
    path = root.joinpath(*relative.parts)
    if path.resolve() != path or not path.is_file():
        raise ValueError('Missing or redirected database.')
    return path


def backup(data, directory, operations):
    ensure_separate(data, directory)
    if not (data / 'parent-accounts.sqlite3').is_file():
        raise ValueError('The account data directory is missing its accounts database.')
    with exclusive_store(data), TemporaryDirectory(dir=directory.parent) as tmp:
        payload = Path(tmp) / 'snapshot'
        generation = operations.generation()
        hashes = {}
        for source in sorted((*data.glob('*.sqlite3'), *data.glob('*/family.sqlite3'))):
            name = source.relative_to(data).as_posix()
            if database_name(name):
                copy_database(under(data, name), payload / name)
                hashes[name] = digest(payload / name)
        for item in sorted(data.glob('*.sqlite3')):
            if item.name not in hashes and item.name != 'host-lock.sqlite3':
                raise ValueError(f'Unexpected account database: {item.name}')
        if generation != operations.generation():
            raise ValueError('The recovery journal changed. Take a new snapshot.')
        (payload / 'backup.json').write_text(json.dumps(dict(generation=generation, sha256=hashes,
            created_at=datetime.now(UTC).isoformat()), indent=2), encoding='utf-8')
        payload.rename(directory)
    return len(hashes)


def restore(data, directory, operations):
    ensure_separate(data, directory)
    manifest = json.loads((data / 'backup.json').read_bytes())
    generation, hashes = manifest['generation'], manifest['sha256']
    if generation != operations.generation():
        raise ValueError('This snapshot predates a privacy or account change, or belongs to a different journal.')
    if 'parent-accounts.sqlite3' not in hashes:
        raise ValueError('The snapshot has no accounts database.')
    with TemporaryDirectory(dir=directory.parent) as tmp:
        payload = Path(tmp) / 'restore'
        for name, expected in hashes.items():
            file = under(data, name)
            if digest(file) != expected:
                raise ValueError('Snapshot checksum failed.')
            copy_database(file, payload / name)
        with closing(sqlite3.connect(payload / 'parent-accounts.sqlite3')) as db, db:
            db.execute('DELETE FROM account_devices')
        # Apply the normal 30-day aging in isolation before users can sign in.
        from src.family.repository import Repository
        from src.family.retention import sweep
        for name in hashes:
            if not name.endswith('/family.sqlite3'):
                continue
            repo = Repository('sqlite:///' + (payload / name).as_posix(), initialize=True)
            try:
                family = name.split('/')[0]
                if repo.status(family)['consent']:
                    sweep(repo, family, live_session=lambda: False)
            finally:
                repo.close()
        if generation != operations.generation():
            raise ValueError('The recovery journal changed during restore.')
        (payload / 'restored-generation.json').write_text(json.dumps(generation), encoding='utf-8')
        payload.rename(directory)
    return len(hashes)


def usage_summary(data):
    """Read today's existing ledgers without returning identifiers or family text."""
    day = datetime.now(UTC).date().isoformat()
    usage = {'utc_day': day, 'planning_holds_and_actual_micro_usd': None,
             'planning_voice_held_seconds': None, 'workbench_admitted_turns': None,
             'ended_sessions': 0, 'rendered_cards': 0, 'priced_coaching_sessions': 0,
             'estimated_coaching_usd': 0}
    billing = data / 'planning-usage.sqlite3'
    if billing.is_file():
        with open_database(billing) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'fc_planning_usage' in tables:
                amount, turns = db.execute(
                    "SELECT coalesce(sum(micro_usd),0),count(*) FILTER(WHERE state='workbench') "
                    "FROM fc_planning_usage WHERE day=?", (day,)).fetchone()
                usage.update(planning_holds_and_actual_micro_usd=amount, workbench_admitted_turns=turns)
            if 'fc_planning_voice_usage' in tables:
                usage['planning_voice_held_seconds'], = db.execute(
                    'SELECT coalesce(sum(seconds),0) FROM fc_planning_voice_usage WHERE day=?', (day,)).fetchone()
    for file in data.glob('*/family.sqlite3'):
        with open_database(under(data, file.relative_to(data).as_posix())) as db:
            ended, rendered, priced, amount = db.execute(
                "SELECT count(*), coalesce(sum(json_extract(checkpoint,'$.beta_metrics.rendered_valid')),0), "
                "count(json_extract(checkpoint,'$.beta_metrics.estimated_text_cost_usd')), "
                "coalesce(sum(json_extract(checkpoint,'$.beta_metrics.estimated_text_cost_usd')),0) "
                "FROM fc_sessions WHERE status='ENDED' AND substr(created_at,1,10)=?", (day,)).fetchone()
            usage['ended_sessions'] += ended
            usage['rendered_cards'] += rendered
            usage['priced_coaching_sessions'] += priced
            usage['estimated_coaching_usd'] += amount
    usage['estimated_coaching_usd'] = (round(usage['estimated_coaching_usd'], 8)
                                      if usage['priced_coaching_sessions'] else None)
    return usage


def erase_family(data, operations, family):
    from src.family.beta_runtime import open_household
    from src.parent_accounts import ParentAccounts

    with exclusive_store(data):
        # Deactivate admission first. Leave the account available for a retry
        # if the existing family deletion path cannot finish.
        operations.set_approval(family)
        database = data / family / 'family.sqlite3'
        if database.is_file():
            with open_household(data, family, live_providers=False, account_workbench=True) as runtime:
                runtime.service.onboard({'context_consent_active': False})
                runtime.workbench.clear()
            with closing(sqlite3.connect(database)) as db:
                db.execute('VACUUM')
        with ParentAccounts(data).connection() as db:
            db.execute('DELETE FROM account_devices WHERE family=?', (family,))
            db.execute('DELETE FROM parent_accounts WHERE family=?', (family,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', required=True, type=Path)
    parser.add_argument('--journal', required=True, type=Path)
    parser.add_argument('action', choices=('invite', 'approve', 'revoke', 'erase-family', 'backup', 'restore', 'usage'))
    parser.add_argument('directory', nargs='?', type=Path)
    args = parser.parse_args()
    if (args.action in ('backup', 'restore')) != (args.directory is not None):
        parser.error('A new destination directory is required for backup and restore.')
    data = args.data.resolve()
    if args.action == 'usage':
        print(json.dumps(usage_summary(data), indent=2))
        return
    operations = AccountOperations(args.journal, data)
    if args.directory is not None and operations.path.is_relative_to(args.directory.resolve()):
        parser.error('Keep the journal outside the destination directory.')
    if args.action in ('invite', 'approve', 'revoke', 'erase-family'):
        from src.parent_accounts import _login_id
        email = _login_id(getpass('Parent email: '))
        if args.action == 'invite':
            print(operations.issue_invitation(email))
            return
        with open_database(data / 'parent-accounts.sqlite3') as db:
            row = db.execute('SELECT family FROM parent_accounts WHERE email=?', (email,)).fetchone()
        if row is None:
            raise ValueError('The parent account has not been created.')
        if args.action == 'erase-family':
            if input('Type ERASE after verifying the request and stopping the account server: ') != 'ERASE':
                return
            erase_family(data, operations, row[0])
            print('Family data and parent sign-in removed.')
            return
        receipt = getpass('Verified consent receipt reference: ') if args.action == 'approve' else None
        operations.set_approval(row[0], receipt=receipt)
        print('Parent approval updated.')
        return
    os.umask(0o077)
    operation = backup if args.action == 'backup' else restore
    count = operation(data, args.directory.resolve(), operations)
    print(f'{count} account databases processed.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
        sys.exit(str(error))
