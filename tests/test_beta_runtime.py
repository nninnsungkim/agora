from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from src.family.beta_runtime import open_household
from src.family.repository import ContextError
from tests.test_workbench import AffinityRunner


class BetaHouseholdTests(TestCase):
    @patch.dict('os.environ', {'AGORA_WORKBENCH_DAILY_TURNS':'1', 'AGORA_WORKBENCH_SERVICE_DAILY_TURNS':'2'})
    def test_account_workbench_reopens_confirmed_artifact_and_admission_without_provider(self):
        family = 'd' * 32
        root = Path(self.enterContext(TemporaryDirectory()))
        with open_household(root, family, live_providers=False) as legacy:
            self.assertIsNone(legacy.workbench)
        runner = AffinityRunner()
        # One connection lets us join the production work queue deterministically.
        connection = SimpleNamespace(run=runner.run, close=runner.close)
        with patch('src.family.beta_runtime.account_codex_runner', return_value=connection):
            with open_household(root, family, account_workbench=True, live_providers=False) as runtime:
                runtime.service.onboard(dict(context_consent_active=True, child_name='Maya'))
                child = runtime.service.companion.child_id
                saved_plan = runtime.service.plans.save({'child_id':child, 'starter':{'id':'EA247'}})['plan']
                bench = runtime.workbench
                grant = bench.open(child)['grant']
                message = dict(text='Make a model bus', request_id=str(uuid4()))
                bench.request(grant, 'send', message)
                bench.executor.submit(lambda: None).result(timeout=5)
                view = bench.request(grant, 'send', message)
                self.assertEqual(len(runner.calls), 1)
                self.assertEqual((view['remaining'], view['turn_limit_period']), (0, 'day'))
                version = view['versions'][0]['id']
                second_grant = bench.open(child)['grant']
                ticket = bench.request(grant, 'preview/open', {'preview_id':version})['ticket']
                self.assertIn('Drive', bench.preview_document(
                    ticket, required_grant_hash=sha256(grant.encode()).hexdigest()))
                with self.assertRaises(PermissionError):
                    bench.preview_document(ticket, required_grant_hash=sha256(second_grant.encode()).hexdigest())
                bench.request(grant, 'preview/event', dict(ticket=ticket, event='ready'))
                with self.assertRaisesRegex(ContextError, 'WORKBENCH_DAILY_LIMIT'):
                    bench.request(second_grant, 'send', dict(text='Try again', request_id=str(uuid4())))
                sibling = runtime.service.repo.add_person(family, 'CHILD', 'Eli', 'eli')
                grant = bench.open(sibling['id'])['grant']
                self.assertEqual(bench.request(grant, 'view', {})['remaining'], 0)
        with patch.dict('os.environ', {'OPENAI_API_KEY':'', 'SONIOX_API_KEY':'',
                                       'AGORA_WORKBENCH_DAILY_TURNS':'2'}):
            with open_household(root, family, account_workbench=True) as restored:
                service, bench = restored.service, restored.workbench
                self.assertEqual(service.plans.open({'child_id':child, 'plan_id':saved_plan['plan_id'],
                                                    'version':saved_plan['version']})['plan'], saved_plan)
                self.assertIsNone(service.worker.thread)
                self.assertIsNone(service.rehearsal.reasoner)
                self.assertFalse(service.library()['speech']['enabled'])
                child_grant = bench.open(child)['grant']
                view = bench.request(child_grant, 'view', {})
                self.assertEqual(view['working']['id'], version)
                self.assertEqual((view['remaining'], view['ready']), (1, False))
                opened = bench.request(child_grant, 'preview/open', {'preview_id':version})
                self.assertIn('Drive', bench.preview_document(opened['ticket']))
                with self.assertRaisesRegex(ContextError, 'WORKBENCH_NOT_READY'):
                    bench.request(child_grant, 'send', {'text':'A new change', 'request_id':str(uuid4())})
                self.assertEqual(bench.request(child_grant, 'view', {})['remaining'], 1)
        with open_household(root, 'e'*32, account_workbench=True, live_providers=False) as other:
            other.service.onboard(dict(context_consent_active=True, child_name='Maya'))
            bench = other.workbench
            with self.assertRaises(ContextError):
                bench.open(child)
            view = bench.request(bench.open(other.service.companion.child_id)['grant'], 'view', {})
            self.assertEqual((view['remaining'], view['versions']), (1, []))

    def test_two_households_save_and_reopen_only_their_own_family(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        first, second = 'a' * 32, 'b' * 32
        with open_household(root, first, live_providers=False) as runtime:
            family = runtime.service
            family.onboard(dict(context_consent_active=True, child_name='Fictional first child'))
            child = family.companion.child_id
            plan = family.plans.save(dict(child_id=child, starter={'id':'EA247'}))['plan']
            with open_household(root, second, live_providers=False) as other:
                self.assertFalse(other.service.repo.status(second)['consent'])
                other.service.onboard(dict(context_consent_active=True, child_name='Fictional second child'))
                other_child = other.service.companion.child_id
                self.assertNotEqual(child, other_child)
                self.assertEqual(other.service.plans.listing({'child_id':other_child}), {'plans':[]})
                with self.assertRaises(ContextError):
                    other.service.plans.open(dict(child_id=other_child, plan_id=plan['plan_id'], version=1))
                other.service.set_language({'language':'ko'})
                self.assertEqual(family.language, 'en')
                other.service.onboard(dict(context_consent_active=False))
        with open_household(root, first, live_providers=False) as reopened:
            self.assertEqual(reopened.service.companion.child_id, child)
            self.assertEqual(reopened.service.plans.open(dict(child_id=child, plan_id=plan['plan_id'],
                                                              version=1))['plan'], plan)
        self.assertEqual({p.relative_to(root).as_posix() for p in root.rglob('*.sqlite3')},
                         {f'{first}/family.sqlite3', f'{second}/family.sqlite3'})

    def test_runtime_rejects_unissued_id_format(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        for value in ('../first', 'child', '0'*31, 'A'*32):
            with self.subTest(value=value), self.assertRaises(ValueError):
                open_household(root, value, live_providers=False)
        self.assertEqual(list(root.iterdir()), [])

    def test_empty_account_starts_with_available_server_providers_only(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        for i, (text_enabled, speech_enabled) in enumerate(((False, False), (False, True), (True, False))):
            with self.subTest(text=text_enabled, speech=speech_enabled), patch.dict('os.environ', {
                    'OPENAI_API_KEY':'local-test-only' if text_enabled else '',
                    'SONIOX_API_KEY':'local-test-only' if speech_enabled else '',
                    'AGORA_WORKBENCH_CODEX':'missing-codex-for-fixture'}):
                with open_household(root, str(i)*32, account_workbench=True) as runtime:
                    self.assertFalse(runtime.service.library()['consent'])
                    app = runtime.service.rehearsal
                    self.assertEqual(app.reasoner is not None, text_enabled)
                    self.assertEqual(runtime.service.worker.thread is not None, text_enabled)
                    self.assertEqual(app.transcribe.audio_enabled, speech_enabled)
                    self.assertIsNone(runtime.workbench.runner)
                    with self.assertRaisesRegex(ContextError, 'CONTEXT_CONSENT_REQUIRED'):
                        runtime.workbench.open('child')

    @patch.dict('os.environ', {'OPENAI_API_KEY':'local-test-only', 'SONIOX_API_KEY':'local-test-only'})
    def test_live_provider_configuration_is_scoped_and_needs_no_calls_to_start(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        with open_household(root, '0'*32) as first, open_household(root, '1'*32) as second:
            for runtime in (first, second):
                app = runtime.service.rehearsal
                self.assertTrue(app.transcribe.audio_enabled)
                self.assertEqual(app.transcribe.mode, 'SONIOX_STT_LIVE_SERVICE')
                self.assertTrue(app.reasoner.fast_live)
                self.assertIs(app.session_starters.provider, app.reasoner.provider)
                self.assertTrue(runtime.service.uses_recording_preferences)
                self.assertTrue(runtime.service.worker.thread.is_alive())
            self.assertIsNot(first.service.rehearsal.transcribe, second.service.rehearsal.transcribe)
            self.assertIsNot(first.service.rehearsal.reasoner, second.service.rehearsal.reasoner)
