"""Keep the repository's Markdown readable in English, including file names."""
import os
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
HANGUL = re.compile(r'[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff\uffa0-\uffdc]')


class RepositoryDocsTest(unittest.TestCase):
    def test_project_markdown_has_no_hangul(self):
        # Dependencies, local workspaces and family data are not authored documentation.
        excluded = {'.git', '.local', '.venv', 'node_modules', 'private_recordings',
                    'real_child_audio', 'real_transcripts'}
        found = []
        for directory, directories, files in os.walk(ROOT):
            directories[:] = [name for name in directories if name not in excluded]
            for name in files:
                if not name.lower().endswith('.md'):
                    continue
                path = Path(directory) / name
                if HANGUL.search(name) or HANGUL.search(path.read_text(encoding='utf-8-sig')):
                    found.append(str(path.relative_to(ROOT)))
        self.assertEqual([], sorted(found))
