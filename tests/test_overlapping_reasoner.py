"""Offline concurrency check using the normal HTTP adapter and an authored response."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from threading import Event
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from tests.test_coaching_preparation import event


class OverlappingReasonerTests(unittest.TestCase):
    def test_each_candidate_owns_its_parsed_note_and_uses_one_shared_budget(self):
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'OFFLINE_FIXTURE', 'EDE_STREAM': '0'}):
            reasoner = GuidedReasoner(allow_paid_api=True, max_calls=2, enable_search=False,
                                      deep_nudges=False)
        engine = Engine(ConversationState('isolated-notes'), reasoner, stack_enabled=True)
        self.addCleanup(engine.close)
        engine.controls(consent_active=True)
        engine.push(event('old', 'I would try folding it.'))
        parsed, release = Event(), Event()
        normal_reason = GuidedReasoner.reason

        def snapshot(now):
            return dict(engine.state.snapshot(now), delivery_policy={'cadence_is_target': True,
                        'fresh_contribution_required': True})

        def transport(request, **_):
            packet = json.loads(json.loads(request.data)['input'])
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id')
            result.update(speaker_assignments=[], stack_updates=None,
                context_update=dict(open_question=None, parent_contribution_turn_ids=[],
                                    child_idea_turn_ids=[packet['latest_turn_id']]))
            response = BytesIO(json.dumps(dict(status='completed', usage={}, output=[
                dict(content=[dict(type='output_text', text=json.dumps(result))])])).encode())
            response.headers = {'Content-Type': 'application/json'}
            return response

        def stop_after_parsing(instance, packet):
            output = normal_reason(instance, packet)
            if instance is reasoner:
                parsed.set()
                self.assertTrue(release.wait(5))
            return output

        with patch('src.ede.reasoner.urlopen', side_effect=transport) as http, \
                patch.object(GuidedReasoner, 'reason', stop_after_parsing), ThreadPoolExecutor(2) as pool:
            first = pool.submit(engine.prepare_snapshot, snapshot(200))
            try:
                self.assertTrue(parsed.wait(3))
                fresh = reasoner.for_overlapping_generation()
                self.assertIsNone(fresh.inquiry_update)
                engine.push(event('new', 'Actually, I already tested that.', start=250))
                second = pool.submit(engine.prepare_snapshot, snapshot(400), request_reasoner=fresh)
                self.assertEqual(second.result(3)['inquiry_update']['child_idea_turn_ids'], ['new'])
                over_budget = engine.prepare_snapshot(snapshot(410), request_reasoner=fresh)
                self.assertEqual(over_budget['error'], 'CALL_BUDGET_EXHAUSTED')
            finally:
                release.set()
            self.assertEqual(first.result(3)['inquiry_update']['child_idea_turn_ids'], ['old'])
            self.assertEqual(reasoner.provider.calls, 2)
            self.assertEqual(http.call_count, 2)
