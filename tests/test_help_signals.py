import unittest

from src.ede.child_signals import child_signal


class HelpSignalsTests(unittest.TestCase):
    def test_standalone_hesitation_and_requests(self):
        for words in ('음…', '그러니까...', '어… 몰라', '음… 잘 모르겠어.', '아 진짜 어렵다',
                      '힌트 좀 줘', 'Um… I don’t know.', "I can't figure it out", 'No idea.'):
            with self.subTest(words=words):
                self.assertEqual(child_signal(words), 'HELP_REQUEST')

    def test_child_continues_or_ends_activity(self):
        for words in ('음, 나는 기차가 더 좋아', '음… 나는 다른 방법으로 할래', '그러니까… 선을 바꿔 보자.',
                      'No idea is too silly.', "I can't figure it out, but I'll try the other side."):
            with self.subTest(words=words):
                self.assertIsNone(child_signal(words))
        self.assertEqual(child_signal('음… 이제 그만할래'), 'CLOSE')
