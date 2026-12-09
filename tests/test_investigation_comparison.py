"""The implicit-topic replay alters one turn and uses independent request caps."""
from hashlib import sha256
import unittest
from unittest.mock import patch

from evaluations.coaching_loop.investigation_comparison import (
    GENERATION_LIMIT, MAX_GENERATION_LIMIT, MAX_SCOPE_LIMIT, PIVOT_OPENERS, SCOPE_LIMIT, TRANSFER_CASES,
    ScopeCapture, protocols, run, transcript_schedule, validate_replay,
)
from src.ede.reasoner import ProviderError


class StubProvider:
    context = dict(case_id='replay', artifact_folder='offline')
    telemetry = []

    def request(self, value, *, task):
        return {'task': task}


class ImplicitReplayTests(unittest.TestCase):
    def test_implicit_default_budget_allows_five_slots_one_refresh_and_seven_checks(self):
        self.assertEqual((GENERATION_LIMIT, SCOPE_LIMIT), (6, 7))
        self.assertEqual((GENERATION_LIMIT + SCOPE_LIMIT) * 2, 26)

    def test_only_implicit_replays_can_use_explicit_caps_up_to_eight_and_ten(self):
        self.assertEqual((MAX_GENERATION_LIMIT, MAX_SCOPE_LIMIT), (8, 10))
        overrides = dict(generation_limit=8, scope_limit=10)
        with patch('evaluations.coaching_loop.investigation_comparison.protocols',
                   side_effect=RuntimeError('Replay setup reached')):
            with self.assertRaisesRegex(RuntimeError, 'Replay setup reached'):
                run(None, fixture=True, implicit_retest=True, **overrides)
        with self.assertRaisesRegex(ValueError, 'Separate budgets require --implicit-retest'):
            run(None, fixture=True, **overrides)
        for overrides in (dict(generation_limit=9), dict(scope_limit=11)):
            with self.assertRaisesRegex(ValueError, 'at most 8 generation and 10 scope'):
                run(None, fixture=True, implicit_retest=True, **overrides)

    def test_implicit_replay_removes_only_the_turn_seven_opener(self):
        sha_before = sha256(TRANSFER_CASES.read_bytes()).hexdigest()
        before = protocols(TRANSFER_CASES)
        after = protocols(TRANSFER_CASES, implicit=True)
        self.assertEqual(len(after), 2)
        for original, edited in zip(before, after, strict=True):
            self.assertEqual(edited['id'], original['id'])
            self.assertEqual(edited['screen_samples_ms'], original['screen_samples_ms'])
            self.assertEqual(edited['source_turns'][:6], original['source_turns'][:6])
            self.assertEqual(edited['source_turns'][7:], original['source_turns'][7:])
            original_turn = original['source_turns'][6]
            suffix = original_turn['text'].removeprefix(PIVOT_OPENERS[original['id']])
            expected = dict(original_turn, text=suffix[0].upper() + suffix[1:])
            final = next(event for _, event in transcript_schedule(edited, 'test', 0)
                         if event['turn_id'] == 't7' and event['event_type'] == 'TRANSCRIPT_FINAL')
            self.assertEqual(edited['source_turns'][6], expected)
            self.assertEqual(final['text'], expected['text'])
            self.assertEqual(final['end_ms'], expected['end_ms'])
        self.assertEqual(sha256(TRANSFER_CASES.read_bytes()).hexdigest(), sha_before)

    def test_scope_has_a_separate_cap_and_blocked_attempts_are_logged(self):
        audit = {'runs': []}
        capture = ScopeCapture(StubProvider(), audit, lambda: None, generation_limit=2, scope_limit=1)
        capture.run = {'requests': []}
        capture.clock = lambda: 42
        self.assertEqual(capture.request({}, task='DISCUSSION_SCOPE'), {'task': 'DISCUSSION_SCOPE'})
        with self.assertRaisesRegex(ProviderError, 'CALL_BUDGET_EXHAUSTED'):
            capture.request({}, task='DISCUSSION_SCOPE')
        for _ in range(2):
            self.assertEqual(capture.request({}, task='COACHING'), {'task': 'COACHING'})
        with self.assertRaisesRegex(ProviderError, 'CALL_BUDGET_EXHAUSTED'):
            capture.request({}, task='COACHING')
        self.assertEqual([r['task'] for r in capture.run['requests']], ['DISCUSSION_SCOPE', 'COACHING', 'COACHING'])
        self.assertEqual(capture.run['budget_blocks'], [dict(at_ms=42, task='DISCUSSION_SCOPE'), dict(at_ms=42, task='COACHING')])

    def test_replay_flags_scope_requests_with_unreceived_turns(self):
        case = protocols(TRANSFER_CASES, implicit=True)[0]
        scheduled = transcript_schedule(case, 'test', 0)
        pivot_end = case['source_turns'][6]['end_ms']
        scope_request = dict(task='DISCUSSION_SCOPE', started_at_ms=pivot_end, input=dict(
            previous_turns=[{'turn_id': 't6'}], new_turns=[{'turn_id': 't7'}]))
        row = dict(final_transcript=case['source_turns'], feed=[dict(event=event) for _, event in scheduled],
                   events=[dict(event, received_at_ms=when) for when, event in scheduled],
                   requests=[scope_request], delivery_metrics=[], preloaded_turn_count=0)
        self.assertTrue(all(validate_replay(row, case).values()))
        scope_request['started_at_ms'] -= 1
        self.assertFalse(validate_replay(row, case)['no_future_scope_evidence'])
