"""Production ledger/fast-card contracts with authored, offline replies."""
import unittest
import json
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.usage_cost import measure_session
from src.ede.state import ConversationState
from src.coaching_health import session_metrics
from tests.test_coaching_preparation import event


class FastCardLedgerTests(unittest.TestCase):
    def test_bridge_only_for_grounded_open_detour(self):
        from src.ede.fast_card import _working_note
        turns = [dict(turn_id='p',speaker='PARENT'),dict(turn_id='c',speaker='CHILD')]
        step = dict(kind='BRIEF_DETOUR',tentative=False,evidence_turn_ids=['c'],summary='An aside.')
        note = dict(reviewed_through_turn_id='c', open_question=dict(question='Where should it go?',
                    evidence_turn_ids=['p']), steps=[step])
        def working():
            return _working_note(dict(interaction_context=note), turns, turns, {'p','c'})[0]
        self.assertIn('possible_bridge',working())
        step['tentative']=True
        self.assertNotIn('possible_bridge',working())
        step.update(kind='NEW_INQUIRY',tentative=False)
        self.assertNotIn('possible_bridge',working())

    def setUp(self):
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'offline'}):
            self.reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False, fast_live=True)
        self.state = ConversationState('working-note-test')
        self.state.set_controls(consent_active=True, context_consent_active=True)
        self.engine = Engine(self.state, self.reasoner, stack_enabled=True, relevance_enabled=False,
                             require_render_ack=True)
        self.addCleanup(self.engine.close)
        self.clock = 0
        self.calls = []
        self.note = None
        self.card = None

    def say(self, tid, words, role='CHILD', kind='TRANSCRIPT_FINAL'):
        self.clock += 200
        self.engine.push(event(tid, words, role=role, start=self.clock-150, kind=kind))

    def run_task(self, ledger=False):
        def response(packet, *, task, **kwargs):
            self.calls.append((task, packet))
            if task == 'LIVE_CARD':
                return dict(card=self.card)
            self.assertEqual(task, 'LIVE_LEDGER')
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id')
            return {**result, 'speaker_assignments': [], 'stack_updates': None, 'context_update': self.note}

        snap = self.state.snapshot(self.clock)
        snap.update(live_ledger=ledger, delivery_policy=dict(cadence_is_target=True))
        with patch.object(self.reasoner.provider, 'request', side_effect=response):
            candidate = self.engine.prepare_snapshot(snap)
        self.assertIsNone(candidate['error'], candidate['validation_error'])
        return self.engine.commit(candidate, self.clock+1)

    def test_bounded_fast_packet_can_consider_a_prepared_question_without_claiming_the_child_said_it(self):
        from src.ede.prepared_cards import MOON_ROUTE
        self.state.session_brief = MOON_ROUTE
        self.reasoner.provider.session_budget = object()
        self.say('p', 'Which route should the Moon rover take?', 'PARENT')
        self.say('c', 'The short route past those rocks looks faster to me today.')
        self.run_task()
        packet = self.calls[-1][1]
        self.assertIn('crater', packet['plan']['possible_comparison']['optional_question'])
        self.assertEqual([r['turn_id'] for r in packet['session_evidence']], ['p','c'])
        self.assertIsNone(self.state.active_card)
        self.say('c2','Can we talk about my book instead?')
        self.engine.confirm_discussion_change('c2',self.clock)
        self.run_task()
        self.assertNotIn('possible_comparison',self.calls[-1][1]['plan'])

    def test_citable_older_child_reason_and_parent_counterexample_then_topic_change(self):
        self.say('c1', 'I want the light inside so nobody trips on the stairs.')
        self.say('p1', 'But what if the switch is on the other side?', 'PARENT')
        self.note = dict(open_question=dict(question='Where can someone reach the switch?',
            evidence_turn_ids=['p1']), child_idea_turn_ids=['c1'], parent_contribution_turn_ids=['p1'],
            steps=[dict(kind='CLAIM_WITH_REASON', summary='The child wants safe stairs.',
                        tentative=False, evidence_turn_ids=['c1']),
                   dict(kind='COUNTEREXAMPLE_TRIED', summary='The switch might be out of reach.',
                        tentative=False, evidence_turn_ids=['p1']),
                   dict(kind='REVISION', summary='The child changed their mind.',
                        tentative=False, evidence_turn_ids=['p1'])])
        self.run_task(ledger=True)
        self.assertEqual(len(self.state.interaction_context['steps']), 2)
        for n in range(7):
            self.say('later'+str(n), 'Hang on a sec.', 'PARENT')
        self.say('c2', 'You could have one at each end.')
        self.card = dict(message='Where would someone need light before they could reach either switch?',
                         kind='ELICIT', practice='critical_thinking', evidence_turn_ids=['c1','c2'])
        result = self.run_task()
        packet = self.calls[-1][1]
        self.assertEqual(packet['working_note']['reviewed_through_turn_id'], 'p1')
        self.assertEqual([t['turn_id'] for t in packet['cited_earlier_turns']], ['c1','p1'])
        self.assertEqual(self.calls[-1][0], 'LIVE_CARD')
        self.assertEqual(result['card_practice'], 'critical_thinking')
        self.assertTrue(self.engine.acknowledge_render(result['display_id'], self.clock+2))
        self.card = None
        self.say('pivot','Can we figure out why my paint dried in the pot?')
        self.engine.confirm_discussion_change('pivot', self.clock)
        self.run_task()
        packet = self.calls[-1][1]
        self.assertFalse(packet['working_note'])
        self.assertFalse(packet['recent_delivered'])
        self.assertNotIn('switch', str(packet))
        self.assertEqual(packet['tagged_offers_this_session']['critical_thinking'], 1)

    def test_semantic_hint_request_in_korean_expires_on_the_next_child_idea(self):
        self.state.language = 'ko'
        self.say('c', '엄마가 처음 한 칸만 같이 짚어 주면 내가 나머지 해볼게.')
        self.note = dict(open_question=None, child_idea_turn_ids=['c'], parent_contribution_turn_ids=[],
            steps=[dict(kind='HELP_REQUEST', summary='첫 칸에서만 도움을 청했다.',
                        tentative=False, evidence_turn_ids=['c'])])
        self.run_task(ledger=True)
        self.card = dict(message='첫 칸만 같이 보자. 어디서부터 움직여 볼래?',
                         kind='OPTION', practice='persistence', evidence_turn_ids=['c'])
        offered = self.run_task()
        self.assertTrue(offered['issued'], offered['reason_codes'])
        self.engine.acknowledge_render(offered['display_id'], self.clock+2)
        self.say('now', '잠깐, 시작점을 옆으로 옮겨 볼래.')
        self.card['evidence_turn_ids'] = ['now']
        withheld = self.run_task()
        self.assertFalse(withheld['displayed'])
        self.assertEqual(withheld['reason_codes'], ['NO_ADDED_GUIDANCE_VALUE'])
        self.assertEqual(self.calls[-1][1]['tagged_offers_this_session']['persistence'], 1)

    def test_last_five_rendered_moves_exclude_unseen_and_invalidated(self):
        self.say('c', 'Which way did the water run?')
        for i in range(9):
            self.state.display_history.append(dict(display_id=f'd{i}', kind='ELICIT',
                rendered_at_ms=None if i==7 else 10+i, issued_at_ms=i, invalidated=i==8,
                guidance=dict(message=f'Question {i}?', evidence_turn_ids=['c'])))
        self.run_task()
        packet = self.calls[-1][1]
        self.assertEqual([row['message'] for row in packet['recent_delivered']],
                         [f'Question {i}?' for i in range(2,7)])
        self.assertEqual(sum(packet['tagged_offers_this_session'].values()), 0)

    def test_correction_clears_old_signal_instead_of_unlocking_a_hint(self):
        self.say('c','Could you get me started on that corner?')
        self.note = dict(open_question=None, child_idea_turn_ids=['c'], parent_contribution_turn_ids=[],
            steps=[dict(kind='HELP_REQUEST', summary='Wants a hand with the corner.',
                        tentative=False, evidence_turn_ids=['c'])])
        self.run_task(ledger=True)
        self.say('c','I want to try that corner myself.', kind='TRANSCRIPT_CORRECTED')
        self.card = dict(message='Start with one edge.', evidence_turn_ids=['c'], kind='OPTION')
        self.assertFalse(self.run_task()['displayed'])
        self.assertFalse(self.calls[-1][1]['working_note'])

    def test_beta_end_counts_render_spoken_question_and_versioned_next_idea_separately(self):
        self.say('idea', 'The high window is best.')
        message = 'Which window could you reach if you were sitting down?'
        self.card = dict(message=message, kind='COUNTEREXAMPLE', practice='creativity', evidence_turn_ids=['idea'])
        result = self.run_task()
        app = SimpleNamespace(engine=self.engine)
        self.assertEqual(session_metrics(app, self.clock)['rendered_valid'], 0)
        self.engine.acknowledge_render(result['display_id'], self.clock+5, client_kind='BROWSER')
        self.assertEqual(session_metrics(app, self.clock+6)['incomplete_unmatched_windows'], 1)
        self.say('parent', message, 'PARENT')
        self.say('answer', 'Oh! A loop on the handle could hang lower.')
        self.note = dict(open_question=None, child_idea_turn_ids=['answer'], parent_contribution_turn_ids=['parent'],
                         steps=[dict(kind='NEW_IDEA', tentative=False, evidence_turn_ids=['answer'],
                                     summary='A loop hanging lower.')])
        self.run_task(ledger=True)
        metrics = session_metrics(app, self.clock)
        self.assertEqual(metrics['verbatim_only_within_15s'], 1)
        self.assertEqual(metrics['reviewed_use_within_15s'], 0)
        self.assertEqual(metrics['next_child_turn_eligible'], 1)
        self.assertEqual(metrics['next_child_reason_or_new_idea_observed'], 1)
        self.assertIsNone(metrics['child_audio_to_paint_median_ms'])
        self.assertTrue(all(v is None or isinstance(v, (float, int)) for v in metrics.values()))
        parent_start = self.state.turns['parent']['start_ms']
        self.engine.push(event('overlap','Wait, I had one more thing!',start=parent_start-10))
        overlapping = session_metrics(app, self.clock)
        self.assertEqual(overlapping['verbatim_only_within_15s'], 1)
        self.assertEqual(overlapping['next_child_turn_eligible'], 0)
        self.assertEqual(overlapping['next_child_reason_or_new_idea_observed'], 0)
        self.say('answer', 'I need the loop on my shoe.', kind='TRANSCRIPT_CORRECTED')
        self.assertEqual(session_metrics(app, self.clock)['next_child_reason_or_new_idea_observed'], 0)

    def test_audio_end_to_browser_paint_keeps_only_aligned_first_sample(self):
        from src.ede.delivery_timing import child_audio_anchor, rendered
        row = dict(rendered_by='BROWSER', delivery_timing=dict(issued_at_ms=400, final_received_at_ms=100,
            audio_end_ms=50, turn_id='latest_parent'), guidance=dict(evidence_turn_ids=['x','latest_parent']))
        child_audio_anchor(row, [dict(turn_id='x',speaker='CHILD',speaker_id='S1',
            timing_source='STREAM_SAMPLE_CLOCK',end_ms=38),dict(turn_id='latest_parent',speaker='PARENT')])
        rendered(row, 500, dict(turn_id='latest_parent', estimated_child_audio_end_to_paint_ms=420))
        self.assertNotIn('estimated_child_audio_end_to_paint_ms', row['delivery_timing'])
        rendered(row, 501, dict(turn_id='x', estimated_child_audio_end_to_paint_ms=420, text='discard me'))
        self.assertEqual(row['delivery_timing']['estimated_child_audio_end_to_paint_ms'], 420)
        self.assertNotIn('discard me', str(row))

    def test_late_previous_completion_cannot_price_current_pending_request(self):
        provider = self.reasoner.provider
        app = SimpleNamespace(engine=self.engine)
        entered = [Event(), Event()]
        release = [Event(), Event()]
        owners = ['previous-session-cost-test', self.state.session_id]

        def transport(req, timeout):
            # A session stamp is local telemetry. It is never added to the model packet.
            body = json.loads(req.data)
            self.assertNotIn('billing_session', body['input'])
            self.assertFalse(any(owner in body['input'] for owner in owners))
            n = json.loads(body['input'])['state_version']
            entered[n].set()
            self.assertTrue(release[n].wait(4))
            data = dict(status='completed', model=provider.model,
                usage=dict(input_tokens=(9000,1000)[n], output_tokens=0),
                output=[dict(content=[dict(type='output_text',text='{"ok":true}')])])
            return BytesIO(json.dumps(data).encode())

        def run(n):
            with measure_session(owners[n]):
                provider.request(dict(state_version=n),prompt='Test.',output_schema={},max_output_tokens=20)

        with patch.dict('os.environ', {'EDE_INPUT_USD_PER_MILLION':'1', 'EDE_OUTPUT_USD_PER_MILLION':'1'}), \
                patch('src.ede.reasoner.urlopen', side_effect=transport), ThreadPoolExecutor(2) as pool:
            previous = pool.submit(run,0)
            try:
                self.assertTrue(entered[0].wait(2))
                current = pool.submit(run,1)
                self.assertTrue(entered[1].wait(2))
                release[0].set()
                previous.result(2)
                stats = session_metrics(app, self.clock)
                self.assertEqual(stats['text_requests'], 1)
                self.assertEqual(stats['priced_text_responses'], 0)
                self.assertIsNone(stats['estimated_text_cost_usd'])
                release[1].set()
                current.result(2)
                self.assertEqual(session_metrics(app,self.clock)['estimated_text_cost_usd'], .001)
            finally:
                for done in release:
                    done.set()
