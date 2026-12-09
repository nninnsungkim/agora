"""Offline regression checks for a matched, bounded real-model study harness."""
from contextlib import ExitStack, redirect_stdout
from io import StringIO
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from evaluations.coaching_loop import family_inquiry_trial as trial
from src.ede.reasoner import OpenAIReasoner


@skipUnless((trial.ARCHIVE/'tree-t27-input.json').exists(), 'local source window is required')
class FamilyInquiryTrialTests(TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        base = Path(stack.enter_context(TemporaryDirectory()))
        self.private = base/'private'
        self.report = base/'public'/'model-comparison.json'
        # Exercise the harness against a locally captured fixture for THIS runtime.
        # The historical study keeps its original source hashes and requires its own runtime.
        archive = base/'fixture-archive'
        archive.mkdir()
        for case,cutoff in trial.CASES:
            for suffix in ('-input.json','-response.json'):
                name = case+'-'+cutoff+suffix
                copyfile(trial.ARCHIVE/name, archive/name)
        copyfile(trial.ARCHIVE/'ledger.json', archive/'ledger.json')
        prior = trial.read(trial.PRIOR_RESULTS)
        self.protocol = prior['protocol']
        self.protocol['protected_sha256'] = {p:sha256((trial.RUNTIME_ROOT/p).read_bytes()).hexdigest()
                                             for p in self.protocol['protected_sha256']}
        self.protocol_file = archive/'protocol.json'
        self.protocol_file.write_text(json.dumps(self.protocol), encoding='utf-8')
        prior_path = base/'prior.json'
        prior_path.write_text(json.dumps(prior),encoding='utf-8')
        stack.enter_context(patch.object(trial,'ARCHIVE',archive))
        stack.enter_context(patch.object(trial,'PRIOR_RESULTS',prior_path))
        stack.enter_context(patch.object(trial,'PROGRESS_PRIVATE',self.private))
        stack.enter_context(patch.object(trial,'PROGRESS_REPORT',self.report))
        stack.enter_context(patch.dict(os.environ, {'OPENAI_API_KEY':'offline-fixture'}))
        self.http = stack.enter_context(patch('src.ede.reasoner.urlopen',side_effect=AssertionError('Network is forbidden')))
        stack.enter_context(redirect_stdout(StringIO()))

    def test_capture_replay_and_exclusive_budget(self):
        def fake_request(packet, **options):
            record = trial.read(self.private/'ledger.json')[-1]
            self.assertEqual(record['status'], 'RESERVED')
            self.assertIn('inquiry_progress',options['output_schema']['required'])
            response = trial.read(trial.ARCHIVE/(record['case']+'-response.json'))
            return {**response,'inquiry_progress':{'family_question':'Fixture','what_an_answer_settles':'Fixture'}}

        with patch.object(OpenAIReasoner,'request',side_effect=fake_request) as transport:
            trial.main(True, variant='answer-consequence')
            self.assertEqual(transport.call_count,4)
            trial.main(replay_saved=True,variant='answer-consequence')
            self.assertEqual(transport.call_count,4)
            with self.assertRaises(FileExistsError):
                trial.main(True,variant='answer-consequence')
            self.assertEqual(transport.call_count,4)
        self.http.assert_not_called()
        result = trial.read(self.report)
        self.assertIsNone(result['observed_child_response'])
        self.assertIsNone(result['actual_display_ms'])
        self.assertEqual(len(result['pairs']),4)
        self.assertEqual(len(trial.read(self.report.parent/'capture-manifest.json')['contracts']),8)
        for pair in result['pairs']:
            self.assertEqual(pair['baseline']['issued'],pair['candidate']['issued'])
            self.assertIn('model_progress_plan',pair['candidate'])
            self.assertLessEqual(pair['candidate']['transport_ms'],pair['candidate']['elapsed_ms'])

        path=self.private/'tree-t27-response.json'
        path.write_text(json.dumps({'modified':True}),encoding='utf-8')
        with self.assertRaises((ValueError,RuntimeError)):
            trial.main(replay_saved=True,variant='answer-consequence')
        self.http.assert_not_called()

    def test_late_preflight_mismatch_blocks_every_dispatch(self):
        changed=dict(trial.CASES)
        changed['book','b3']='invalid hash in last checkpoint'
        with patch.object(trial,'CASES',changed), patch.object(OpenAIReasoner,'request') as transport:
            with self.assertRaisesRegex(ValueError,'Archived response changed'):
                trial.main(True,variant='answer-consequence')
            transport.assert_not_called()
        self.assertFalse(self.private.exists())
        self.http.assert_not_called()

    def test_runtime_mismatch_aborts_before_dispatch_even_with_matching_protocol_copies(self):
        self.protocol['protected_sha256']['src/ede/guided_reasoner.py'] = 'stale-runtime'
        self.protocol_file.write_text(json.dumps(self.protocol),encoding='utf-8')
        prior = trial.read(trial.PRIOR_RESULTS)
        prior['protocol'] = self.protocol
        trial.PRIOR_RESULTS.write_text(json.dumps(prior),encoding='utf-8')
        with patch.object(OpenAIReasoner,'request') as transport:
            with self.assertRaisesRegex(ValueError,'protected production components changed'):
                trial.main(True,variant='answer-consequence')
            transport.assert_not_called()

    def test_historical_order_and_offline_key_are_preserved(self):
        with patch.object(OpenAIReasoner,'request') as transport:
            before = os.environ['OPENAI_API_KEY']
            trial.main(replay_saved=True)
            self.assertEqual(before,os.environ['OPENAI_API_KEY'])
            transport.assert_not_called()
        self.assertNotEqual(trial.ordered_digest({'a':1,'b':2}),trial.ordered_digest({'b':2,'a':1}))
