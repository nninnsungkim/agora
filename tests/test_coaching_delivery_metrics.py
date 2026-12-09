"""The delivery metric must include generation and waiting, not just the check."""
from copy import deepcopy
import unittest
from threading import RLock
from types import SimpleNamespace
from evaluations.coaching_loop.delivery import analyze, capture_observation


def run():
    message=dict(message='Use the same car.',evidence_turn_ids=['t3'],confidence='HIGH')
    check=dict(original_state_version=7,checked_state_version=8,result=dict(verdict='KEEP'))
    return dict(condition='relevance_check',events=[
        dict(event_type='TRANSCRIPT_FINAL',turn_id='t3',received_at_ms=1000,end_ms=1000),
        dict(event_type='TRANSCRIPT_FINAL',turn_id='t4',received_at_ms=4000,end_ms=3900),
        dict(event_type='TRANSCRIPT_PARTIAL',turn_id='t5',received_at_ms=8000,end_ms=8000)],
        requests=[dict(task='COACHING',started_at_ms=1100,completed_at_ms=5000,input=dict(state_version=7),output=dict(guidance=message)),
                  dict(task='RELEVANCE_CHECK',started_at_ms=5100,completed_at_ms=7100)],
        decisions=[dict(display_id='d1',used_candidate_state_version=8,relevance_check=check)],
        displays=[dict(display_id='d1',guidance=message,issued_at_ms=7200,rendered_at_ms=7500)],
        dom=[dict(text=message['message'],server_dom_ms=7400)],
        screenshots=[dict(display_id='d1',path='proof.png')],
        feed=[dict(sent_ms=1002,planned_ms=1000,during_request=False),
              dict(sent_ms=4012,planned_ms=4000,during_request=True)])


class DeliveryMetricsTests(unittest.TestCase):
    def test_capture_retains_prior_delivery_when_later_request_or_browser_fails(self):
        saved=run()
        state=SimpleNamespace(events=saved['events'],decisions=saved['decisions'],
            display_history=saved['displays'],presentation_events=[],
            snapshot=lambda now:dict(session_evidence=[{'text':'Fixture speech'}]))
        engine=SimpleNamespace(lock=RLock(),state=state)
        app=SimpleNamespace(now=lambda:36000)
        page=SimpleNamespace(evaluate=lambda expression:[dict(text='Use the same car.',dom_ms=7300,frame_ms=7310)])
        row={'status':'FAILED','harness_error':'MODEL_DID_NOT_COMPLETE_WITHIN_CAPTURE_WINDOW'}
        capture_observation(row,engine,page,app,{'offset_ms':100},1000)
        self.assertEqual(row['status'],'FAILED')
        self.assertEqual(row['displays'][0]['rendered_at_ms'],7500)
        self.assertEqual(row['dom'][0]['server_dom_ms'],7400)
        self.assertEqual(row['elapsed_ms'],35000)
        def fail(expression):raise RuntimeError('Fixture browser failure')
        page.evaluate=fail
        partial={'status':'FAILED'}
        with self.assertRaises(RuntimeError):capture_observation(partial,engine,page,app,{'offset_ms':100},1000)
        self.assertEqual(partial['displays'][0]['rendered_at_ms'],7500)
        self.assertNotIn('dom',partial)

    def test_full_clock_includes_original_generation_and_intervening_wait(self):
        data=run();analyze(data);metric=data['delivery_metrics'][0]
        self.assertEqual(metric['full_opportunity_to_render_ack_ms'],6500)
        self.assertEqual(metric['full_opportunity_to_dom_ms'],6400)
        self.assertEqual(metric['latest_final_end_to_render_ack_ms'],3600)
        self.assertEqual(metric['issuance_to_render_ack_ms'],300)
        self.assertEqual(metric['new_finals_since_generation'],1)
        self.assertEqual(metric['speech_events_after_render'],1)
        self.assertTrue(data['structural_positive_delivery'])

    def test_issuance_or_ack_without_visible_dom_does_not_pass(self):
        for missing in ('ack','dom','screenshot','continuing_speech'):
            with self.subTest(missing=missing):
                data=run()
                if missing=='ack':data['displays'][0]['rendered_at_ms']=None
                elif missing=='dom':data['dom']=[]
                elif missing=='screenshot':data['screenshots']=[]
                else:data['events'].pop()
                analyze(data);self.assertFalse(data['structural_positive_delivery'])

    def test_same_words_from_new_generation_are_not_mistaken_for_preserved_insight(self):
        data=run();data['condition']='full_regeneration'
        new=deepcopy(data['requests'][0]);new.update(started_at_ms=4500,completed_at_ms=7100,input=dict(state_version=8))
        data['requests'][1]=new;data['decisions'][0].pop('relevance_check')
        analyze(data);metric=data['delivery_metrics'][0]
        self.assertEqual(metric['generation_start_ms'],4500)
        self.assertEqual(metric['new_finals_since_generation'],0)
        self.assertEqual(metric['new_finals_since_initial_generation'],1)

    def test_reframe_keeps_full_clock_and_separate_original_lineage(self):
        data=run();data['condition']='deeper_nudge'
        new=deepcopy(data['displays'][0]['guidance']);new['message']='A later comparison could help.'
        data['requests'][1].update(task='NUDGE_REVIEW',input=dict(state_version=8),
            output=dict(verdict='REFRAME',response=dict(guidance=new)))
        data['decisions'][0]['relevance_check']['result']['verdict']='REFRAME'
        data['displays'][0]['guidance']=new;data['dom'][0]['text']=new['message']
        analyze(data);metric=data['delivery_metrics'][0]
        self.assertTrue(metric['actual_reviewed_response'])
        self.assertFalse(metric['exact_generated_message'])
        self.assertEqual(metric['source_draft_start_ms'],1100)
        self.assertEqual(metric['nudge_review_start_ms'],5100)
        self.assertEqual(metric['full_opportunity_to_render_ack_ms'],6500)
        self.assertTrue(data['structural_positive_delivery'])

    def test_compact_selection_with_joined_sources_keeps_review_lineage(self):
        data=run();data['condition']='current'
        selected=deepcopy(data['displays'][0]['guidance'])
        selected['message']='Offering a material leaves the design to the child.'
        data['requests'][1].update(task='NUDGE_REVIEW',input=dict(state_version=8),
            output=dict(verdict='REFRAME',guidance=selected))
        data['decisions'][0]['relevance_check']['result']['verdict']='REFRAME'
        data['displays'][0]['guidance']=deepcopy(selected)
        data['displays'][0]['guidance']['evidence_turn_ids'].append('t4')
        data['dom'][0]['text']=selected['message']
        analyze(data);metric=data['delivery_metrics'][0]
        self.assertTrue(metric['actual_reviewed_response'])
        self.assertEqual(metric['nudge_review_start_ms'],5100)
        self.assertEqual(metric['source_draft_start_ms'],1100)
        self.assertEqual(metric['full_opportunity_to_render_ack_ms'],6500)
        self.assertTrue(data['structural_positive_delivery'])


if __name__=='__main__':unittest.main()
