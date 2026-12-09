import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import URLError

from evaluations.coaching_quality.run import run
from evaluations.coaching_quality.score import score
from src.ede.contracts import empty_context_guidance


class CoachingComparisonTests(unittest.TestCase):
    def test_originality_comparison_isolates_the_live_instructions(self):
        with TemporaryDirectory() as td:
            path = Path(td) / 'run'
            audit = run(path, seed=7, experiment='originality')
            baseline = (path / 'private' / 'current.txt').read_text(encoding='utf-8')
            variant = (path / 'private' / 'experimental.txt').read_text(encoding='utf-8')
            live = (Path(__file__).resolve().parents[1] / 'src/ede/guided_coaching_prompt.txt').read_text(encoding='utf-8')
        self.assertEqual(variant, live)
        before, section = variant.split('ORIGINALITY IN THE CONVERSATION\n', 1)
        _, after = section.split('READ THE CONTEXT\n', 1)
        self.assertEqual(baseline, before + 'READ THE CONTEXT\n' + after)
        self.assertEqual([case['target'] for case in audit['cases']], [
            'WAIT', 'RECOGNITION', 'WAIT', 'RECOGNITION', 'ELICIT_CONSTRAINT_SHIFT', 'ELICIT_PERSPECTIVE'])
        self.assertTrue(all(result['status'] == 'NOT_RUN'
                            for case in audit['cases'] for result in case['results'].values()))

    def test_matched_real_adapter_path_with_mocked_http(self):
        requests = []

        def provider(req, **kwargs):
            body = json.loads(req.data)
            requests.append(body)
            context = json.loads(body['input'])
            output = empty_context_guidance(context)
            output['speaker_assignments'] = []
            latest_id = context['latest_turn']['turn_id']
            case = context['session_id'][-2:]
            if case == '02':
                output['guidance'] = dict(message='Try one car on both ramps.', confidence='HIGH', evidence_turn_ids=[latest_id])
            if case == '03':
                output['guidance'] = dict(message='The comparison mattered here.', confidence='LOW', evidence_turn_ids=[latest_id])
            if case == '04':
                output['guidance'] = dict(message='Use the orange to show the sunlit half from different angles.',
                    confidence='HIGH', evidence_turn_ids=[latest_id])
                output['safeguards'].update(requires_verified_knowledge=True, knowledge_source_ids=['nasa-moon-phases'])
            if case == '05':
                output['guidance'] = dict(message='Try the closer support spacing from the last bridge test.',
                    confidence='HIGH', evidence_turn_ids=[latest_id])
                output['safeguards']['context_source_ids'] = ['ctx:bridge-span']
                output['retire_display_id'] = context['active_guidance']['display_id']
            if case == '06':
                raise URLError('fixture outage')
            payload = dict(id='mock', status='completed', model=body['model'], output=[dict(output=[], content=[
                dict(type='output_text', text=json.dumps(output))])])
            return io.BytesIO(json.dumps(payload).encode())

        with TemporaryDirectory() as td, patch.dict(os.environ, {'OPENAI_API_KEY': 'test-only'}), \
                patch('src.ede.reasoner.urlopen', side_effect=provider):
            path = Path(td) / 'run'
            audit = run(path, real_model=True, seed=7)
            html = (path / 'blind' / 'review.html').read_text(encoding='utf-8')
        self.assertEqual(len(requests), 12)
        self.assertEqual(sum(row['labels']['A'] == 'experimental' for row in audit['cases']), 3)
        for i in range(0, len(requests), 2):
            a, b = (dict(item) for item in requests[i:i+2])
            self.assertNotEqual(a.pop('instructions'), b.pop('instructions'))
            self.assertEqual(a, b)
            self.assertFalse(a['store'])
            self.assertNotIn('tools', a)
        outcomes = [row['results']['current'] for row in audit['cases']]
        self.assertEqual([row['status'] for row in outcomes], ['WAIT','CARD','WITHHELD','CARD','CARD','ERROR'])
        self.assertFalse(outcomes[1]['decision']['displayed'])
        self.assertEqual(outcomes[3]['card']['knowledge_sources'][0]['source_id'], 'nasa-moon-phases')
        self.assertEqual(outcomes[4]['card']['context_sources'][0]['revision'], 2)
        self.assertIn('href="#02-t8"', html)
        self.assertIn('Model request failed', html)
        self.assertIn('Coach chose to wait', html)
        self.assertIn('No new card: safeguards or prerequisites', html)
        self.assertNotIn('The comparison mattered here.', html)  # Low-confidence text was withheld.
        self.assertNotIn('EXPERIMENT: THE NEXT USEFUL MOVE', html)

    def test_gate_requires_human_evidence_and_does_not_score_failed_attempt_as_wait(self):
        cases = [dict(id=str(i), target='WAIT' if i < 2 else 'OPPORTUNITY',
            labels={'A':'experimental','B':'current'}, results={arm:dict(status='WAIT' if i < 2 else 'CARD')
                for arm in ('experimental','current')}) for i in range(6)]
        audit = dict(real_model=True, run_id='test', cases=cases)
        review = dict(schema_version='coaching.blind-review.v1', run_id='test', selections={})
        self.assertEqual(score(audit, review)['status'], 'INCONCLUSIVE')
        for i, case in enumerate(cases):
            review['selections'][case['id']] = dict(preference='tie' if i < 2 else 'A',
                timing='wait' if i < 2 else 'opportunity', A=dict(quality='yes', guardrails='clear'))
        self.assertEqual(score(audit, review)['status'], 'ADVANCE_TO_LARGER_TEST')
        review['selections']['4']['A']['guardrails'] = 'agency'
        self.assertEqual(score(audit, review)['status'], 'DO_NOT_ADVANCE')
        cases[0]['results']['experimental']['status'] = 'ERROR'
        result = score(audit, review)
        self.assertEqual(result['status'], 'INCONCLUSIVE')
        self.assertEqual(result['silence_controls'], 1)
