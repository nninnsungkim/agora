"""Operator-controlled admission and recovery state for hosted family accounts."""
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
import re
from secrets import token_hex, token_urlsafe
import sqlite3
from time import time


@contextmanager
def exclusive_store(directory):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(directory / 'host-lock.sqlite3', timeout=0)) as lock:
        try:
            lock.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            raise RuntimeError('The account data directory is locked or unavailable.') from exc
        yield


class AccountOperations:
    """Keep approval receipts and recovery generation outside the backup volume."""

    def __init__(self, state, data):
        self.path = Path(state).resolve()
        data = Path(data).resolve()
        if self.path.is_relative_to(data):
            raise ValueError('Keep the recovery and approval journal outside the account data directory.')
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS approved (
                    family TEXT PRIMARY KEY, receipt TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS invitations (
                    email_hash TEXT PRIMARY KEY, code_hash TEXT NOT NULL, expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS recovery (
                    id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL);
                INSERT OR IGNORE INTO recovery VALUES (1, 0);
                CREATE TABLE IF NOT EXISTS recovery_id (
                    id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
            ''')
            db.execute('INSERT OR IGNORE INTO recovery_id VALUES (1, ?)', (token_hex(16),))

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            yield db

    def approved(self, family):
        with self.connection() as db:
            return db.execute('SELECT 1 FROM approved WHERE family=?', (family,)).fetchone() is not None

    def issue_invitation(self, email):
        email_hash = sha256(email.encode('ascii')).hexdigest()
        code = token_urlsafe(24)
        now = int(time())
        with self.connection() as db:
            db.execute('DELETE FROM invitations WHERE expires<=?', (now,))
            db.execute('INSERT OR REPLACE INTO invitations VALUES (?,?,?)',
                       (email_hash, sha256(code.encode('ascii')).hexdigest(), now+48*3600))
        return code

    def invite_valid(self, email, code):
        if not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}', code):
            return False
        with self.connection() as db:
            return db.execute('SELECT 1 FROM invitations WHERE email_hash=? AND code_hash=? AND expires>?',
                              (sha256(email.encode('ascii')).hexdigest(), sha256(code.encode('ascii')).hexdigest(),
                               int(time()))).fetchone() is not None

    def close_invitation(self, email, code):
        with self.connection() as db:
            db.execute('DELETE FROM invitations WHERE email_hash=? AND code_hash=?',
                       (sha256(email.encode('ascii')).hexdigest(), sha256(code.encode('ascii')).hexdigest()))

    def set_approval(self, family, receipt=None):
        if receipt is not None and not re.fullmatch(r'[a-zA-Z0-9_.-]{1,100}', receipt):
            raise ValueError('Use an opaque verification receipt reference.')
        with self.connection() as db:
            if receipt is None:
                db.execute('DELETE FROM approved WHERE family=?', (family,))
                self._advance(db)
            else:
                db.execute('INSERT INTO approved VALUES (?,?) ON CONFLICT(family) '
                           'DO UPDATE SET receipt=excluded.receipt', (family, receipt))

    def generation(self):
        with self.connection() as db:
            return list(db.execute('SELECT value,generation FROM recovery_id JOIN recovery USING(id)').fetchone())

    @staticmethod
    def _advance(db):
        db.execute('UPDATE recovery SET generation=generation+1 WHERE id=1')

    def before_sensitive_change(self):
        # Fail closed: a rejected operation may invalidate a backup, but an
        # interrupted privacy update cannot make an older snapshot eligible.
        with self.connection() as db:
            self._advance(db)
