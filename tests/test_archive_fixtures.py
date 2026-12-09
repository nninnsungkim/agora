"""A source export may omit optional inputs. Existing malformed inputs must fail."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.archive_fixtures import requires_archive


class ArchiveFixtureTests(unittest.TestCase):
    def test_only_absence_skips_the_guarded_test(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'archived.json'
            with self.assertRaisesRegex(unittest.SkipTest, 'archived.json'):
                requires_archive(path)(path.read_text)()
            path.write_text('broken json', encoding='utf-8')
            with self.assertRaises(json.JSONDecodeError):
                requires_archive(path)(lambda: json.loads(path.read_text()))()
            with self.assertRaises(OSError):
                requires_archive(directory)(Path(directory).read_text)()
