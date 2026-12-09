import unittest
from threading import RLock
from types import SimpleNamespace
from evaluations.coaching_loop.authentic import transcript_schedule, metrics
from src.guided_events import validate_event
from evaluations.coaching_loop.delivery import PublishedTextStream, finish_published_input


class AuthenticScheduleTests(unittest.TestCase):
    def test_overlapping_words_preserve_source_and_no_future_text(self):
        turns=[dict(start_ms=0,end_ms=4000,role='Tutor',text='What could this mean?'),
               dict(start_ms=1000,end_ms=2000,role='Student',text='Not sure.'),
               dict(start_ms=4000,end_ms=4000,role='Student',text='Maybe.')]
        schedule=transcript_schedule(dict(source_turns=turns),'s',20000)
        self.assertEqual([t for t,e in schedule],sorted(t for t,e in schedule))
        previous={}
        for at,e in schedule:
            prior=previous.get(e['turn_id'])
            validate_event(e,'s',prior)
            previous[e['turn_id']]={**e,'transcript_status':'PARTIAL' if e['event_type'].endswith('PARTIAL') else 'FINAL'}
            source=turns[int(e['turn_id'][1:])-1]
            self.assertEqual(e['asr_confidence'],None)
            self.assertEqual(e['speaker_confidence'],None)
            self.assertTrue(source['text'].startswith(e['text']))
            self.assertLessEqual(e['end_ms'],at)
        self.assertEqual([previous[f't{i}']['text'] for i in (1,2,3)],[t['text'] for t in turns])
        self.assertEqual(previous['t1']['speaker_id'],'source-tutor')
        self.assertEqual(previous['t2']['speaker_id'],'source-student')
        self.assertEqual(previous['t3']['transcript_version'],1)

    def test_negative_interval_rejected(self):
        with self.assertRaises(ValueError):
            transcript_schedule(dict(source_turns=[dict(start_ms=4,end_ms=2,role='Student',text='No.')]),'s',1)

    def test_no_preload_or_fabricated_end_delay(self):
        rows=transcript_schedule(dict(source_turns=[dict(start_ms=100,end_ms=900,role='Student',text='I think so.')]),'s',10000)
        self.assertEqual(rows[-1][0],10900)
        self.assertTrue(all(t>10100 for t,e in rows))
        self.assertEqual(rows[-1][1]['text'],'I think so.')

    def test_provider_queue_neither_invents_nor_reorders_payloads(self):
        stream=PublishedTextStream('source-session')
        first={'event_id':'1','text':'A partial'};second={'event_id':'2','text':'A final.'}
        stream.put(first);stream.put(second)
        self.assertEqual(list(stream.poll_events()),[first,second])
        self.assertEqual(list(stream.poll_events()),[])
        stream.put(first);stream.release()
        self.assertEqual(list(stream.poll_events()),[])

    def test_full_delay_includes_review_wait_and_display_not_only_model(self):
        g=dict(message='Actual fixture message.',evidence_turn_ids=['t1'])
        row=dict(scheduled_opportunity_at_ms=0,
          events=[dict(event_id='e1',event_type='TRANSCRIPT_FINAL',turn_id='t1',received_at_ms=1000,end_ms=900),
                  dict(event_id='e2',event_type='TRANSCRIPT_FINAL',turn_id='t2',received_at_ms=3000,end_ms=2900),
                  dict(event_id='preloaded',event_type='TRANSCRIPT_FINAL',turn_id='old',end_ms=100)],
          displays=[dict(display_id='d1',rendered_at_ms=7500,issued_at_ms=7200,guidance=g)],
          decisions=[dict(display_id='d1',used_candidate_state_version=2)],
          requests=[dict(task='COACHING',input=dict(state_version=2,latest_turn_id='t1'),
              started_at_ms=2000,completed_at_ms=7000,output=dict(guidance=g))],
          dom=[dict(text=g['message'],server_dom_ms=7400,frame_ms=7410)],
          feed=[dict(event=dict(event_id='e1'),planned_ms=900,sent_ms=990,during_request=False),
                dict(event=dict(event_id='e2'),planned_ms=2900,sent_ms=2990,during_request=True)],
          presentation_events=[])
        metrics(row);m=row['delivery_metrics'][0]
        self.assertEqual(m['source_final_receipt_to_render_ms'],6500)
        self.assertEqual(m['source_turn_end_to_render_ms'],6600)
        self.assertEqual(m['generation_ms'],5000)
        self.assertEqual(m['review_wait_ms'],1000)
        self.assertEqual(m['new_finals_before_display'],1)
        self.assertTrue(m['dom_paint_observed'])
        self.assertEqual(row['ingestion_max_lateness_ms'],100)

    def test_finished_source_detaches_without_clearing_card_or_ending_session(self):
        stream=PublishedTextStream('s')
        card={'display_id':'still-useful'}
        controls={'consent_active':True,'paused':False}
        state=SimpleNamespace(turns={'t1':{'transcript_status':'FINAL'}},active_card=card,controls=controls)
        app=SimpleNamespace(live=stream,engine=SimpleNamespace(lock=RLock(),state=state))
        self.assertTrue(finish_published_input(app,stream,{'t1'}))
        self.assertIsNone(app.live)
        self.assertIs(state.active_card,card)
        self.assertEqual(state.controls,{'consent_active':True,'paused':False})

    def test_source_is_not_detached_with_pending_or_uncommitted_input(self):
        stream=PublishedTextStream('s');stream.put({'turn_id':'t1'})
        state=SimpleNamespace(turns={'t1':{'transcript_status':'PARTIAL'}})
        app=SimpleNamespace(live=stream,engine=SimpleNamespace(lock=RLock(),state=state))
        self.assertFalse(finish_published_input(app,stream,{'t1'}))
        list(stream.poll_events())
        self.assertFalse(finish_published_input(app,stream,{'t1'}))
        state.turns['t1']['transcript_status']='FINAL'
        self.assertFalse(finish_published_input(app,stream,{'t1','t2'}))
        self.assertIs(app.live,stream)


if __name__=='__main__':unittest.main()
