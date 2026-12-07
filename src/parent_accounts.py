"""Persistent parent accounts. Only random device-token digests are stored."""
from contextlib import closing, contextmanager
from hashlib import sha256, scrypt
from hmac import compare_digest
import re
from secrets import token_bytes, token_hex, token_urlsafe
import sqlite3
from threading import BoundedSemaphore
from time import time


class AccountError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.status = status


def _digest(value):
    return sha256(value.encode('ascii')).hexdigest()


def _login_id(value):
    if not isinstance(value, str):
        raise AccountError('ACCOUNT_INPUT')
    email = value.strip().lower()
    if len(email) > 254 or not email.isascii() or not re.fullmatch(r'[^@\s\x00-\x1f\x7f]+@[^@\s\x00-\x1f\x7f]+\.[^@\s\x00-\x1f\x7f]+', email):
        raise AccountError('ACCOUNT_INPUT')
    return email


class ParentAccounts:
    parent_lifetime = 30 * 86400
    child_lifetime = 8 * 3600

    def __init__(self, directory, *, clock=time):
        self.path = directory / 'parent-accounts.sqlite3'
        self.clock = clock
        self.hash_slots = BoundedSemaphore(2)
        with self.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS parent_accounts (
                    family TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL, recovery_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS account_devices (
                    token_hash TEXT PRIMARY KEY, family TEXT NOT NULL REFERENCES parent_accounts(family),
                    expires INTEGER NOT NULL, child_grant_hash TEXT);
                CREATE INDEX IF NOT EXISTS account_devices_family ON account_devices(family);
                CREATE INDEX IF NOT EXISTS account_devices_expiry ON account_devices(expires);
            ''')

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('PRAGMA foreign_keys=ON')
            yield db

    def _password_hash(self, password, salt):
        if not isinstance(password, str) or not 12 <= len(password) <= 128:
            raise AccountError('ACCOUNT_INPUT')
        try:
            raw = password.encode('utf-8')
        except UnicodeEncodeError:
            raise AccountError('ACCOUNT_INPUT') from None
        if not self.hash_slots.acquire(blocking=False):
            raise AccountError('ACCOUNT_RATE_LIMIT', 429)
        try:
            return scrypt(raw, salt=salt, n=2**17, r=8, p=1, maxmem=192*1024*1024, dklen=32)
        finally:
            self.hash_slots.release()

    def _new_device(self, db, family, old_token, child_grant=None):
        now = int(self.clock())
        db.execute('DELETE FROM account_devices WHERE expires<=?', (now,))
        if old_token:
            db.execute('DELETE FROM account_devices WHERE token_hash=?', (_digest(old_token),))
        token = token_urlsafe(32)
        lifetime = self.child_lifetime if child_grant else self.parent_lifetime
        db.execute('INSERT INTO account_devices VALUES (?,?,?,?)',
                   (_digest(token), family, now+lifetime, _digest(child_grant) if child_grant else None))
        return token

    def register(self, email, password, old_token=None):
        email = _login_id(email)
        salt = token_bytes(16)
        verifier = self._password_hash(password, salt)
        family = token_hex(16)
        recovery = token_urlsafe(24)
        with self.connection() as db:
            try:
                db.execute('INSERT INTO parent_accounts VALUES (?,?,?,?,?)',
                           (family, email, salt, verifier, _digest(recovery)))
            except sqlite3.IntegrityError:
                raise AccountError('ACCOUNT_EXISTS', 409) from None
            return self._new_device(db, family, old_token), recovery

    def login(self, email, password, old_token=None):
        email = _login_id(email)
        with self.connection() as db:
            user = db.execute('SELECT family,salt,password_hash FROM parent_accounts WHERE email=?', (email,)).fetchone()
            # An unknown login incurs the same password hashing work.
            candidate = self._password_hash(password, user[1] if user else bytes(16))
            if not user or not compare_digest(candidate, user[2]):
                raise AccountError('ACCOUNT_CREDENTIALS', 401)
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM parent_accounts WHERE family=? AND password_hash=?',
                              (user[0], candidate)).fetchone():
                raise AccountError('ACCOUNT_CREDENTIALS', 401)
            return self._new_device(db, user[0], old_token)

    def recover(self, email, recovery, password, old_token=None, *, before_recovery=None):
        email = _login_id(email)
        if not isinstance(recovery, str) or not re.fullmatch(r'[\w-]{32}', recovery, re.ASCII):
            raise AccountError('ACCOUNT_CREDENTIALS', 401)
        with self.connection() as db:
            user = db.execute('SELECT family,recovery_hash FROM parent_accounts WHERE email=?', (email,)).fetchone()
            if not user or not compare_digest(user[1], _digest(recovery)):
                raise AccountError('ACCOUNT_CREDENTIALS', 401)
            salt = token_bytes(16)
            verifier = self._password_hash(password, salt)
            replacement = token_urlsafe(24)
            if before_recovery:
                before_recovery()
            changed = db.execute('UPDATE parent_accounts SET salt=?,password_hash=?,recovery_hash=? '
                                 'WHERE family=? AND recovery_hash=?',
                                 (salt, verifier, _digest(replacement), user[0], user[1]))
            if not changed.rowcount:
                raise AccountError('ACCOUNT_CREDENTIALS', 401)
            db.execute('DELETE FROM account_devices WHERE family=?', (user[0],))
            return self._new_device(db, user[0], old_token), replacement

    def identity(self, token):
        if not token:
            return None
        with self.connection() as db:
            return db.execute('SELECT family,child_grant_hash FROM account_devices '
                              'WHERE token_hash=? AND expires>?', (_digest(token), int(self.clock()))).fetchone()

    def parent_email(self, token):
        if not token:
            return None
        with self.connection() as db:
            result = db.execute('SELECT parent_accounts.email FROM account_devices JOIN parent_accounts '
                                'USING(family) WHERE token_hash=? AND expires>? AND child_grant_hash IS NULL',
                                (_digest(token), int(self.clock()))).fetchone()
            return result[0] if result else None

    def logout(self, token, *, all_devices=False):
        if not token:
            return
        with self.connection() as db:
            if all_devices:
                db.execute('DELETE FROM account_devices WHERE family=(SELECT family FROM account_devices '
                           'WHERE token_hash=? AND expires>? AND child_grant_hash IS NULL)',
                           (_digest(token), int(self.clock())))
            else:
                db.execute('DELETE FROM account_devices WHERE token_hash=?', (_digest(token),))

    def handoff(self, token, grant):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            device = db.execute('SELECT family FROM account_devices WHERE token_hash=? '
                                'AND expires>? AND child_grant_hash IS NULL',
                                (_digest(token), int(self.clock()))).fetchone() if token else None
            if not device:
                raise PermissionError
            return self._new_device(db, device[0], token, child_grant=grant)
