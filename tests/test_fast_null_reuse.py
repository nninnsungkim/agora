"""Short-lived reuse of an explicit, completed LIVE_CARD null on identical input."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest
from unittest.mock import Mock

from src.ede.fast_card import RecentNull
from src.ede.partial_draft import _NOT_SENT


class FastNullReuseTests(unittest.TestCase):
    def setUp(self):
        self.cache = RecentNull()
        self.send = Mock(return_value={'card': None})
        self.packet = {'state_version': 3, 'session_evidence': [{'turn_id': 'a', 'speaker': 'CHILD', 'text': 'Two?'}]}
        self.options = dict(task='LIVE_CARD', model='fixture', prompt='Speak briefly.', reasoning_effort='low')

    def call(self, time, *, packet=None, options=None, guard=('session-a', 1)):
        return self.cache.for_slot(self.send, guard, time)(packet or self.packet, **(options or self.options))

    def test_only_state_version_can_change_and_hits_do_not_extend_deadline(self):
        self.call(1)
        for time in (2, 4300, 6000):
            self.assertEqual(self.call(time, packet={**self.packet, 'state_version': time}), {'card': None})
        self.call(6001)
        self.call(6002, guard=('session-a', 2))
        self.assertEqual((self.send.call_count, self.cache.hits), (3, 3))

    def test_new_input_or_controls_reach_the_provider(self):
        for key, value in [('session_evidence', [{'turn_id': 'b', 'speaker': 'PARENT', 'text': 'Two?'}]),
                           ('visible_points', ['Who decided?']), ('verified_facts', ['new']),
                           ('family_memory', ['new']), ('plan', {'first_question': 'What might we learn?'})]:
            with self.subTest(key=key):
                self.cache.clear()
                self.call(100)
                self.send.reset_mock()
                self.call(110, packet={**self.packet, key: value})
                self.send.assert_called_once()
        self.call(120, options={**self.options, 'reasoning_effort': 'medium'})
        self.call(125, options={**self.options, 'reasoning_effort': 'medium'}, guard=('session-b', 1))
        self.assertEqual(self.send.call_count, 3)

    def test_errors_holds_and_positive_replies_are_reconsidered(self):
        for reply in (_NOT_SENT, {'card': None, 'extra': True}, {'card': {'message': 'No question mark'}},
                      {'card': {'message': 'Could the result have changed?'}}):
            with self.subTest(reply=reply):
                self.cache.clear()
                self.send.reset_mock()
                self.send.return_value = reply
                self.assertEqual(self.call(100), reply)
                self.assertEqual(self.call(110), reply)
                self.assertEqual(self.send.call_count, 2)
        self.send.side_effect = [TimeoutError(), {'card': None}]
        with self.assertRaises(TimeoutError):
            self.call(120)
        self.assertEqual(self.call(121), {'card': None})
        self.assertEqual(self.cache.hits, 0)

    def test_late_null_cannot_restore_a_cleared_entry(self):
        entered, release = Event(), Event()

        def delayed(*_args, **_kwargs):
            entered.set()
            self.assertTrue(release.wait(2))
            return {'card': None}

        with ThreadPoolExecutor(max_workers=1) as pool:
            work = pool.submit(self.cache.for_slot(delayed, ('session-a', 1), 100), self.packet, **self.options)
            self.assertTrue(entered.wait(2))
            self.cache.clear()
            release.set()
            self.assertEqual(work.result(timeout=2), {'card': None})
        self.call(110)
        self.send.assert_called_once()
        self.assertEqual(self.cache.hits, 0)
