"""Offline audit accounting; authored providers, no network or paid calls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evaluations.coaching_loop.review_evidence import DurableCapture, JournalProvider, durable_dump
from src.ede.reasoner import ProviderError


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.folder=TemporaryDirectory(prefix='agora-review-journal-')
        self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)/'audit.json'
        self.audit={'request_log':[],'runs':[]}

    def save(self):
        self.audit['attempt_upper_bound']=len(self.audit['request_log'])
        durable_dump(self.path,self.audit)

    def test_temporary_windows_replace_lock_retries_local_write_only(self):
        original=Path.replace
        attempts=[]
        def replace(source,destination):
            attempts.append(destination)
            if len(attempts)<3:raise PermissionError('Fixture Windows sharing lock')
            return original(source,destination)
        with patch.object(Path,'replace',replace),patch('evaluations.coaching_loop.review_evidence.sleep') as pause:
            self.save()
        self.assertEqual(len(attempts),3)
        self.assertEqual(pause.call_count,2)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf8'))['request_log'],[])

    def test_persistent_journal_failure_never_dispatches_provider(self):
        class Provider:
            calls=0
            telemetry=[]
            def request(self,*args,**kwargs):self.calls+=1
        raw=Provider()
        journal=JournalProvider(raw,self.audit,self.save,16)
        with patch.object(Path,'replace',side_effect=PermissionError('Fixture permanent denial')) as rename, \
             patch('evaluations.coaching_loop.review_evidence.sleep'):
            with self.assertRaises(PermissionError):journal.request({},task='COACHING')
        self.assertEqual(rename.call_count,6)
        self.assertEqual(raw.calls,0)

    def make(self,provider,*,cap=9,request_limit=2):
        journal=JournalProvider(provider,self.audit,self.save,cap)
        journal.context={'stage':'continuing','case_id':'synthetic','artifact_folder':'synthetic'}
        capture=DurableCapture(journal,self.audit,self.save,request_limit)
        capture.clock=lambda:123
        capture.run={'requests':[]}
        return journal,capture

    def test_pending_attempt_and_active_run_are_durable_before_provider(self):
        testcase=self
        class Provider:
            calls=0
            telemetry=[]
            def request(self,value,**options):
                persisted=json.loads(testcase.path.read_text(encoding='utf-8'))
                testcase.assertEqual(persisted['request_log'][0]['status'],'DISPATCHED')
                testcase.assertEqual(persisted['request_log'][0]['input'],value)
                testcase.assertEqual(persisted['runs'][0]['requests'][0]['input'],value)
                testcase.assertEqual(persisted['attempt_upper_bound'],1)
                testcase.assertEqual(self.calls,0)
                self.calls+=1
                return {'authored':'result'}
        raw=Provider();journal,capture=self.make(raw)
        capture.request({'synthetic':'text'},task='COACHING')
        persisted=json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(persisted['request_log'][0]['status'],'COMPLETED')
        self.assertEqual(persisted['request_log'][0]['output'],{'authored':'result'})
        self.assertEqual(persisted['runs'][0]['requests'][0]['output'],{'authored':'result'})
        self.assertEqual(journal.calls,1)

    def test_interruption_retains_conservative_attempt_even_before_provider_counter(self):
        class Provider:
            calls=0
            telemetry=[]
            def request(self,*args,**kwargs):raise KeyboardInterrupt()
        raw=Provider();journal,capture=self.make(raw)
        with self.assertRaises(KeyboardInterrupt):
            capture.request({'synthetic':'text'},task='COACHING')
        persisted=json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(persisted['attempt_upper_bound'],1)
        self.assertEqual(persisted['request_log'][0]['status'],'INTERRUPTED')
        self.assertEqual(raw.calls,0)
        self.assertEqual(journal.calls,1)

    def test_per_case_and_shared_caps_stop_before_provider_dispatch(self):
        class Provider:
            calls=0
            telemetry=[]
            def request(self,*args,**kwargs):
                self.calls+=1
                return {'authored':'result'}
        raw=Provider();journal,capture=self.make(raw,cap=3)
        for _ in range(2):capture.request({},task='COACHING')
        with self.assertRaisesRegex(ProviderError,'CALL_BUDGET_EXHAUSTED'):
            capture.request({},task='COACHING')
        self.assertEqual(raw.calls,2)
        self.assertEqual(journal.calls,2)
        capture.run={'requests':[]}
        capture.request({},task='COACHING')
        with self.assertRaisesRegex(ProviderError,'CALL_BUDGET_EXHAUSTED'):
            capture.request({},task='COACHING')
        self.assertEqual(raw.calls,3)
        self.assertEqual(journal.calls,3)
        self.assertEqual(len(self.audit['request_log']),3)

    def test_four_request_case_uses_configured_limit_and_shared_cap(self):
        class Provider:
            calls=0
            telemetry=[]
            def request(self,*args,**kwargs):
                self.calls+=1
                return {'authored':'result'}
        raw=Provider();journal,capture=self.make(raw,cap=8,request_limit=4)
        for _ in range(2):
            capture.run={'requests':[]}
            for _ in range(4):capture.request({},task='COACHING')
            with self.assertRaisesRegex(ProviderError,'CALL_BUDGET_EXHAUSTED'):
                capture.request({},task='COACHING')
        self.assertEqual(raw.calls,8)
        self.assertEqual(journal.calls,8)
        capture.run={'requests':[]}
        with self.assertRaisesRegex(ProviderError,'CALL_BUDGET_EXHAUSTED'):
            capture.request({},task='COACHING')
        self.assertEqual(raw.calls,8)


if __name__=='__main__':unittest.main()
