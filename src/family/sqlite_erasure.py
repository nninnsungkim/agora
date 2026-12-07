"""Clear SQLite family data from both database pages and write-ahead logs."""
import logging
from time import monotonic

from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError


def enable_secure_delete(connection, _record):
    connection.execute('PRAGMA secure_delete=ON').close()
    # Also truncate a PERSIST-mode rollback journal after its transaction.
    connection.execute('PRAGMA journal_size_limit=0').close()


class SQLiteErasure:
    def __init__(self, engine):
        self.engine = engine
        event.listen(engine, 'connect', enable_secure_delete)
        url = engine.url
        self.on_disk = (url.database not in (None, '', ':memory:', 'file::memory:')
                        and url.query.get('mode') != 'memory')
        self.pending = self.on_disk  # Recover a committed but interrupted erase on opening.
        self.retry_at = 0

    def request(self, connection, *, compact):
        if not self.on_disk:
            return
        # A single anonymous marker, committed with the logical deletion. The token
        # prevents one maintenance pass from acknowledging another process's work.
        connection.exec_driver_sql(
            'CREATE TABLE IF NOT EXISTS fc_sqlite_erase_pending '
            '(id INTEGER PRIMARY KEY, token BLOB NOT NULL, compact INTEGER NOT NULL)')
        connection.exec_driver_sql(
            'INSERT INTO fc_sqlite_erase_pending VALUES (1,randomblob(16),?) '
            'ON CONFLICT(id) DO UPDATE SET token=excluded.token, '
            'compact=max(compact,excluded.compact)', (int(compact),))
        self.pending = True
        self.retry_at = 0

    def after_commit(self):
        if not self.pending or monotonic() < self.retry_at:
            return
        try:
            with self.engine.connect().execution_options(isolation_level='AUTOCOMMIT') as c:
                if not c.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type='table' "
                                         "AND name='fc_sqlite_erase_pending'").scalar():
                    self.pending = False
                    return
                row = c.exec_driver_sql('SELECT token,compact FROM fc_sqlite_erase_pending WHERE id=1').first()
                if row is None:
                    self.pending = False
                    return
                original_timeout = c.exec_driver_sql('PRAGMA busy_timeout').scalar_one()
                try:
                    # A reader in another process can pin old WAL pages. Leave the
                    # marker for the next transaction or restart instead of stalling coaching.
                    c.exec_driver_sql('PRAGMA busy_timeout=100').close()
                    busy = c.exec_driver_sql('PRAGMA wal_checkpoint(TRUNCATE)').one()[0]
                    if not busy and row.compact:
                        c.exec_driver_sql('VACUUM')
                        busy = c.exec_driver_sql('PRAGMA wal_checkpoint(TRUNCATE)').one()[0]
                    if not busy:
                        deleted = c.exec_driver_sql(
                            'DELETE FROM fc_sqlite_erase_pending WHERE id=1 AND token=?', (row.token,))
                        self.pending = deleted.rowcount != 1
                        return
                finally:
                    c.exec_driver_sql(f'PRAGMA busy_timeout={original_timeout}').close()
            reason = 'database in use'
        except SQLAlchemyError as error:
            reason = getattr(getattr(error, 'orig', None), 'sqlite_errorname', type(error).__name__)
        self.retry_at = monotonic() + 3
        logging.getLogger(__name__).warning('SQLite file erasure is pending: %s', reason)
