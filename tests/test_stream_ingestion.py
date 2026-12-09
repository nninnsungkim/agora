"""Input/persistence regressions. Authored events, no model-quality claims."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from tests.test_family_context import Repository, FamilyService, authored_event
from src.ede.context import coaching_request_context
from src.ede.state import ConversationState


class StreamIngestionTests(unittest.TestCase):
    def setUp(self):
        self.repo=Repository('sqlite:///:memory:',initialize=True)
        self.service=FamilyService(self.repo,'stream-fixture')
        self.service.onboard(dict(context_consent_active=True,parent_name='Parent',child_name='Child'))
        self.app=self.service.rehearsal
        self.sid=self.app.begin_context(dict(adult_script_consent=True,topic='A text input fixture'))['session_id']

    def tearDown(self):
        self.service.close();self.repo.close()

    def test_end_records_beta_metrics_once_without_copying_words(self):
        self.app.ingest(self.sid, authored_event(self.sid, text='A secret line for this session.'))
        self.assertNotIn('beta_metrics', self.repo.session('stream-fixture',self.sid)['checkpoint'])
        self.app.control(self.sid, 'end')
        metrics = self.repo.session('stream-fixture',self.sid)['checkpoint']['beta_metrics']
        self.assertEqual(metrics, self.app.coaching_health()['beta_metrics'])
        self.assertEqual(metrics['rendered_valid'], 0)
        self.assertIsNone(metrics['child_audio_to_paint_median_ms'])
        self.assertTrue(all(v is None or type(v) in (int,float) for v in metrics.values()))
        self.app.control(self.sid, 'end')
        self.assertEqual(metrics, self.repo.session('stream-fixture',self.sid)['checkpoint']['beta_metrics'])

    def test_partial_burst_updates_every_word_without_decision_or_checkpoint_work(self):
        app=self.app;state=app.engine.state;count=len(state.decisions)
        with patch.object(self.repo,'checkpoint',wraps=self.repo.checkpoint) as checkpoint, \
                patch.object(app.engine,'prepare',side_effect=AssertionError('Partial must not prepare coaching')):
            for n in range(1,41):
                result=app.stream_update(self.sid,authored_event(self.sid,text='word '*n,
                    revision=n,kind='TRANSCRIPT_PARTIAL'))[0]
                self.assertEqual(result['reason_codes'],['SEGMENT_NOT_FINAL'])
                self.assertEqual(result['turn']['transcript_version'],n)
                # A viewing parent must not accidentally reintroduce per-word saves.
                self.assertEqual(app.view(self.sid,include_turns=True)['turns'][-1]['text'],'word '*n)
            checkpoint.assert_not_called()
        self.assertEqual(len(state.decisions),count)
        self.assertEqual(len([e for e in state.events if e['event_type']=='TRANSCRIPT_PARTIAL']),40)
        self.assertNotIn('c1',self.repo.session('stream-fixture',self.sid)['checkpoint']['turns'])
        self.assertIsNone(state.turns['c1']['speaker_confidence'])

    def test_final_and_correction_still_save_immediately_and_partial_never_appears_in_checkpoint(self):
        app=self.app
        app.stream_update(self.sid,authored_event(self.sid,text='I think',kind='TRANSCRIPT_PARTIAL'))
        app.stream_update(self.sid,authored_event(self.sid,text='I think it is twelve.',revision=2))
        saved=self.repo.session('stream-fixture',self.sid)['checkpoint']
        self.assertEqual(saved['turns']['c1']['text'],'I think it is twelve.')
        self.assertFalse(any(e['event_type']=='TRANSCRIPT_PARTIAL' for e in saved['events']))
        app.stream_update(self.sid,authored_event(self.sid,text='Actually, one twelfth.',revision=3,kind='TRANSCRIPT_CORRECTED'))
        saved=self.repo.session('stream-fixture',self.sid)['checkpoint']
        self.assertEqual(saved['turns']['c1']['text'],'Actually, one twelfth.')
        self.assertEqual(saved['turns']['c1']['transcript_version'],3)
        self.assertTrue(saved['invalidations'])
        self.assertEqual(self.service.library()['sources'][0]['text'],'Actually, one twelfth.')

    def test_durable_control_and_delivery_changes_are_not_skipped(self):
        app=self.app
        with patch.object(self.repo,'checkpoint',wraps=self.repo.checkpoint) as checkpoint:
            app.engine.controls(paused=True);app.persist()
            self.assertEqual(checkpoint.call_count,1)
            self.assertTrue(self.repo.session('stream-fixture',self.sid)['checkpoint']['controls']['paused'])
            app.engine.state.presentation_revision+=1
            app.engine.state.presentation_events.append(dict(action='ACK',at_ms=100))
            app.persist();self.assertEqual(checkpoint.call_count,2)
        with self.assertRaises(ValueError):
            app.stream_update(self.sid,authored_event(self.sid,kind='TRANSCRIPT_PARTIAL'))
        self.service.onboard(dict(context_consent_active=False))
        self.assertIsNone(app.engine)

    def test_partial_retry_is_idempotent_and_old_revision_still_rejected(self):
        event=authored_event(self.sid,kind='TRANSCRIPT_PARTIAL')
        self.app.ingest(self.sid,event,include_diagnostics=False)
        self.assertTrue(self.app.ingest(self.sid,event,include_diagnostics=False)['duplicate_event'])
        with self.assertRaises(ValueError):
            self.app.ingest(self.sid,authored_event(self.sid,kind='TRANSCRIPT_PARTIAL'),include_diagnostics=False)

    def test_latest_turn_matches_snapshot_for_overlapping_and_equal_start_times(self):
        state=self.app.engine.state
        for tid,start in [('a',10),('b',4),('c',10),('d',1)]:
            state.append(dict(turn_id=tid,speaker='CHILD',text='An authored phrase.',start_ms=start,end_ms=start+1))
        self.assertEqual(state.latest_turn(),state.snapshot(20)['latest_turn'])
        self.assertEqual(state.latest_turn()['turn_id'],'c')


class GuidanceLifecycleContextTests(unittest.TestCase):
    def test_old_cards_and_plans_are_history_without_claiming_child_progress(self):
        state=ConversationState('context')
        state.display_history=[dict(display_id='old',guidance={'message':'An earlier investigation'},
            issued_at_ms=1,rendered_at_ms=2,retired_at_ms=8,retirement_reason='REASONER_RESOLVED_OR_SUPERSEDED'),
            dict(display_id='current',guidance={'message':'A focused next step'},issued_at_ms=8,rendered_at_ms=9)]
        state.active_card=deepcopy(state.display_history[-1])
        state.learning_history=[dict(opportunity_id='earlier',display_id='old',reviews=[],plan={'opportunity':'Earlier idea'}),
            dict(opportunity_id='now',display_id='current',reviews=[],plan={'opportunity':'Current idea'})]
        snapshot=state.snapshot(12);original=deepcopy(snapshot)
        context=coaching_request_context(snapshot,compact=True)
        self.assertEqual([r['display_state'] for r in context['guidance_history']],['RETIRED','ACTIVE'])
        self.assertEqual([r['display_state'] for r in context['learning_history']],['RETIRED','ACTIVE'])
        self.assertEqual(context['guidance_history'][0]['retired_at_ms'],8)
        self.assertEqual(context['learning_history'][0]['reviews'],[])
        self.assertEqual(snapshot,original)


if __name__=='__main__':unittest.main()
