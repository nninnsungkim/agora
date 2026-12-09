import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from src.ede.reasoner import OpenAIReasoner, ProviderError
from src.ede.session_budget import BudgetUnavailable, SessionBudget, compact_review
from src.ede.usage_cost import measure_session


class SessionBudgetTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'cost.sqlite3'
        self.guard = SessionBudget(self.path)
        self.body = dict(model='gpt-6-luna', service_tier='default', store=False,
                         input='A question?', max_output_tokens=500)

    def test_parallel_reservations_persist_and_leave_money_for_review(self):
        def attempt(_):
            try:
                return self.guard.reserve('s1', 'LIVE_CARD', self.body)
            except BudgetUnavailable:
                return None
        with ThreadPoolExecutor(max_workers=6) as pool:
            attempts = list(pool.map(attempt, range(30)))
        accepted = [r for r in attempts if r]
        self.assertGreater(len(accepted), 1)
        self.assertLess(len(accepted), len(attempts))
        again = SessionBudget(self.path)
        with self.assertRaisesRegex(BudgetUnavailable, 'DOLLAR_CAP'):
            again.reserve('s1', 'LIVE_CARD', self.body)
        self.assertIsInstance(again.reserve('s1', 'SESSION_REVIEW', self.body), int)
        self.assertIsInstance(again.reserve('s2', 'LIVE_CARD', self.body), int)
        again.settle(accepted[0], None)
        with self.assertRaises(BudgetUnavailable):
            again.reserve('s1', 'LIVE_CARD', self.body)
        for rid in accepted:
            again.settle(rid, 0.00005)
            again.settle(rid, 0.0)
        self.assertIsInstance(again.reserve('s1', 'LIVE_CARD', self.body), int)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT held FROM session_text_reservations WHERE id=?',
                                        (accepted[0],)).fetchone()[0], 50000)

    def test_scope_prices_and_preparation_are_bounded(self):
        for change in [dict(model='another'), dict(service_tier='priority'), dict(tools=['search']),
                       dict(input=['photo']),dict(max_output_tokens=None),dict(input='x'*272_000)]:
            with self.assertRaises(BudgetUnavailable):
                self.guard.reserve('session', 'LIVE_CARD', {**self.body, **change})
        with self.assertRaises(BudgetUnavailable):
            self.guard.reserve(None, 'LIVE_CARD', self.body)
        with self.assertRaises(BudgetUnavailable):
            self.guard.reserve('prep', 'PRESESSION_PREPARATION', {**self.body, 'input':'p'*32000})

    def test_only_explicit_cache_without_a_breakpoint_can_reserve_at_uncached_input_price(self):
        body = {**self.body, 'prompt_cache_options': {'mode':'explicit'}}
        rid = self.guard.reserve('s1', 'DISCUSSION_SCOPE', body)
        other = self.guard.reserve('s2', 'LIVE_CARD', self.body)
        with closing(sqlite3.connect(self.path)) as db:
            amounts = dict(db.execute('SELECT id,held FROM session_text_reservations'))
        self.assertEqual(amounts[rid], (len(json.dumps(body).encode())+8192)*100 + 500*500)
        self.assertGreater(amounts[other], amounts[rid])

    def test_compact_review_preserves_every_value_and_unknown_fields(self):
        rows = [dict(turn_id='t1', speaker='CHILD', speaker_id='a', start_ms=1, end_ms=5,
                     usable_evidence=True, text='바꿔볼까?'),
                dict(turn_id='t2', speaker='OTHER', speaker_id='b', start_ms=3, end_ms=9,
                     usable_evidence=False, text=None)]
        packet = dict(state_version=2, transcript=rows)
        packed = compact_review(packet)
        self.assertEqual([dict(zip(packed['transcript_columns'], row)) for row in packed['transcript']],rows)
        self.assertEqual(packet['transcript'], rows)
        extended = dict(transcript=[dict(rows[0],extra=True)])
        self.assertIs(compact_review(extended), extended)

    def test_provider_uses_standard_luna_only_for_the_selected_session_work(self):
        from io import BytesIO
        captured = []
        def response(req, **_):
            body = json.loads(req.data)
            captured.append(body)
            return BytesIO(json.dumps(dict(model=body['model'], status='completed',
                usage=dict(input_tokens=100,output_tokens=5,input_tokens_details=dict(
                    cached_tokens=0, cache_write_tokens=0)),
                output=[dict(content=[dict(type='output_text',text='{}')])])).encode())
        with (patch.dict(os.environ, dict(AGORA_SESSION_BUDGET_DB=str(self.path),
                    OPENAI_API_KEY='local-test',EDE_MODEL='gpt-6.1-terra')),
              patch('src.ede.reasoner.urlopen',side_effect=response)):
            provider = OpenAIReasoner(allow_paid_api=True)
            opts = dict(prompt='Test',output_schema={},max_output_tokens=200)
            with measure_session('s'):
                provider.request(dict(state_version=1),task='DISCUSSION_SCOPE',**opts)
            with self.assertRaisesRegex(ProviderError,'UNPRICED'):
                provider.request(dict(state_version=2),task='SESSION_REVIEW',**opts)
            provider.request(dict(state_version=3),task='SESSION_IDEAS',**opts)
        self.assertEqual([body['model'] for body in captured], ['gpt-6-luna','gpt-6.1-terra'])
        self.assertEqual(captured[0]['service_tier'],'default')
        self.assertEqual(captured[0]['prompt_cache_options'], {'mode':'explicit'})
        self.assertNotIn('prompt_cache_options', captured[1])
        self.assertEqual(provider.calls, 2)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT held,settled FROM session_text_reservations').fetchall(),
                             [(12500,1)])

    def test_unfinished_stream_accounts_for_reported_usage_and_discards_wording(self):
        from io import BytesIO
        from src.ede.streaming import completed_response
        from src.ede.usage_cost import estimate
        record = dict(requested_model='gpt-6-luna',task='LIVE_CARD')
        event = dict(type='response.incomplete',response=dict(model='gpt-6-luna', status='incomplete',
            incomplete_details=dict(reason='max_output_tokens'), output_text='private partial',
            usage=dict(input_tokens=100,output_tokens=10,input_tokens_details=dict(
                cached_tokens=0,cache_write_tokens=0),note='private partial')))
        with self.assertRaises(ValueError):
            completed_response(BytesIO(('data: '+json.dumps(event)+'\n\n').encode()),record,0)
        self.assertEqual(record['incomplete_reason'],'max_output_tokens')
        self.assertNotIn('private partial',str(record))
        self.assertAlmostEqual(estimate(record,'gpt-6-luna',standard_only=True)['estimated_cost_usd'],0.000015)

    def test_automatic_session_compile_bills_its_conversation_only(self):
        from unittest.mock import Mock
        from src.family.compiler import CompilerWorker
        from src.ede.usage_cost import measured_session
        db, compiler = Mock(), Mock()
        job = dict(input_version=1, family_id='home', scope='session:session-1', attempts=1)
        db.claim_job.side_effect = [job,dict(job,scope='source:note-1')]
        basis = dict(version=1, consent_version=1, digest='fixture', live=False)
        db.compiler_input.return_value = (dict(family_version=1), basis)
        db.publish.return_value = 'PUBLISHED'
        owners = []
        compiler.compile.side_effect = lambda _: owners.append(measured_session()) or {}
        worker = CompilerWorker(db,compiler,'home')
        with patch('src.family.compiler.prepare_output',return_value={}):
            worker.run_once()
            worker.run_once()
        self.assertEqual(owners, ['session-1',None])
        self.assertEqual(db.publish.call_count,2)
        self.assertEqual([call.kwargs['basis'] for call in db.publish.call_args_list], [basis, basis])

    def test_bounded_pilot_does_not_open_a_separately_billed_web_tool(self):
        from src.ede.guided_reasoner import GuidedReasoner
        with (patch.dict(os.environ, dict(OPENAI_API_KEY='local-test',EDE_WEB_SEARCH='1',
                    AGORA_SESSION_BUDGET_DB=str(self.path))),
              patch('src.ede.web_search.OpenAIWebSearch') as web):
            reasoner = GuidedReasoner(allow_paid_api=True, fast_live=True)
            self.assertIsNone(reasoner.search_provider)
            web.assert_not_called()
