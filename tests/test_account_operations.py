from contextlib import closing
from pathlib import Path
import runpy
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from src.account_operations import AccountOperations, exclusive_store
from src.family.beta_runtime import open_household
from src.parent_accounts import ParentAccounts


class SnapshotChecks(unittest.TestCase):
    def test_snapshot_reopens_plan_and_requires_new_sign_in_and_same_recovery_generation(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        data = root / 'live'
        data.mkdir()
        accounts = ParentAccounts(data)
        email, password = 'parent@example.test', 'fictional test password'
        token, _ = accounts.register(email, password)
        family, _ = accounts.identity(token)
        operations = AccountOperations(root / 'ops' / 'journal.sqlite3', data)
        operations.set_approval(family, 'test-receipt')
        with open_household(data, family, live_providers=False) as runtime:
            runtime.service.onboard({'context_consent_active': True, 'child_name': 'Test child'})
            child = runtime.service.companion.child_id
            plan = runtime.service.plans.save({'child_id': child, 'starter': {'id': 'EA247'}})['plan']

        tool = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/account-ops.py'))
        snap, recovered = root / 'backup', root / 'restored'
        with exclusive_store(data):
            with self.assertRaisesRegex(RuntimeError, 'locked'):
                tool['backup'](data, snap, operations)
        self.assertGreaterEqual(tool['backup'](data, snap, operations), 2)
        self.assertFalse((snap / 'host-lock.sqlite3').exists())
        tool['restore'](snap, recovered, operations)
        restored = ParentAccounts(recovered)
        self.assertIsNone(restored.identity(token))
        renewed = restored.login(email, password)
        self.assertEqual(restored.identity(renewed)[0], family)
        with open_household(recovered, family, live_providers=False) as runtime:
            opened = runtime.service.plans.open({'child_id': child, 'plan_id': plan['plan_id'],
                                                 'version': plan['version']})['plan']
            self.assertEqual(opened, plan)
        self.assertEqual(tool['usage_summary'](recovered)['ended_sessions'], 0)
        with self.assertRaisesRegex(ValueError, 'different journal'):
            tool['restore'](snap, root / 'foreign', AccountOperations(root/'foreign.sqlite3', data))
        with closing(sqlite3.connect(snap / 'parent-accounts.sqlite3')) as db, db:
            db.execute('CREATE TABLE tamper (value TEXT)')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            tool['restore'](snap, root / 'tampered', operations)
        tool['erase_family'](recovered, operations, family)
        self.assertFalse(operations.approved(family))
        self.assertIsNone(restored.identity(renewed))
        with restored.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM parent_accounts').fetchone()[0], 0)
        with open_household(recovered, family, live_providers=False) as runtime:
            self.assertFalse(runtime.service.repo.status(family)['consent'])
        with self.assertRaisesRegex(ValueError, 'predates'):
            tool['restore'](snap, root / 'older', operations)
