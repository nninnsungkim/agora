from copy import deepcopy
import unittest

from evaluations.coaching_loop.iteration import decide


class IterationTests(unittest.TestCase):
    def setUp(self):
        turns = [dict(id='t1')]
        self.packet = dict(package_id='bound', sessions=[
            dict(id=cid, turns=turns, end=80_000, authored=cid == 'control')
            for cid in ('discussion', 'empty', 'control')],
            items=[dict(case=cid, id='d', paint=10_000, arms=[
                dict(arm='NEXT_FINAL', at=None, glance=40_000, status='ABSENT'),
                dict(arm='AVAILABLE', at=10_000, glance=40_000, status='FULL')])
                for cid in ('discussion', 'control')])
        self.comparison = dict(counts={cid: {} for cid in ('discussion','empty','control')}, rows=[
            dict(case=i['case'], id=i['id'], arm=a['arm'], offered_ms=i['paint'],
                 first_visible_ms=a['at'], status=a['status'], glance_ms=a['glance'])
            for i in self.packet['items'] for a in i['arms']])
        self.stability = dict(schema_version='coaching.benchmark.report.v1',
            stability=dict(status='PASS', existing_tests=dict(tests_run=84), archived_response_count=28),
            dataset=dict(validation_status='RESERVED_NOT_RUN'))
        self.review = dict(schema='agora.parent-glance-review.v1', package_id='bound',
            reviewer='local', role='PARENT', ratings=[dict(case='discussion', id='d',
                labels=['NEXT_FINAL','AVAILABLE'], timing=['MISSED','ACCEPTABLE'])],
            unprompted=dict(discussion=dict(turn='NONE'), empty=dict(turn='t1')))

    def result(self, review=None):
        return decide(self.packet, self.comparison, self.stability, review)

    def test_blank_screens_and_unrated_cards_stay_in_denominator_without_assigning_a_miss(self):
        result = self.result()
        self.assertEqual(result['decision'], 'INSUFFICIENT_EVIDENCE')
        self.assertEqual(result['timing']['in_dialogue_real_candidates'], 1)
        self.assertIsNone(result['timing']['candidate_wins'])
        self.assertEqual(result['sessions']['discussion']['arm']['NEXT_FINAL']['never_visible'], 1)
        self.assertEqual(result['absent_help']['zero_candidate_sessions'], ['empty'])
        self.assertIsNone(result['sessions']['empty']['unprompted_missing_turn'])

    def test_parent_can_identify_gap_when_nothing_was_generated(self):
        result = self.result(self.review)
        self.assertEqual(result['decision'], 'KEEP_BASELINE_FOR_NEXT_ITERATION')
        self.assertEqual(result['timing']['candidate_losses'], 1)
        self.assertEqual(result['absent_help']['zero_candidate_sessions_with_reported_missing_turn'], ['empty'])

    def test_blind_order_and_evidence_are_bound(self):
        for mutate in (lambda r: r.update(package_id='other'),
                       lambda r: r['ratings'][0]['labels'].reverse(),
                       lambda r: r['unprompted']['empty'].update(turn='invented')):
            review = deepcopy(self.review)
            mutate(review)
            with self.assertRaises(ValueError):
                self.result(review)
        self.comparison['rows'][0]['first_visible_ms'] = 18_000
        with self.assertRaises(ValueError):
            self.result()

    def test_parent_preference_is_never_a_release_or_learning_claim(self):
        self.packet['items'][0]['arms'][0]['at'] = self.comparison['rows'][0]['first_visible_ms'] = 18_000
        self.review['ratings'][0]['timing'] = ['ACCEPTABLE', 'EARLY']
        result = self.result(self.review)
        self.assertEqual(result['decision'], 'ELIGIBLE_FOR_INDEPENDENT_TIMING_TEST')
        self.assertFalse(result['automatic_promotion'])
        self.assertIsNone(result['learning_effect'])
        self.review['role'] = 'EDUCATOR'
        self.assertEqual(self.result(self.review)['decision'], 'INSUFFICIENT_EVIDENCE')
        self.review['role'] = 'PARENT'
        del self.review['unprompted']['empty']
        self.assertEqual(self.result(self.review)['decision'], 'INSUFFICIENT_EVIDENCE')

    def test_technical_failure_takes_precedence_and_censoring_is_explicit(self):
        self.packet['items'][0]['paint'] = 80_000
        for r in self.comparison['rows'][:2]:
            r['offered_ms'] = 80_000
        self.stability['stability']['status'] = 'FAIL'
        result = self.result()
        self.assertEqual(result['decision'], 'FIX_REGRESSION')
        self.assertEqual(result['sessions']['discussion']['offered_after_excerpt'], 1)
        self.assertEqual(result['timing']['in_dialogue_real_candidates'], 0)


if __name__ == '__main__':
    unittest.main()
