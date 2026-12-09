"""Chronology and paid-call accounting, not simulated model-quality evidence."""
from copy import deepcopy
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout

from evaluations.family_context import inquiry_context_comparison as comparison
from evaluations.speech_pilot.fixed_coach import dump, read
from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from tests.archive_fixtures import requires_archive


@requires_archive(comparison.SOURCE)
class InquiryContextComparisonTests(unittest.TestCase):
    def test_startup_mismatch_is_detected_before_any_paid_request(self):
        protocol=read(comparison.SOURCE)
        pack=dict(records=[],evidence=[],source_manifest=[],version='offline')
        snapshot=comparison.snapshot(protocol,pack,comparison.MOMENTS[0][1])
        snapshot['knowledge_context']=dict(mode='ON_DEMAND_SEARCH',status='NOT_CONFIGURED',
                                          review_status='NOT_VERIFIED',notes=[])
        with patch.dict('os.environ',{'OPENAI_API_KEY':'OFFLINE_NO_KEY'}):
            coach=GuidedReasoner(allow_paid_api=True,max_calls=1,enable_search=False)
        class NoCalls:
            def wrap(self,*args):pass
        with TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError,'before dispatch'):
            comparison.paired.coaching_trial(snapshot,coach,NoCalls(),Path(directory),'FIXTURE',0)
        self.assertEqual(coach.provider.calls,0)

    def test_real_dialogue_is_split_chronologically_without_future_answer_or_fake_confidence(self):
        protocol = read(comparison.SOURCE)
        repo, service = comparison.setup_store(protocol)
        self.addCleanup(repo.close)
        self.addCleanup(service.close)
        inputs = repo.job_input(repo.claim_job(comparison.FAMILY))
        originals = inputs['sources']
        self.assertEqual(len(originals), 58)
        self.assertTrue(any('sixteen' in row['text'] for row in originals))
        self.assertTrue(any('fifty six' in row['text'] for row in originals))
        self.assertTrue(all(row['data']['asr_confidence'] is None for row in originals))
        pack = dict(records=[], evidence=originals, source_manifest=[], version='offline-fixture')
        preparation = comparison.prepare_input(protocol, pack)
        # Opaque IDs and recorded_at microseconds can coincidentally contain
        # these digits; inspect the actual source/setup words for future leaks.
        words = ' '.join(row['text'] for row in preparation['historical_evidence'])
        words += preparation['session_brief']['opening']
        self.assertNotIn('326', words)
        self.assertNotIn('324', words)
        for _, cutoff in comparison.MOMENTS:
            snapshot = comparison.snapshot(protocol, pack, cutoff)
            self.assertTrue(all(turn['end_ms'] <= cutoff for turn in snapshot['session_evidence']))
            self.assertTrue(all(turn['start_ms'] >= comparison.CURRENT_START
                                for turn in snapshot['session_evidence']))
            self.assertNotIn('324', ' '.join(turn['text'] for turn in snapshot['session_evidence']))
            self.assertFalse(snapshot['display_history'])
            with patch.dict('os.environ', {'OPENAI_API_KEY':'OFFLINE_NO_KEY'}):
                reasoner=GuidedReasoner(allow_paid_api=True,max_calls=1,enable_search=False)
            state=comparison.paired.state_from_snapshot(snapshot)
            engine=Engine(state,reasoner)
            try:
                self.assertEqual(state.snapshot(cutoff),snapshot,
                    'Engine startup must not change the snapshot dependency fence')
            finally:
                engine.close()
        self.assertEqual(protocol['source']['setting'], 'TUTOR_STUDENT_NOT_PARENT_CHILD')

    def test_complete_eighteen_request_wire_has_real_compiler_and_identical_pair_inputs(self):
        sent = []

        def respond(request, **options):
            body = json.loads(request.data)
            packet = json.loads(body['input'])
            sent.append(deepcopy(packet))
            if len(sent) == 1:
                learner = next(row for row in packet['sources'] if 'eight times eight is sixteen' in row['text'].lower())
                tutor = next(row for row in packet['sources'] if "It's sixty four" in row['text'])
                result = dict(entities=[], claims=[dict(subject_id=None,
                    entity_id=comparison.PAST_SESSION, kind='SESSION_SUMMARY', basis='OBSERVED',
                    text='The learner said eight times eight was sixteen; the tutor later supplied sixty four. '
                         'The recorded segment does not establish how the learner calculated it.',
                    source_refs=[dict(source_id=row['id'], revision=row['revision']) for row in (learner,tutor)],
                    valid_from=None, valid_to=None)], links=[], supersedes=[])
            elif len(sent) == 2:
                result = dict(investigations=[dict(distinction='Offline fixture distinction '+str(i),
                    compare='Imagine offline comparison '+str(i), leave_to_child='Choose a way to check.',
                    skip_when='The learner is already making this comparison.') for i in range(3)])
            else:
                result = dict(empty_attentive_guidance(packet), speaker_assignments=[],
                              guidance_change=None, prepared_investigation_id=None)
            response = BytesIO(json.dumps(dict(status='completed', id='OFFLINE_TRANSPORT_FIXTURE',
                model='OFFLINE_TRANSPORT_FIXTURE', usage={}, output=[dict(content=[dict(
                    type='output_text', text=json.dumps(result))])])).encode())
            response.headers = {'Content-Type':'application/json'}
            return response

        with TemporaryDirectory() as directory:
            out = Path(directory)
            dump(out/'request-budget.json',dict(approved_requests=18, attempts=[]))
            with patch.object(comparison, 'secret', return_value='OFFLINE_NO_KEY'), \
                    patch.dict('os.environ', {'EDE_STREAM':'0'}), \
                    patch.object(comparison.transport,'urlopen',respond), redirect_stdout(StringIO()):
                comparison.run(out)
            result = read(out/'result.json')
            self.assertEqual(result['status'],'COMPLETED')
            self.assertEqual(result['attempts'],18)
            self.assertEqual(result['wire_requests'],18)
            self.assertTrue(result['soniox_governor_unchanged'])
            self.assertEqual(len(result['responses']),16)
            self.assertEqual([row['arm'] for row in read(out/'request-budget.json')['attempts']],
                             list(comparison.ORDER))
            self.assertTrue(read(out/'frozen-preparation.json')['frozen_before_all_coaching'])
            for cell, packet in zip(comparison.CELLS,sent[2:]):
                task, moment, arm, _ = cell
                self.assertEqual(packet['prepared_investigations']['available'],
                    read(out/'frozen-preparation.json')['material'] if arm=='PREPARED' else [])
                self.assertEqual(bool(packet['family_context']),arm!='RAW')
                self.assertTrue(packet['historical_evidence'])
                self.assertTrue(packet['context_source_manifest'])
                self.assertNotIn('324',' '.join(t['text'] for t in packet['session_evidence']))

            # An interrupted request counts. Continue only the seven never
            # attempted cells; do not retry the missing first current cell.
            parent_ledger=read(out/'request-budget.json')
            parent_ledger['attempts']=parent_ledger['attempts'][:11]
            dump(out/'request-budget.json',parent_ledger)
            continuation=out/'continuation'
            continuation.mkdir()
            dump(continuation/'request-budget.json',dict(approved_requests=7,attempts=[]))
            def continue_response(request, **options):
                packet=json.loads(json.loads(request.data)['input'])
                result=dict(empty_attentive_guidance(packet),speaker_assignments=[],
                            guidance_change=None,prepared_investigation_id=None)
                response=BytesIO(json.dumps(dict(status='completed',id='OFFLINE_FIXTURE',usage={},
                    output=[dict(content=[dict(type='output_text',text=json.dumps(result))])])).encode())
                response.headers={'Content-Type':'application/json'}
                return response
            with patch.object(comparison,'secret',return_value='OFFLINE_NO_KEY'), \
                    patch.dict('os.environ',{'EDE_STREAM':'0'}), \
                    patch.object(comparison.transport,'urlopen',continue_response),redirect_stdout(StringIO()):
                comparison.continue_preparation(out,continuation)
            recovered=read(continuation/'result.json')
            self.assertEqual(recovered['status'],'COMPLETED')
            self.assertEqual(recovered['attempts'],7)
            self.assertEqual(len(recovered['responses']),7)


if __name__=='__main__':
    unittest.main()
