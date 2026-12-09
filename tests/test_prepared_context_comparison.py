"""Offline plumbing only; authored/replayed responses are not new AI results."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evaluations.family_context import compare_prepared_context as comparison
from evaluations.speech_pilot.fixed_coach import dump, read
from src.ede.contracts import empty_attentive_guidance
from tests.archive_fixtures import requires_archive


@requires_archive('reports/context-input-audit-20261121/2-original-coaching-snapshot.json')
class PreparedContextComparisonTests(unittest.TestCase):
    def test_nine_transports_freeze_preparation_before_any_learner_snapshot(self):
        sent = []
        output = dict(investigations=[dict(distinction='Fixture distinction '+str(i),
            compare='Imagine fixture comparison '+str(i), leave_to_child='Choose what to test.',
            skip_when='This comparison is already being explored.') for i in range(3)])

        def respond(request, **options):
            body = json.loads(request.data)
            packet = json.loads(body['input'])
            sent.append(body)
            if len(sent) == 1:
                result = deepcopy(output)
            else:
                result = dict(empty_attentive_guidance(packet), speaker_assignments=[],
                              guidance_change=None, prepared_investigation_id=None)
            response = BytesIO(json.dumps(dict(status='completed', id='OFFLINE_TRANSPORT_FIXTURE',
                model='OFFLINE_TRANSPORT_FIXTURE', usage={}, output=[dict(content=[dict(
                    type='output_text', text=json.dumps(result))])])).encode())
            response.headers = {'Content-Type': 'application/json'}
            return response

        with TemporaryDirectory() as directory:
            out = Path(directory)
            dump(out/'request-budget.json', dict(approved_requests=9, attempts=[]))
            with patch.object(comparison, 'secret', return_value='OFFLINE_NO_KEY'), \
                    patch.dict('os.environ', {'EDE_STREAM': '0'}), \
                    patch.object(comparison.transport, 'urlopen', respond), redirect_stdout(StringIO()):
                comparison.run(out)
            result = read(out/'result.json')
            self.assertEqual(result['status'], 'COMPLETED')
            self.assertEqual(result['attempts'], 9)
            self.assertEqual(result['wire_requests'], 9)
            self.assertEqual(len(sent), 9)
            prep = json.loads(sent[0]['input'])
            self.assertNotIn('session_evidence', prep)
            self.assertNotIn('guidance_history', prep)
            freeze = read(out/'frozen-preparation.json')
            self.assertTrue(freeze['frozen_before_all_coaching_requests'])
            self.assertEqual([row['arm'] for row in result['responses']], list(comparison.COACH_ORDER))
            for arm, body in zip(comparison.COACH_ORDER, sent[1:]):
                packet = json.loads(body['input'])
                material = packet.pop('prepared_investigations')
                self.assertEqual(material['already_offered'], [])
                self.assertEqual(material['available'], freeze['material'] if arm == 'PREPARED' else [])
                self.assertEqual([(t['text'], t['speaker']) for t in packet['session_evidence']],
                                 [(t['text'], t['speaker']) for t in read(comparison.paired.SOURCE)['session_evidence']])
                self.assertEqual(packet['guidance_history'], [])
                self.assertIn('prepared_investigation_id', body['text']['format']['schema']['properties'])
            self.assertEqual(freeze['sha256'], result['preparation']['sha256'])

    def test_existing_selector_accepts_known_prepared_id_without_new_product_rules(self):
        base, _ = comparison.normalized_common_snapshot(read(comparison.paired.SOURCE))
        pool = [dict(id='fixture-prepared-id', distinction='Fixture distinction',
                     compare='Fixture comparison', leave_to_child='Decide.', skip_when='Already addressed.')]
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'OFFLINE_NO_KEY'}):
            reasoner = comparison.PoolReasoner(pool, allow_paid_api=True, max_calls=1,
                model='gpt-6.1-terra', context_enabled=True, enable_search=False,
                deep_nudges=False, evidence_review=False)
        output = read(comparison.paired.SOURCE.parent/'request-2-output.json')['output']
        output = dict(output, prepared_investigation_id=pool[0]['id'])
        with patch.object(reasoner.provider, 'request', return_value=output):
            result = reasoner.reason(base)
        self.assertEqual(reasoner.prepared_investigation_id, pool[0]['id'])
        self.assertEqual(result['guidance']['message'], output['guidance']['message'])


if __name__ == '__main__':
    unittest.main()
