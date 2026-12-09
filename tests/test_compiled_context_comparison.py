"""Control/citation/transport checks, never evidence of coaching quality."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import URLError

from evaluations.family_context import compare_compiled_context as comparison
from evaluations.speech_pilot.fixed_coach import dump, read
from src.ede.contracts import empty_attentive_guidance, validate_guidance
from tests.archive_fixtures import requires_archive


@requires_archive(comparison.SOURCE)
class CompiledContextComparisonTests(unittest.TestCase):
    def test_provider_error_preserves_original_cause_and_stops_without_retry(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            dump(out/'request-budget.json', dict(approved_requests=8, attempts=[]))
            with patch.object(comparison, 'secret', return_value='OFFLINE_NO_KEY'), \
                    patch.object(comparison.transport, 'urlopen', side_effect=URLError('OFFLINE_FAILURE')), \
                    redirect_stdout(StringIO()):
                with self.assertRaisesRegex(ValueError, 'Stop on provider/budget failure'):
                    comparison.run(out)
            result = read(out/'result.json')
            self.assertEqual(result['status'], 'FAILED')
            self.assertEqual(result['attempts'], 1)
            self.assertEqual(result['wire_requests'], 1)
            self.assertFalse(result['responses'][0]['model_response_received'])
            self.assertEqual(result['responses'][0]['provider_error'], 'PROVIDER_CONNECTION_ERROR')
            self.assertFalse((out/'request-1-output.json').exists())
            self.assertTrue((out/'request-1-telemetry.json').exists())

    def test_snapshot_and_both_arms_preserve_identical_evidence_and_controls(self):
        base = read(comparison.SOURCE)
        raw, compiled = [comparison.condition(base, arm) for arm in ('RAW', 'COMPILED')]
        comparison.assert_single_difference(raw, compiled)
        self.assertEqual(comparison.state_from_snapshot(raw).snapshot(raw['now_ms']), raw)
        self.assertEqual(comparison.state_from_snapshot(compiled).snapshot(compiled['now_ms']), compiled)
        for key in ('session_evidence', 'historical_evidence', 'context_source_manifest',
                    'controls', 'session_brief', 'display_history', 'learning_history'):
            self.assertEqual(raw[key], compiled[key])
        self.assertEqual(raw['family_context'], [])
        self.assertEqual(len(compiled['family_context']), 1)

    def test_raw_arm_can_cite_same_valid_sources_without_relaxing_revision_guards(self):
        base = read(comparison.SOURCE)
        cid = base['context_source_manifest'][0]['context_source_id']
        result = empty_attentive_guidance(base)
        result['safeguards']['context_source_ids'] = [cid]
        for arm in ('RAW', 'COMPILED'):
            snapshot = comparison.condition(base, arm)
            validate_guidance(result, snapshot)
            damaged = deepcopy(snapshot)
            damaged['historical_evidence'][0]['revision'] += 1
            with self.assertRaisesRegex(ValueError, 'HISTORICAL_SOURCE_REVISION_MISMATCH'):
                validate_guidance(result, damaged)

    def test_eight_fresh_isolated_requests_have_only_one_wire_difference_offline(self):
        sent = []

        def respond(request, **options):
            body = json.loads(request.data)
            packet = json.loads(body['input'])
            sent.append(body)
            result = dict(empty_attentive_guidance(packet), speaker_assignments=[], guidance_change=None)
            response = BytesIO(json.dumps(dict(status='completed', id='OFFLINE_TRANSPORT_FIXTURE',
                model='OFFLINE_TRANSPORT_FIXTURE', usage={}, output=[dict(content=[dict(
                    type='output_text', text=json.dumps(result))])])).encode())
            response.headers = {'Content-Type': 'application/json'}
            return response

        with TemporaryDirectory() as directory:
            out = Path(directory)
            dump(out/'request-budget.json', dict(approved_requests=8, attempts=[]))
            with patch.object(comparison, 'secret', return_value='OFFLINE_NO_KEY'), \
                    patch.dict('os.environ', {'EDE_STREAM': '0'}), \
                    patch.object(comparison.transport, 'urlopen', respond), redirect_stdout(StringIO()):
                comparison.run(out)
            result = read(out/'result.json')
            self.assertEqual(result['status'], 'COMPLETED')
            self.assertEqual(result['wire_requests'], 8)
            self.assertEqual([row['arm'] for row in result['responses']], list(comparison.ORDER))
            self.assertTrue(all(row['decision'] == 'WAIT' for row in result['responses']))
            self.assertEqual(len(sent), 8)
            packets = [json.loads(row['input']) for row in sent]
            for packet in packets:
                self.assertEqual(packet['guidance_history'], [])
                self.assertEqual(packet['learning_history'], [])
            self.assertEqual([bool(p['family_context']) for p in packets],
                             [arm == 'COMPILED' for arm in comparison.ORDER])
            for body in sent:
                self.assertFalse(body['store'])
                self.assertNotIn('previous_response_id', body)


if __name__ == '__main__':
    unittest.main()
