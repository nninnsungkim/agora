import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Family Context dependencies required.')

from sqlalchemy import event
from src.family.repository import Repository
from src.family.retention import sweep


class SQLiteErasureTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'family.sqlite3'
        self.url = 'sqlite:///' + self.path.as_posix()
        self.repo = Repository(self.url, initialize=True)
        self.addCleanup(lambda: self.repo.close())
        self.repo.configure('test', True)
        self.statements = []
        event.listen(self.repo.engine, 'before_cursor_execute', self.capture)

    def capture(self, _conn, _cursor, sql, _params, _ctx, _many):
        self.statements.append(sql)

    def add_note(self):
        value = 'SYNTHETIC-' + uuid4().hex
        return self.repo.put_source('test', external_key=uuid4().hex, kind='PARENT_NOTE',
                                    text_value=value, queue=False)

    def residue(self, note):
        return [p.name for p in self.path.parent.glob(self.path.name + '*')
                if note['text'].encode() in p.read_bytes()]

    def enable_wal(self):
        with self.repo.engine.connect() as c:
            self.assertEqual('wal', c.exec_driver_sql('PRAGMA journal_mode=WAL').scalar())

    def test_each_connection_uses_full_secure_delete(self):
        with self.repo.engine.connect() as a, self.repo.engine.connect() as b:
            self.assertIsNot(a.connection.driver_connection, b.connection.driver_connection)
            for c in (a, b):
                self.assertEqual(c.exec_driver_sql('PRAGMA secure_delete').scalar(), 1)

    def test_note_erasure_removes_physical_text_without_vacuum(self):
        for mode in ('delete', 'wal'):
            with self.subTest(mode=mode):
                if mode == 'wal':
                    self.enable_wal()
                note = self.add_note()
                survivor = self.add_note()
                self.assertTrue(self.residue(note))
                self.repo.erase_source('test', note['id'], note['revision'])
                self.assertEqual(self.residue(note), [])
                self.assertEqual(self.repo.source('test', survivor['id'])['text'], survivor['text'])
                self.assertNotIn('VACUUM', self.statements)

    def test_withdrawal_compacts_and_preserves_other_family(self):
        self.enable_wal()
        removed = self.add_note()
        self.repo.configure('other', True)
        keep = self.repo.put_source('other', external_key='keep', kind='PARENT_NOTE',
                                    text_value='A separate family note.', queue=False)
        self.repo.configure('test', False)
        self.assertEqual(self.residue(removed), [])
        self.assertEqual(self.statements.count('VACUUM'), 1)
        self.assertEqual(self.repo.source('other', keep['id'])['text'], keep['text'])
        self.assertFalse(self.repo.status('test')['consent'])

    def test_rolled_back_nested_erasure_preserves_note(self):
        self.enable_wal()
        note = self.add_note()
        self.statements.clear()
        with self.assertRaisesRegex(ValueError, 'rollback'):
            with self.repo.plan_transaction():
                self.repo.erase_source('test', note['id'], note['revision'])
                raise ValueError('rollback')
        self.assertEqual(self.repo.source('test', note['id'])['text'], note['text'])
        self.assertNotIn('PRAGMA wal_checkpoint(TRUNCATE)', self.statements)

    def test_retention_compacts_only_when_it_expires_transcripts(self):
        self.enable_wal()
        self.repo.add_person('test', 'PARENT', 'Robin', 'p')
        self.repo.add_person('test', 'CHILD', 'Wren', 'c')
        self.repo.begin('test', 's', 'p', 'c', 'A question about shadows')
        timestamp = datetime.now(timezone.utc)
        turn = self.repo.put_source('test', external_key='parent-turn', kind='TRANSCRIPT',
                                    session_id='s', text_value='SYNTHETIC-' + uuid4().hex,
                                    data={'speaker': 'PARENT'}, queue=False)
        self.repo.checkpoint('test', 's', {}, status='ENDED')
        self.assertTrue(self.residue(turn))
        self.assertEqual(sweep(self.repo, 'test', at=timestamp+timedelta(days=29)), ('CHECKED', 0))
        self.assertNotIn('VACUUM', self.statements)
        self.assertEqual(sweep(self.repo, 'test', at=timestamp+timedelta(days=31)), ('CHECKED', 1))
        self.assertEqual(self.statements.count('VACUUM'), 1)
        self.assertEqual(self.residue(turn), [])

    def test_reader_can_finish_and_restart_completes_pending_wal_erasure(self):
        self.enable_wal()
        note = self.add_note()
        reader = sqlite3.connect(self.path)
        try:
            reader.execute('BEGIN')
            self.assertEqual(reader.execute('SELECT text FROM fc_sources WHERE id=?', (note['id'],)).fetchone()[0],
                             note['text'])
            with self.assertLogs('src.family.sqlite_erasure', level='WARNING'):
                self.repo.erase_source('test', note['id'], note['revision'])
            self.assertFalse(self.repo.listing('test')['sources'])
            self.assertTrue(self.residue(note))
            self.repo.close()
            self.repo = Repository(self.url)
        finally:
            reader.close()
        self.assertTrue(self.repo.status('test')['consent'])
        self.assertEqual(self.residue(note), [])
