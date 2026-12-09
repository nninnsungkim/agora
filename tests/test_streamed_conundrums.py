"""The evaluation streams unseen dialogue; it never supplies future turns early."""
import json
from pathlib import Path
import unittest

from evaluations.coaching_loop.delivery import transcript_schedule


class StreamedConundrumTests(unittest.TestCase):
    def test_audit_copy_survives_new_feed_keys_while_nested_records_are_copied(self):
        from evaluations.coaching_loop.durable_guidance import audit_snapshot
        live={}
        class LaterFeed(dict):
            def copy(self):
                live['new_browser_observation']={'message':'arrived during serialization'}
                return super().copy()
        live['request_log']=[LaterFeed(status='DISPATCHED',output=None)]
        copied=audit_snapshot(live)
        self.assertEqual(copied,{'request_log':[dict(status='DISPATCHED',output=None)]})
        live['request_log'][0]['status']='COMPLETED'
        self.assertEqual(copied['request_log'][0]['status'],'DISPATCHED')
        self.assertIn('new_browser_observation',audit_snapshot(live))

    def test_all_fifteen_turns_arrive_word_by_word_without_preload(self):
        data=json.loads(Path('evaluations/coaching_loop/fresh_conundrum_cases.json').read_text(encoding='utf-8'))
        for case in data['cases']:
            with self.subTest(case=case['id']):
                events=transcript_schedule(case,'session',1000)
                self.assertEqual(events,sorted(events,key=lambda row:row[0]))
                finals=[(at,e) for at,e in events if e['event_type']=='TRANSCRIPT_FINAL']
                self.assertEqual([e['turn_id'] for _,e in finals],[f't{i}' for i in range(1,16)])
                for i,(start,end,role,text) in enumerate(case['opening']+case['continuation'],1):
                    partials=[e for _,e in events if e['turn_id']==f't{i}' and e['event_type']=='TRANSCRIPT_PARTIAL']
                    self.assertEqual(len(partials),len(text.split()))
                    self.assertTrue(all(text.startswith(e['text']) and e['end_ms']<1000+end for e in partials))
                    self.assertEqual(finals[i-1][0],1000+end)
                    self.assertEqual(finals[i-1][1]['text'],text)
                self.assertNotIn('prior_turns',case)
                self.assertLess(finals[-1][0],1000+case['screen_samples_ms'][-1])

    def test_ai_story_words_match_original_case(self):
        original=json.loads(Path('evaluations/coaching_loop/conundrum_glance_cases.json').read_text(encoding='utf-8'))['cases'][0]
        updated=json.loads(Path('evaluations/coaching_loop/fresh_conundrum_cases.json').read_text(encoding='utf-8'))['cases'][0]
        old=[*original['prior_turns'],original['opportunity_turn'],*[row[2:] for row in original['continuation']]]
        self.assertEqual(old,[row[2:] for row in updated['opening']+updated['continuation']])

    def test_historical_mode_keeps_original_opening_final_and_ids(self):
        case=dict(opportunity_turn=['CHILD','Here is my idea.'],continuation=[[100,500,'PARENT','Tell me more.']])
        events=transcript_schedule(case,'session',1000)
        self.assertEqual((events[0][0],events[0][1]['turn_id'],events[0][1]['event_type']),(1000,'t3','TRANSCRIPT_FINAL'))
        self.assertEqual((events[-1][0],events[-1][1]['turn_id']),(1500,'t4'))

    def test_invalid_or_mixed_schedule_stops_before_dispatch(self):
        base=dict(opening=[[0,10,'PARENT','One'],[20,30,'CHILD','Two'],[40,50,'CHILD','Three']],continuation=[])
        with self.assertRaises(ValueError):transcript_schedule(dict(base,prior_turns=[['PARENT','Hidden history']]),'s',0)
        with self.assertRaises(ValueError):transcript_schedule(dict(base,continuation=[[49,70,'PARENT','Overlapping schedule']]),'s',0)


if __name__=='__main__':unittest.main()
