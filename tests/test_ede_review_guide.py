"""The human reading edition stays reproducible without altering the Korean fixtures."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evaluations.ede_v05.write_review import ROOT, read_inputs, write_review


class ReviewGuideTests(unittest.TestCase):
    def test_clean_export_reproduces_both_english_artifacts_and_all_cases(self):
        cases, full, edition = read_inputs()
        with TemporaryDirectory() as directory:
            out = Path(directory)
            write_review(out)
            self.assertEqual({p.name for p in out.iterdir()}, {"REVIEW_GUIDE.md", "case_index.csv"})
            for path in out.iterdir():
                text = path.read_text(encoding="utf-8-sig")
                self.assertEqual(text, (ROOT / path.name).read_text(encoding="utf-8-sig"))
                self.assertNotRegex(text, "[가-힣]")
            guide = (out / "REVIEW_GUIDE.md").read_text(encoding="utf-8")
            with (out / "case_index.csv").open(encoding="utf-8-sig", newline="") as stream:
                index = list(csv.DictReader(stream))
            self.assertEqual([r["id"] for r in index], [c["id"] for c in cases])
            self.assertEqual(len(index), 32)
            self.assertEqual(guide.count("- `["), len(full["turns"]))
            self.assertEqual(len(full["turns"]), 55)
            self.assertEqual(len(full["checkpoints"]), 8)
            for key, row in edition["cases"].items():
                self.assertIn(f"#### {key} · {row['title']}", guide)
                for words in row["turns"]:
                    self.assertIn(words, guide)
