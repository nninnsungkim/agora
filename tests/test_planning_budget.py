import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from unittest import TestCase
from unittest.mock import patch

from src.ede.reasoner import OpenAIReasoner
from src.ede.usage_cost import measure_session
from src.family.planning_budget import MODEL, OUTPUT_LIMIT, PlanningBudget, PlanningLimit
from src.family.repository import Repository


class FinalPlanBudgetTests(TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(self.repo.close)
        self.path = Path(self.folder.name)/'shared.sqlite'

    def ledger(self):
        budget = PlanningBudget(self.repo, shared_path=self.path, daily_limit=1)
        self.addCleanup(budget.close)
        return budget

    def test_hold_and_completion_span_instances_and_separate_families(self):
        first, second = self.ledger(), self.ledger()
        first.reserve('A', 'intent-1', {}, 'text', {})
        with self.assertRaisesRegex(PlanningLimit, 'DAILY_LIMIT'):
            second.reserve('A', 'intent-2', {}, 'text', {})
        second.reserve('B', 'intent-1', {}, 'text', {})
        first.complete('A', 'intent-1')
        second.failed('A', 'intent-1')
        second.failed('B', 'intent-1')
        self.assertEqual(self.ledger().status('A')['remaining'], 0)
        self.assertEqual(self.ledger().status('B')['remaining'], 1)
        with self.assertRaisesRegex(PlanningLimit, 'ALREADY_RESERVED'):
            second.reserve('B', 'intent-1', {}, 'text', {})
        second.global_cap = 1
        with self.assertRaisesRegex(PlanningLimit, 'COST_LIMIT'):
            second.reserve('B', 'new-intent', {}, 'text', {})

    def test_only_one_concurrent_request_can_take_final_allowance(self):
        ledgers = [self.ledger(), self.ledger()]
        start = Barrier(2)
        outcomes = []
        def request(ledger, index):
            start.wait(3)
            try:
                ledger.reserve('same family', str(index), {}, 'text', {})
                outcomes.append('ok')
            except PlanningLimit as exc:
                outcomes.append(str(exc))
        threads = [Thread(target=request, args=(db, i)) for i, db in enumerate(ledgers)]
        for t in threads: t.start()
        for t in threads: t.join(5)
        self.assertCountEqual(outcomes, ['ok','PLANNING_DAILY_LIMIT'])

    def test_chat_has_its_own_durable_allowance(self):
        budget = self.ledger()
        budget.reserve('A','first-turn',{},'hello',{},dialogue=True)
        self.assertEqual(budget.status('A')['remaining'], 1)
        reopened = self.ledger()
        reopened.text_cap = 1
        with self.assertRaisesRegex(PlanningLimit,'COST_LIMIT'):
            reopened.reserve('A','second-turn',{},'hello',{},dialogue=True)
        reopened.reserve('A','finish-the-plan',{},'finish',{})
        self.assertEqual(reopened.status('A')['remaining'], 0)

    def test_photo_admissions_span_drafts_families_and_restart_without_using_plan_allowance(self):
        first, reopened = self.ledger(), self.ledger()
        for ledger in (first,reopened):
            ledger.photo_limit,ledger.photo_global_limit = 1,2
        first.reserve_photo('A','photo-from-one-draft')
        with self.assertRaisesRegex(PlanningLimit,'PLANNING_PHOTO_ALREADY_REQUESTED'):
            reopened.reserve_photo('A','photo-from-one-draft')
        with self.assertRaisesRegex(PlanningLimit,'PLANNING_PHOTO_DAILY_LIMIT'):
            reopened.reserve_photo('A','photo-from-fresh-draft')
        reopened.reserve_photo('B','photo-from-another-family')
        with self.assertRaisesRegex(PlanningLimit,'PLANNING_PHOTO_DAILY_LIMIT'):
            first.reserve_photo('C','photo-from-third-family')
        self.assertEqual(reopened.status('A')['remaining'],1)

    def test_final_wire_uses_selected_model_and_separate_usage_no_network(self):
        ledger = self.ledger()
        captured = []
        class Reply(io.BytesIO):
            headers = {}
        def respond(req, timeout):
            captured.append(json.loads(req.data))
            self.assertGreaterEqual(timeout, 120)
            payload = dict(model=MODEL, status='completed', service_tier='default',
                           usage=dict(input_tokens=200, output_tokens=40,
                                      input_tokens_details=dict(cached_tokens=0, cache_write_tokens=0)),
                           output=[dict(content=[dict(type='output_text',text='{"ok":true}')])])
            return Reply(json.dumps(payload).encode())
        with patch.dict('os.environ', {'OPENAI_API_KEY':'fixture','EDE_MODEL':'gpt-6-luna',
                                      'AGORA_SESSION_BUDGET_DB':str(self.path.parent/'live.sqlite')}):
            reasoner = OpenAIReasoner(allow_paid_api=True, max_calls=1, stream=True)
        ledger.reserve('A', 'intent', {}, 'test', {})
        with patch('src.ede.reasoner.urlopen', side_effect=respond), measure_session('live-session'):
            result = reasoner.request(dict(state_version=0), prompt='test', output_schema={},
                                      max_output_tokens=OUTPUT_LIMIT, task='PLANNING_FINAL', model=MODEL,
                                      reasoning_effort='max', on_usage=lambda r:ledger.record_usage('A','intent',r))
        self.assertEqual(result, {'ok':True})
        self.assertEqual(captured[0]['model'], MODEL)
        self.assertEqual(captured[0]['reasoning'], {'effort':'max'})
        self.assertNotIn('billing_session', reasoner.telemetry[-1])
        with ledger.transaction() as db:
            row = db.exec_driver_sql('SELECT * FROM fc_planning_usage').mappings().one()
            self.assertEqual((row['input_tokens'], row['output_tokens'], row['micro_usd']), (200,40,3200))
