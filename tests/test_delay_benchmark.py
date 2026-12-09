import unittest
from unittest.mock import Mock, patch

from evaluations.coaching_loop.authentic import HeldCoachingResponse, transcript_schedule
from evaluations.coaching_loop.delay_benchmark import distribution, score_review, validate


class DelayBenchmarkTests(unittest.TestCase):
    def test_delay_holds_original_result_and_records_actual_wakeup(self):
        provider = Mock()
        calls = []
        provider.request.side_effect = lambda packet, **kwargs: calls.append(('provider', packet)) or {'ok': True}
        packet = {'state_version': 7, 'latest_turn_id': 't3'}
        holds = []
        delayed = HeldCoachingResponse(provider, 3000, holds)
        with (patch('evaluations.coaching_loop.authentic.sleep', side_effect=lambda s: calls.append(('hold', s))),
              patch('evaluations.coaching_loop.authentic.perf_counter_ns', side_effect=[0, 3_001_000_000])):
            self.assertEqual(delayed.request(packet, task='COACHING'), {'ok': True})
            self.assertEqual(delayed.request(packet, task='DISCUSSION_SCOPE'), {'ok': True})
        self.assertEqual(calls, [('provider', packet), ('hold', 3.0), ('provider', packet)])
        self.assertEqual(holds, [dict(task='COACHING', state_version=7, latest_turn_id='t3',
            requested_ms=3000, started_monotonic_ns=0, woken_monotonic_ns=3_001_000_000)])

    def test_percentiles_show_sample_size_and_preserve_unavailable_data(self):
        self.assertEqual(distribution([True, 20, 10, None]), dict(n=2, p50_ms=15, p95_ms=20))
        self.assertEqual(distribution([]), dict(n=0, p50_ms=None, p95_ms=None))

    def test_review_keeps_blank_needed_glance_and_unknown_card_judgments_distinct(self):
        packet = dict(items=[
            dict(id='offer',kind='FIRST_DISPLAY',cards=[{'visible':'Try a second condition.'}]),
            dict(id='blank',kind='GLANCE',cards=[]),
        ])
        key = {'offer':0,'blank':0}
        ratings = dict(offer=dict(need=None, usable=None, cards=[
            dict(stale=True,duplicate=None,usable=False)]),
            blank=dict(need=True,usable=False,cards=[]))
        scores = score_review(packet,key,ratings)
        self.assertEqual(scores['0']['stale_at_display_rate'], 1)
        self.assertEqual(scores['0']['usable_at_display_rate'], 0)
        self.assertIsNone(scores['0']['semantic_duplicate_at_display_rate'])
        self.assertEqual(scores['0']['missed_help_at_sampled_needed_glances_rate'],1)
        self.assertIsNone(scores['3000']['missed_help_at_sampled_needed_glances_rate'])
        ratings['blank']['usable'] = True
        with self.assertRaisesRegex(ValueError, 'blank screen'):
            score_review(packet,key,ratings)

    def test_future_scope_evidence_and_early_release_invalidate_arm(self):
        a = dict(coaching_response_holds=[dict(state_version=1,latest_turn_id='t1',requested_ms=8000,
            started_monotonic_ns=0,woken_monotonic_ns=8_000_000_000)],
            status='COMPLETED',protected_unchanged=True)
        c = dict(source_turns=[dict(start_ms=0,end_ms=1000,role='Child',text='Words')],
                 role_mapping={'Child':'CHILD'})
        feed=[dict(planned_ms=at,event=event) for at,event in transcript_schedule(c,'test',1000)]
        e = {**feed[-1]['event'], 'received_at_ms':2000, 'state_version':1}
        q = dict(task='COACHING',started_at_ms=2001,input=dict(state_version=1,latest_turn_id='t1',
            session_evidence=[e]))
        r = dict(scheduled_opportunity_at_ms=1000,events=[e],requests=[q],browser_errors=[],
            server_errors=[],feed_errors=[],preloaded_turn_count=0,runtime_settings={'stack_enabled':True},
            workspace_frames=[],displays=[],feed=feed)
        self.assertTrue(validate(a,r,c,8000)['valid'])
        r['requests'].append(dict(task='DISCUSSION_SCOPE',started_at_ms=1999,input={'new_turns':[e]}))
        self.assertTrue(validate(a,r,c,8000)['future_or_changed'])
        a['coaching_response_holds'][0]['woken_monotonic_ns'] -= 1
        self.assertFalse(validate(a,r,c,8000)['wakeups_verified'])


if __name__ == '__main__':
    unittest.main()
