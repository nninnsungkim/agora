"""Source identity and no-edit replay contracts; no AI performance claim."""
from tempfile import TemporaryDirectory
import unittest

from evaluations.coaching_loop.parent_child_sources import build,franse_rows,tree_rows,ORIGINALS
from evaluations.coaching_loop.authentic import transcript_schedule
from tests.archive_fixtures import requires_archive


@requires_archive(ORIGINALS/'franse2020.xml', ORIGINALS/'hohenstein2023-table9-left.json')
class ParentChildSourceTests(unittest.TestCase):
    def test_each_family_keeps_exact_source_speech_including_filler_and_inaudible_text(self):
        with TemporaryDirectory() as out:
            cases=build(out)
        originals=[franse_rows(ORIGINALS/'franse2020.xml'),
                   tree_rows(ORIGINALS/'hohenstein2023-table9-left.json')]
        for case,rows in zip(cases,originals):
            self.assertEqual([(r['role'],r['text']) for r in case['source_turns']],
                             [(r['role'],r['text']) for r in rows])
            events=transcript_schedule(case,'OFFLINE_SOURCE_CHECK',0)
            finals=[event for _,event in events if event['event_type']=='TRANSCRIPT_FINAL']
            self.assertEqual([e['text'] for e in finals],[r['text'] for r in rows])
            for at,event in events:
                row=rows[int(event['turn_id'][1:])-1]
                self.assertTrue(row['text'].startswith(event['text']))
                self.assertEqual(event['speaker'],case['role_mapping'][row['role']])
                self.assertIsNone(event['asr_confidence'])
        self.assertIn('xxx seed.',[r['text'] for r in cases[1]['source_turns']])
        self.assertIn('Erm…',[r['text'] for r in cases[1]['source_turns']])
        self.assertEqual([len(c['source_turns']) for c in cases],[15,29])

    def test_duration_is_estimated_without_ten_minute_padding_or_cross_family_merging(self):
        with TemporaryDirectory() as out:cases=build(out)
        for case in cases:
            self.assertEqual(case['sample_scope'],'SHORT_PUBLISHED_EXCERPT_DIAGNOSTIC')
            self.assertEqual(case['source_timing'],'NOT_PROVIDED_ESTIMATED_REPLAY')
            self.assertIsNone(case['source']['source_duration_ms'])
            self.assertLess(case['source_duration_ms'],600000)
            self.assertEqual(case['source_duration_ms'],case['source_turns'][-1]['end_ms'])
            self.assertFalse(case['timing_estimate']['original_word_timestamps'])
        self.assertEqual(set(cases[0]['role_mapping']),{'Father','Daughter'})
        self.assertEqual(set(cases[1]['role_mapping']),{'MOT','CHI'})


if __name__=='__main__':unittest.main()
