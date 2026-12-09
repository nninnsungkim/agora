import unittest
from unittest.mock import Mock

from evaluations.coaching_loop.lunch_source import lunch_case, lunch_schedule
from evaluations.coaching_loop.lunch_replay import preserve_partial_screen
from evaluations.coaching_loop.lunch_window import Continuation, WindowCapture, TARGET_TEXT
from src.ede.engine import Engine
from src.ede.reasoner import ProviderError
from src.ede.state import ConversationState
from tests.archive_fixtures import requires_archive


requires_school_lunch_turns = requires_archive('reports/family-dialogue-review/school-lunch-turns.md')


class LunchContinuationTests(unittest.TestCase):
    @requires_school_lunch_turns
    def test_no_prior_cards_and_no_missing_or_future_source_turns(self):
        case = Continuation.protocol(lunch_case(), 6)
        anchor = 20150
        state = ConversationState('family')
        state.controls['consent_active'] = True
        history = Continuation.load_history(case, Engine(state), 'family', anchor, anchor+571400)
        self.assertEqual(history, 95)
        self.assertFalse(state.display_history or state.decisions)
        original = lunch_schedule(case, 'family', anchor)
        live = Continuation.schedule(case, 'family', anchor)
        self.assertEqual(live, original[history:])
        self.assertEqual([t[0]-anchor for t in live[:2]], [572000, 619000])
        for event,(release,payload) in zip(state.events, original):
            self.assertEqual(event['received_at_ms'], release)
            self.assertEqual({k:event[k] for k in payload}, payload)
        self.assertEqual(state.turns['t95']['speaker'], 'UNKNOWN')
        self.assertIsNone(state.turns['t95']['speaker_id'])
        self.assertNotIn('t96', state.turns)

    def test_wrong_first_request_refused_before_provider_or_reservation(self):
        for tid, ids, task in [('t95',['t95'],'COACHING'),
                               ('t96',['t96','t97'],'COACHING'),
                               ('t96',['t96'],'DISCUSSION_SCOPE')]:
            provider = Mock()
            capture = WindowCapture(provider)
            capture.run={'requests':[]}
            with self.subTest(tid=tid,task=task):
                with self.assertRaisesRegex(ProviderError,'NO_SEND'):
                    capture.request(dict(latest_turn_id=tid,session_evidence=[
                        dict(turn_id=t,text=TARGET_TEXT,speaker='CHILD') for t in ids]),task=task)
                provider.request.assert_not_called()
                self.assertEqual(capture.run['requests'],[])

    @requires_school_lunch_turns
    def test_budget_ceiling_applies_before_source_delivery(self):
        with self.assertRaises(ValueError):
            Continuation.protocol(lunch_case(), 7)

    def test_partial_failure_keeps_only_glances_already_sampled_in_live_page(self):
        page = Mock()
        page.evaluate.return_value = {'transitions':[{'frame_ms':200,'stack':[]}],
                                      'glances':[{'id':'d1','delta_ms':10000}]}
        audit = {}
        preserve_partial_screen(audit, page, ['preceding page error'])
        self.assertIs(audit['screen'], page.evaluate.return_value)
        self.assertTrue(audit['partial_screen_before_close'])
        self.assertEqual(audit['browser_errors_before_failure'],['preceding page error'])
        preserve_partial_screen(audit, page, [])
        page.evaluate.assert_called_once_with('window.lunchScreen')

    def test_unavailable_page_preserves_original_failure(self):
        page = Mock()
        page.evaluate.side_effect = RuntimeError('already closed')
        audit = {'error':'provider timeout'}
        preserve_partial_screen(audit, page, [])
        self.assertEqual(audit['error'],'provider timeout')
        self.assertEqual(audit['partial_screen_capture_error'],'RuntimeError')
        self.assertNotIn('screen',audit)
