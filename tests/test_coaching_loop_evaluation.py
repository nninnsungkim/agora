import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import URLError

from evaluations.coaching_loop.cases import CASES
from evaluations.coaching_loop.run import run
from src.ede.contracts import empty_feedback_guidance


class CoachingLoopEvaluationTests(unittest.TestCase):
    def test_offline_replay_is_sequential_and_explicitly_synthetic(self):
        with TemporaryDirectory() as td, patch('src.ede.reasoner.urlopen') as network:
            result = run(Path(td) / 'run')
            page = (Path(td) / 'run' / 'review.html').read_text(encoding='utf-8')
        network.assert_not_called()
        self.assertEqual(result['mode'], 'SCRIPTED_FIXTURE_NOT_AI')
        self.assertEqual(result['paid_attempts'], 0)
        self.assertEqual(result['checkpoints_executed'], 24)
        self.assertEqual(result['child_benefit'], 'NOT_MEASURED')
        self.assertIn('Later dialogue is fixed', page)
        for case in result['cases']:
            previous_turns = []
            for row in case['checkpoints']:
                previous_turns.extend(row['new_turns'])
                context = row['context']
                self.assertEqual([turn['text'] for turn in context['session_evidence']],
                                 [turn['text'] for turn in previous_turns])
                self.assertNotIn('draft_target', context)
                self.assertNotIn('fixture_message', json.dumps(context))
                self.assertIsNone(row['provider_output'])
                self.assertEqual(row['telemetry'], [])
                self.assertIsNone(row['candidate']['error'])
            self.assertEqual([row['status'] for row in case['checkpoints']],
                             ['DELIBERATE_WAIT', 'DELIBERATE_WAIT', 'CARD', 'DELIBERATE_WAIT', 'DELIBERATE_WAIT', 'CARD'])
            after_card = case['checkpoints'][3]
            history = after_card['context']['learning_history']
            self.assertGreaterEqual(len(history), 2)
            self.assertTrue(all('_seen_turn_ids' not in record for record in history))
            observed = after_card['learning_history'][-1]['reviews'][-1]
            self.assertEqual(observed['causal_effect'], 'NOT_ESTABLISHED')
            self.assertTrue(observed['parent_use_turn_ids'])
            delivery = case['checkpoints'][2]['visible_card']['rendered_at_ms']
            self.assertGreater(after_card['new_turns'][0]['start_ms'], delivery)
            self.assertEqual(case['checkpoints'][2]['synthetic_render_ack']['interpretation'],
                             'RENDER_CONFIRMATION_NOT_READ_OR_USED')

    def test_budget_is_global_across_sessions_and_real_adapter_is_audited(self):
        requests = []

        def fake_http(request, **kwargs):
            body = json.loads(request.data)
            context = json.loads(body['input'])
            requests.append(body)
            output = empty_feedback_guidance(context)
            output['speaker_assignments'] = []
            payload = dict(status='completed', model=body['model'], id='fixture-http',
                output=[dict(content=[dict(type='output_text', text=json.dumps(output))])])
            return io.BytesIO(json.dumps(payload).encode())

        with TemporaryDirectory() as td, patch.dict(os.environ, {'OPENAI_API_KEY': 'test-only'}), \
                patch('src.ede.reasoner.urlopen', side_effect=fake_http):
            prompt = Path(td) / 'fixture-prompt.txt'
            prompt.write_text('Offline transport test.', encoding='utf-8')
            result = run(Path(td) / 'run', allow_paid_api=True, max_calls=7, prompt_path=prompt)
            saved = json.loads((Path(td) / 'run' / 'audit.json').read_text(encoding='utf-8'))
        self.assertEqual(len(requests), 7)
        self.assertEqual(saved['paid_attempts'], 7)
        self.assertEqual([len(case['checkpoints']) for case in result['cases'] if case['checkpoints']], [6, 1])
        self.assertEqual(result['stop_reason'], 'GLOBAL_CALL_BUDGET_REACHED')
        for body in requests:
            self.assertFalse(body['store'])
            self.assertNotIn('tools', body)
        for case in result['cases']:
            for row in case['checkpoints']:
                self.assertEqual(len(row['telemetry']), 1)
                self.assertEqual(row['provider_output']['schema_version'], 'guidance.v1.4')
                self.assertIsNone(row['fixture_output'])
                self.assertEqual(row['status'], 'DELIBERATE_WAIT')

    def test_repeat_network_failure_stops_without_fallback_or_calling_remaining_cases(self):
        with TemporaryDirectory() as td, patch.dict(os.environ, {'OPENAI_API_KEY': 'test-only'}), \
                patch('src.ede.reasoner.urlopen', side_effect=URLError('synthetic outage')) as network:
            prompt = Path(td) / 'fixture-prompt.txt'
            prompt.write_text('Offline transport test.', encoding='utf-8')
            result = run(Path(td) / 'run', allow_paid_api=True, prompt_path=prompt)
            page = (Path(td) / 'run' / 'review.html').read_text(encoding='utf-8')
        self.assertEqual(network.call_count, 2)
        self.assertEqual(result['paid_attempts'], 2)
        self.assertEqual(result['stop_reason'], 'TWO_CONSECUTIVE_ERRORS_NO_RETRY_OR_FALLBACK')
        for row in result['cases'][0]['checkpoints']:
            self.assertEqual(row['status'], 'ERROR')
            self.assertIsNone(row['provider_output'])
            self.assertIsNone(row['fixture_output'])
        self.assertIn('PROVIDER_CONNECTION_ERROR', page)

    def test_budget_limits_and_existing_artifacts_are_protected(self):
        with TemporaryDirectory() as td:
            for invalid in (0, 25, -1):
                with self.assertRaises(ValueError):
                    run(Path(td) / 'bad', max_calls=invalid)
            output = Path(td) / 'run'
            run(output, max_calls=1)
            with self.assertRaises(FileExistsError):
                run(output, max_calls=1)

    def test_draft_cases_cover_independent_progress_stall_and_later_observation(self):
        self.assertEqual(len(CASES), 4)
        for case in CASES:
            checkpoints = case['checkpoints']
            self.assertEqual(len(checkpoints), 6)
            self.assertEqual(checkpoints[0]['draft_target'], 'WAIT')
            self.assertEqual(checkpoints[2]['draft_target'], 'OPPORTUNITY')
            self.assertIsNotNone(checkpoints[3]['fixture_review'])
            self.assertEqual(checkpoints[4]['draft_target'], 'WAIT')


if __name__ == '__main__':
    unittest.main()
