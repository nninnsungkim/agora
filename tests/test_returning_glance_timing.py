import unittest

from evaluations.coaching_loop.returning_glance import timeline


class ReturningGlanceTimingTests(unittest.TestCase):
    def setUp(self):
        self.case = dict(end_ms=55_000,
            turns=[dict(id='1', role='PARENT', at_ms=2_000), dict(id='2', role='OTHER', at_ms=5_000),
                   dict(id='3', role='CHILD', at_ms=12_000)],
            cards=[dict(id='a', at_ms=2_000, end_ms=None, evidence_ids=['1']),
                   dict(id='b', at_ms=4_000, end_ms=8_000, evidence_ids=['1']),
                   dict(id='c', at_ms=13_000, end_ms=None, evidence_ids=['3'])])

    def test_delayed_arm_is_causal_and_cancels_retired_points(self):
        output = timeline(self.case, 'NEXT_FINAL')
        self.assertEqual(output['released'], {'a':12_000, 'c':33_000})
        self.assertEqual(output['frames'][5_000], ({}, 2))
        self.assertEqual(output['frames'][32_000], ({'a':12_000}, 3))
        self.assertNotIn(63_000, output['frames'])

    def test_immediate_arm_keeps_exact_availability(self):
        self.assertEqual(timeline(self.case, 'AVAILABLE')['released'], {'a':2_000,'b':4_000,'c':13_000})

    def test_last_word_cannot_create_an_in_dialogue_display(self):
        self.case['end_ms'] = 12_000
        self.assertEqual(timeline(self.case, 'NEXT_FINAL')['released'], {})

    def test_future_witness_is_refused(self):
        self.case['cards'][0]['evidence_ids'] = ['3']
        with self.assertRaisesRegex(ValueError, 'future'):
            timeline(self.case, 'NEXT_FINAL')
